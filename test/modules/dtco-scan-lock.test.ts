import { createHash } from "node:crypto";
import { mkdtemp, writeFile, symlink, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { loadScanLock, renderScanSdc, type ScanExecutionManifest } from "../../server/modules/dtco/scanLock";

const digest = (s: string) => createHash("sha256").update(s).digest("hex");
const directories: string[] = [];
afterEach(async () => { await Promise.all(directories.splice(0).map(d => rm(d, { recursive: true, force: true }))); });
async function fixture() {
  const dir = await mkdtemp(path.join(os.tmpdir(), "dtco-lock-"));
  directories.push(dir);
  const roles = ["model", "teaching-cells", "ibex-rtl", "sdc-template", "tech", "lef", "gds", "rcx"] as const;
  const assets = [];
  for (const role of roles) {
    const content = role === "sdc-template" ? "create_clock -period {{CLOCK_PERIOD_NS}} clk" : role;
    await writeFile(path.join(dir, role), content);
    assets.push({ role, path: role, sha256: digest(content) });
  }
  await writeFile(path.join(dir, "tool"), "tool");
  const manifest: ScanExecutionManifest = {
    version: 1,
    lock: { version: 1, source: { ref: "fixture", hash: digest("fixture") },
      bounds: { widthUm: { min: 0.42, max: 4.62 }, lengthUm: { min: 0.42, max: 2.1 } },
      defaultAxes: { widthsUm: Array.from({ length: 11 }, (_, i) => (i + 1) * 0.42), lengthsUm: Array.from({ length: 5 }, (_, i) => (i + 1) * 0.42) },
      normalizedClockPeriodNs: 2, variables: [{ name: "W_nmos", parameterSource: "geometry" }, { name: "L_nmos", parameterSource: "geometry" }] },
    assets, tools: [{ name: "fixture-tool", path: "tool", version: "fixture-version", sha256: digest("tool") }],
    conditions: { supplyVolts: 1, temperatureC: 25 },
    design: { nmosModel: "fixture-nmos", teachingCells: ["fixture-cell"], ibexTop: "fixture-top" },
  };
  const filename = path.join(dir, "lock.json");
  const save = () => writeFile(filename, JSON.stringify(manifest));
  await save();
  return { dir, filename, manifest, save };
}
describe("production scan lock", () => {
  it("fails closed without a source and validates actual input bytes", async () => {
    expect((await loadScanLock("")).available).toBe(false);
    const f = await fixture();
    const loaded = await loadScanLock(f.filename);
    expect(loaded.available).toBe(true);
    if (!loaded.available) return;
    expect(renderScanSdc(loaded.lock, loaded.value.sdcTemplate)).toBe("create_clock -period 2 clk");
    expect(Object.isFrozen(loaded.lock)).toBe(true);
    expect(() => { loaded.lock.normalizedClockPeriodNs = 999; }).toThrow();
    expect(renderScanSdc(loaded.lock, loaded.value.sdcTemplate)).toBe("create_clock -period 2 clk");
    await writeFile(path.join(f.dir, "model"), "tampered");
    expect((await loadScanLock(f.filename)).available).toBe(false);
  });
  it("changes the digest for lock changes and rejects absent required metadata", async () => {
    const f = await fixture();
    const a = await loadScanLock(f.filename);
    f.manifest.lock.normalizedClockPeriodNs = 3;
    await f.save();
    const b = await loadScanLock(f.filename);
    expect(a.available && b.available && a.value.digest !== b.value.digest).toBe(true);
    f.manifest.design.nmosModel = "";
    await f.save();
    expect((await loadScanLock(f.filename)).available).toBe(false);
  });
  it("rejects traversal, symlinks, and bad template placeholders", async () => {
    const f = await fixture();
    f.manifest.assets[0].path = "../outside";
    await f.save();
    expect((await loadScanLock(f.filename)).available).toBe(false);
    await symlink(path.join(f.dir, "model"), path.join(f.dir, "alias"));
    f.manifest.assets[0].path = "alias";
    await f.save();
    expect((await loadScanLock(f.filename)).available).toBe(false);
    expect(() => renderScanSdc(f.manifest.lock, "{{CLOCK_PERIOD_NS}} {{OTHER}}")).toThrow();
    expect(() => renderScanSdc(f.manifest.lock, "{{CLOCK_PERIOD_NS}} {{CLOCK_PERIOD_NS}}")).toThrow();
    expect(() => renderScanSdc(f.manifest.lock, "create_clock")).toThrow();
  });
});
