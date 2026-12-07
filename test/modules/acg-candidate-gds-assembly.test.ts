import { afterEach, describe, expect, it } from "vitest";
import { chmod, mkdtemp, mkdir, readFile, realpath, rm, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { spawn } from "node:child_process";
import { acquireAssemblyLock, recoverAssemblyLock } from "../../server/modules/acgCellgen/candidateAssemblyLock";
import { tmpdir } from "node:os";
import path from "node:path";
import { assembleCandidateGds, type CandidateGdsAssemblyInput } from "../../server/modules/acgCellgen/candidateGdsAssembly";
const hash = (b: Buffer) => createHash("sha256").update(b).digest("hex");
function rec(kind: number, type: number, data = Buffer.alloc(0)) {
  const out = Buffer.alloc(4 + data.length); out.writeUInt16BE(out.length); out[2] = kind; out[3] = type; data.copy(out, 4); return out;
}
function real8(n: number) {
  let exponent = 64; while (n < 1 / 16) { n *= 16; exponent--; }
  while (n >= 1) { n /= 16; exponent++; }
  const out = Buffer.alloc(8); out[0] = exponent;
  const mantissa = BigInt(Math.round(n * 2 ** 56));
  for (let i = 0; i < 7; i++) out[7 - i] = Number((mantissa >> BigInt(i * 8)) & 255n);
  return out;
}
function gds(master: string) {
  let name = Buffer.from(master); if (name.length % 2) name = Buffer.concat([name, Buffer.from([0])]);
  return Buffer.concat([rec(0, 2, Buffer.from([0, 3])), rec(1, 2, Buffer.alloc(24)), rec(2, 6, Buffer.from("LB")),
    rec(3, 5, Buffer.concat([real8(0.00025), real8(0.00025e-6)])),
    rec(5, 2, Buffer.alloc(24)), rec(6, 6, name), rec(7, 0), rec(4, 0)]);
}
function gdsCells(cells: { name: string; marker: number; ref?: string }[]) {
  const str = (s: string) => { const b = Buffer.from(s); return b.length % 2 ? Buffer.concat([b, Buffer.from([0])]) : b; };
  return Buffer.concat([rec(0, 2, Buffer.from([0, 3])), rec(1, 2, Buffer.alloc(24)), rec(2, 6, Buffer.from("LB")),
    rec(3, 5, Buffer.concat([real8(0.00025), real8(0.00025e-6)])), ...cells.flatMap(c => [rec(5, 2, Buffer.alloc(24)), rec(6, 6, str(c.name)),
      rec(8, 0), rec(13, 2, Buffer.from([0, c.marker])), rec(17, 0),
      ...(c.ref ? [rec(10, 0), rec(18, 6, str(c.ref)), rec(17, 0)] : []), rec(7, 0)]), rec(4, 0)]);
}
function inspectCells(data: Buffer) {
  const out: Record<string, { marker?: number; refs: string[] }> = {}; let current = "";
  for (let i = 0; i < data.length;) { const n = data.readUInt16BE(i), k = data[i + 2], v = data.subarray(i + 4, i + n);
    if (k === 6) { current = v.toString("ascii").replace(/\0+$/, ""); out[current] = { refs: [] }; }
    if (k === 13) out[current].marker = v.readUInt16BE();
    if (k === 18) out[current].refs.push(v.toString("ascii").replace(/\0+$/, ""));
    i += n;
  } return out;
}
const roots: string[] = [];
afterEach(async () => {
  for (const dir of roots.splice(0)) {
    await chmod(path.join(dir, "out", "bundle"), 0o700).catch(() => {});
    await rm(dir, { recursive: true, force: true });
  }
});
async function fixture() {
  const root = await mkdtemp(path.join(tmpdir(), "gds-assembly-")); roots.push(root);
  const out = path.join(root, "out"); await mkdir(out, { mode: 0o700 });
  const ref = async (p: string) => ({ path: p, sha256: hash(await readFile(p)) });
  const write = async (name: string, bytes: Buffer) => { const p = path.join(root, name); await writeFile(p, bytes); return ref(p); };
  const names = ["common_gds_assembly.py", "common_gds_audit.py", "physical_bringup_prepare.py", "support_role_resolver.py", "latch_row_pair.py"];
  const base = "/home/duhaochen/website-trial-v1/scripts/acg_cellgen";
  const input: CandidateGdsAssemblyInput = {
    python: await ref(await realpath("/usr/bin/python3")),
    sources: await Promise.all(names.map(n => ref(path.join(base, n)))),
    baselineGds: [await write("base.gds", gds("base"))],
    candidates: [{ master: "candidate", gds: await write("candidate.gds", gds("candidate")) }],
    requiredMasters: ["base", "candidate"], outputParent: out, outputName: "bundle", timeoutMs: 10000,
  };
  return { input };
}
describe("candidate GDS adapter", () => {
  it("runs the existing Python assembler on synthetic GDS and binds evidence", async () => {
    const { input } = await fixture(); const out = await assembleCandidateGds(input);
    expect(hash(await readFile(out.commonGds.path))).toBe(out.commonGds.sha256);
    const ev = JSON.parse(await readFile(out.evidence.path, "utf8"));
    expect(ev.commonGds).toEqual(out.commonGds); expect(out.eligible).toBe(false);
    expect(ev.requiredMasters).toEqual(["base", "candidate"]);
    expect((await assembleCandidateGds(input)).commonGds).toEqual(out.commonGds);
    await expect(assembleCandidateGds({ ...input, requiredMasters: ["candidate"] })).rejects.toThrow("identity mismatch");
    await chmod(out.commonGds.path, 0o600); await writeFile(out.commonGds.path, "bad");
    await expect(assembleCandidateGds(input)).rejects.toThrow("hash mismatch");
  });
  it("rejects same-name replacement, wrong master and tampered inputs", async () => {
    const { input } = await fixture();
    await expect(assembleCandidateGds({ ...input, candidates: [{ master: "base", gds: input.baselineGds[0] }] })).rejects.toThrow("same-name");
    await expect(assembleCandidateGds({ ...input, candidates: [{ master: "base", gds: input.candidates[0].gds }] })).rejects.toThrow("lacks declared");
    await writeFile(input.candidates[0].gds.path, "bad");
    await expect(assembleCandidateGds(input)).rejects.toThrow("hash mismatch");
  });
  it("replaces only the treatment top and preserves hierarchy and reference masters", async () => {
    const { input } = await fixture(); const root = path.dirname(input.outputParent);
    const put = async (name: string, data: Buffer) => { const p = path.join(root, name); await writeFile(p, data); return { path: p, sha256: hash(data) }; };
    const baseline = await put("treatment.gds", gdsCells([{name:"old",marker:1},{name:"keep",marker:2},{name:"parent",marker:3,ref:"old"}]));
    const candidate = await put("replacement.gds", gdsCells([{name:"old",marker:9}]));
    const reference = await put("reference.gds", gdsCells([{name:"official",marker:4}]));
    const next: CandidateGdsAssemblyInput = { ...input, baselineGds:[baseline], candidates:[{master:"old",gds:candidate}],
      requiredMasters:["old","keep","parent"], replacementPolicy:{referenceGds:[reference],treatmentBaselineGds:[baseline], referenceRequiredMasters:["official"], operations:{old:"replace"}} };
    const result = await assembleCandidateGds(next); const cells = inspectCells(await readFile(result.commonGds.path));
    expect(cells.old.marker).toBe(9); expect(cells.keep.marker).toBe(2); expect(cells.parent.refs).toEqual(["old"]); expect(cells.official.marker).toBe(4);
    expect((await assembleCandidateGds(next)).commonGds).toEqual(result.commonGds);
  });
  it("rejects conflicting reference or shared descendant structures", async () => {
    const { input } = await fixture(); const root = path.dirname(input.outputParent);
    const put = async (name: string, data: Buffer) => { const p = path.join(root, name); await writeFile(p, data); return { path:p, sha256:hash(data) }; };
    const baseline = await put("treat.gds", gdsCells([{name:"old",marker:1},{name:"child",marker:2}]));
    const reference = await put("ref.gds", gdsCells([{name:"old",marker:3}]));
    const candidate = await put("new.gds", gdsCells([{name:"old",marker:9}]));
    const next: CandidateGdsAssemblyInput = {...input, baselineGds:[baseline],candidates:[{master:"old",gds:candidate}],requiredMasters:["old","child"],
      replacementPolicy:{referenceGds:[reference],treatmentBaselineGds:[baseline],referenceRequiredMasters:["old"],operations:{old:"replace"}}};
    await expect(assembleCandidateGds(next)).rejects.toThrow(/conflict/i);
    const safeRef = await put("safe.gds", gdsCells([{name:"official",marker:4}]));
    const badChild = await put("bad-child.gds", gdsCells([{name:"old",marker:9},{name:"child",marker:8}]));
    await expect(assembleCandidateGds({...next,candidates:[{master:"old",gds:badChild}], replacementPolicy:{...next.replacementPolicy!,referenceGds:[safeRef],referenceRequiredMasters:["official"]}})).rejects.toThrow(/conflict/i);
    await expect(assembleCandidateGds({...next,replacementPolicy:{...next.replacementPolicy!,operations:{old:"add"}}})).rejects.toThrow("same-name");
    const sameRef = await put("same-ref.gds", gdsCells([{name:"old",marker:9}]));
    const ok = await assembleCandidateGds({...next,replacementPolicy:{...next.replacementPolicy!,referenceGds:[sameRef]}});
    expect(inspectCells(await readFile(ok.commonGds.path)).old.marker).toBe(9);
    await expect(assembleCandidateGds({...next,candidates:[{master:"child",gds:candidate}],requiredMasters:["child"],replacementPolicy:{...next.replacementPolicy!,operations:{child:"replace"}}})).rejects.toThrow("lacks declared");
  });
  it("stops a running child on cancellation", async () => {
    const { input } = await fixture();
    const fake = path.join(input.outputParent, "slow-python");
    await writeFile(fake, "#!/bin/sh\nexec sleep 30\n", { mode: 0o700 });
    input.python = { path: fake, sha256: hash(await readFile(fake)) };
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 100);
    try { await expect(assembleCandidateGds(input, abort.signal)).rejects.toThrow("cancelled"); }
    finally { clearTimeout(timer); }
  });
  it("recovers a dead worker lock only under exclusive recovery and refuses a live owner", async () => {
    const { input } = await fixture();
    const release = await acquireAssemblyLock(input.outputParent, input.outputName);
    await expect(recoverAssemblyLock(input.outputParent, input.outputName, { exclusiveWorkerFence: true })).rejects.toThrow("owner is live");
    await release();
    const lockPath = path.join(input.outputParent, "." + input.outputName + ".lock");
    const code = 'const fs=require("fs"); const stat=fs.readFileSync("/proc/self/stat","utf8"); const tail=stat.slice(stat.lastIndexOf(")")+2).trim().split(/\\s+/); fs.writeFileSync(process.argv[1], JSON.stringify({pid:process.pid,boot:fs.readFileSync("/proc/sys/kernel/random/boot_id","utf8").trim(),startTicks:tail[19]}),{flag:"wx"}); process.kill(process.pid,"SIGKILL");';
    await new Promise<void>((resolve, reject) => {
      const child = spawn(process.execPath, ["-e", code, lockPath], { stdio: "ignore" });
      child.once("error", reject); child.once("exit", (_code, signal) => signal === "SIGKILL" ? resolve() : reject(new Error("child did not crash")));
    });
    expect(await recoverAssemblyLock(input.outputParent, input.outputName, { exclusiveWorkerFence: true })).toBe(true);
    expect((await assembleCandidateGds(input)).eligible).toBe(false);
  });
  it("does not let an old release unlink a replacement lock", async () => {
    const { input } = await fixture();
    const release = await acquireAssemblyLock(input.outputParent, input.outputName);
    const lockPath = path.join(input.outputParent, "." + input.outputName + ".lock");
    await rm(lockPath); await writeFile(lockPath, "replacement");
    await expect(release()).rejects.toThrow("ownership changed");
    expect(await readFile(lockPath, "utf8")).toBe("replacement");
  });
  it("rejects a lost worker fence", async () => {
    const { input } = await fixture();
    await expect(assembleCandidateGds({ ...input, ownsFence: () => false })).rejects.toThrow("fence lost");
  });
  it("fails before starting when already cancelled", async () => {
    const { input } = await fixture(); const abort = new AbortController(); abort.abort();
    await expect(assembleCandidateGds(input, abort.signal)).rejects.toThrow("cancelled");
  });
});
