import { describe, it, expect, afterEach } from "vitest";
import { mkdtemp, mkdir, readFile, writeFile, symlink, chmod, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { createHash } from "node:crypto";
import { assembleCandidate, candidateBaselineMasters, type CandidateAssemblyInput } from "../../server/modules/acgCellgen/candidateAssembly";
const hash = (s: string) => createHash("sha256").update(s).digest("hex");
const cell = (n: string, f = "A") => 'cell("' + n + '") { pin(A) { direction : input; } pin(Y) { direction : output; function : "' + f + '"; } }';
const lib = (cells: string, unit = "1ns") => 'library("research") { time_unit : "' + unit + '"; voltage_unit : "1V"; current_unit : "1mA"; capacitive_load_unit(1,pf); lu_table_template(t) { variable_1 : input_net_transition; } ' + cells + '}';
const macro = (n: string, site = "core") => 'MACRO ' + n + ' CLASS CORE ; SITE ' + site + ' ; SIZE 1 BY 2 ; PIN A DIRECTION INPUT ; PORT LAYER metal1 ; RECT 0 0 1 1 ; END END A END ' + n;
const lef = (macros: string) => 'VERSION 5.8 ; BUSBITCHARS "[]" ; DIVIDERCHAR "/" ; UNITS DATABASE MICRONS 1000 ; END UNITS ' + macros + ' END LIBRARY';
const fixtureRoots: string[] = [];
afterEach(async () => {
  for (const root of fixtureRoots.splice(0)) {
    for (const name of ["first", "second"]) await chmod(path.join(root, "output", name), 0o700).catch(() => {});
    await rm(root, { recursive: true, force: true });
  }
});
async function fixture() {
  const dir = await mkdtemp(path.join(tmpdir(), "assembly-"));
  fixtureRoots.push(dir);
  const parent = path.join(dir, "output"); await mkdir(parent, { mode: 0o700 });
  async function asset(n: string, content: string) {
    const p = path.join(dir, n); await writeFile(p, content); return { path: p, sha256: hash(content) };
  }
  const input: CandidateAssemblyInput = {
    baseline: { profile: "sky130-legacy", liberty: await asset("base.lib", lib(cell("old"))), lef: await asset("base.lef", lef(macro("old"))) },
    candidates: [
      { profile: "sky130-legacy", master: "old", operation: "replace", liberty: await asset("replacement.lib", lib(cell("old", "!A"))), lef: await asset("replacement.lef", lef(macro("old"))) },
      { profile: "sky130-legacy", master: "new", operation: "add", liberty: await asset("new.lib", lib(cell("new"))), lef: await asset("new.lef", lef(macro("new"))) },
    ],
    requiredMasters: ["new", "old"], expectedSite: "core", commonGds: await asset("common.gds", "gds"),
    outputParent: parent, outputName: "first",
  };
  return { input, dir };
}
describe("server candidate assembly", () => {
  it("adds and replaces explicitly, emitting deterministic complete libraries without qualification", async () => {
    const { input } = await fixture();
    const a = await assembleCandidate(input);
    const b = await assembleCandidate({ ...input, outputName: "second", candidates: [...input.candidates].reverse() });
    expect(await readFile(a.liberty.path, "utf8")).toContain('function : "!A"');
    expect(await readFile(a.liberty.path)).toEqual(await readFile(b.liberty.path));
    expect(await readFile(a.lef.path)).toEqual(await readFile(b.lef.path));
    expect(a.manifest).toEqual(b.manifest);
    expect((await assembleCandidate(input)).liberty).toEqual(a.liberty);
    expect(a.manifest.eligible).toBe(false);
    expect(a.manifest.commonGdsStatus).toBe("BOUND_ONLY_NOT_ASSEMBLED");
    expect(JSON.parse(await readFile(a.masterList.path, "utf8"))).toEqual(["new", "old"]);
    await expect(assembleCandidate({ ...input, requiredMasters: ["old"] })).rejects.toThrow();
  });
  it("keeps physical-only macros while requiring SITE on every logical master", async () => {
    const { input } = await fixture();
    const baseline = lef(macro("old") + ' MACRO support CLASS BLOCK ; SIZE 1 BY 2 ; END support');
    await writeFile(input.baseline.lef.path, baseline); input.baseline.lef.sha256 = hash(baseline);
    expect(await candidateBaselineMasters(input.baseline)).toEqual(["old"]);
    const out = await assembleCandidate(input);
    expect(await readFile(out.lef.path, "utf8")).toContain('MACRO support CLASS BLOCK');
    expect(out.manifest.eligible).toBe(false);
    const missing = baseline.replace('SITE core ;', '');
    await writeFile(input.baseline.lef.path, missing); input.baseline.lef.sha256 = hash(missing);
    await expect(candidateBaselineMasters(input.baseline)).rejects.toThrow("site");
    await expect(assembleCandidate({ ...input, outputName: "second" })).rejects.toThrow("site");
  });
  it("rejects adding a logical candidate over an existing physical-only macro", async () => {
    const { input } = await fixture();
    const baseline = lef(macro("old") + ' MACRO new CLASS BLOCK ; SIZE 1 BY 2 ; END new');
    await writeFile(input.baseline.lef.path, baseline); input.baseline.lef.sha256 = hash(baseline);
    await expect(assembleCandidate(input)).rejects.toThrow("operation");
  });
  it("matches quoted LEF macro and pin end names", async () => {
    const { input } = await fixture();
    for (const ref of [input.baseline.lef, input.candidates[0].lef, input.candidates[1].lef]) {
      const original = await readFile(ref.path, "utf8");
      const quoted = original.replace(/MACRO (old|new)/g, 'MACRO "$1"')
        .replace(/END (old|new)(?=\s|$)/g, 'END "$1"')
        .replace("PIN A", 'PIN "A"').replace("END A", 'END "A"');
      await writeFile(ref.path, quoted); ref.sha256 = hash(quoted);
    }
    expect((await assembleCandidate(input)).manifest.eligible).toBe(false);
  });
  it("reads authenticated baseline masters and refuses a lost publication fence", async () => {
    const { input } = await fixture();
    expect(await candidateBaselineMasters(input.baseline)).toEqual(["old"]);
    expect(await candidateBaselineMasters(input.baseline, "core")).toEqual(["old"]);
    await expect(candidateBaselineMasters(input.baseline, "wrong_site")).rejects.toThrow("site");
    await expect(assembleCandidate({ ...input, ownsFence: () => false })).rejects.toThrow("fence lost");
    const built = await assembleCandidate(input);
    await expect(assembleCandidate({ ...input, ownsFence: () => false })).rejects.toThrow("fence lost");
    expect(built.manifest.eligible).toBe(false);
  });
  it("rejects profile, site, units, missing masters and duplicate candidates", async () => {
    const { input } = await fixture();
    await expect(assembleCandidate({ ...input, candidates: [{ ...input.candidates[0], profile: "gf180-strict" }] })).rejects.toThrow("profile");
    await expect(assembleCandidate({ ...input, expectedSite: "other" })).rejects.toThrow("site");
    await expect(assembleCandidate({ ...input, candidates: [input.candidates[0], input.candidates[0]] })).rejects.toThrow("duplicate");
    await expect(assembleCandidate({ ...input, requiredMasters: ["new"] })).rejects.toThrow("required master");
    const p = input.candidates[0].liberty.path; const value = lib(cell("old"), "1ps"); await writeFile(p, value);
    input.candidates[0].liberty.sha256 = hash(value);
    await expect(assembleCandidate(input)).rejects.toThrow("context");
  });
  it("rejects changed hash, collisions, inconsistent names and symlinked inputs", async () => {
    const { input, dir } = await fixture();
    await writeFile(input.candidates[0].lef.path, "tampered");
    await expect(assembleCandidate(input)).rejects.toThrow("hash mismatch");
    const x = await fixture(); x.input.candidates[0].operation = "add";
    await expect(assembleCandidate(x.input)).rejects.toThrow("operation");
    const y = await fixture(); y.input.candidates[0].master = "wrong";
    await expect(assembleCandidate(y.input)).rejects.toThrow("candidate master");
    const target = path.join(dir, "link"); await symlink(input.baseline.liberty.path, target);
    input.baseline.liberty.path = target;
    await expect(assembleCandidate(input)).rejects.toThrow("canonical");
  });
  it("refuses a modified committed output on retry", async () => {
    const { input } = await fixture(); const out = await assembleCandidate(input);
    await chmod(out.liberty.path, 0o600);
    await writeFile(out.liberty.path, "tampered");
    await expect(assembleCandidate(input)).rejects.toThrow("hash mismatch");
  });
  it("rejects malformed nested content and duplicate cells", async () => {
    const { input } = await fixture();
    for (const value of [lib(cell("old") + cell("old")), lib('cell("old") { pin(A) { direction : input; }')]) {
      await writeFile(input.baseline.liberty.path, value); input.baseline.liberty.sha256 = hash(value);
      await expect(assembleCandidate(input)).rejects.toThrow();
    }
  });
});
