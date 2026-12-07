import { createHash, randomUUID } from "node:crypto";
import { spawn } from "node:child_process";
import { constants } from "node:fs";
import * as fs from "node:fs/promises";
import * as path from "node:path";
import type { AssemblyRef } from "./candidateAssembly";
import { acquireAssemblyLock } from "./candidateAssemblyLock";

export type CandidateGdsAssemblyInput = {
  python: AssemblyRef;
  sources: AssemblyRef[];
  baselineGds: AssemblyRef[];
  /** Server-owned policy; never supplied by an HTTP client. */
  replacementPolicy?: {
    referenceGds: AssemblyRef[];
    treatmentBaselineGds: AssemblyRef[];
    referenceRequiredMasters: string[];
    operations: Record<string, "add" | "replace">;
  };
  candidates: { master: string; gds: AssemblyRef }[];
  requiredMasters: string[];
  outputParent: string;
  outputName: string;
  timeoutMs: number;
  /** Server-side claim check; never supplied by a client. */
  ownsFence?: () => boolean;
};
const SOURCE_NAMES = ["common_gds_assembly.py", "common_gds_audit.py", "physical_bringup_prepare.py", "support_role_resolver.py", "latch_row_pair.py"];
const sha = (b: Uint8Array) => createHash("sha256").update(b).digest("hex");
function requireValue(value: unknown, reason: string): asserts value { if (!value) throw new Error(reason); }
async function checked(ref: AssemblyRef): Promise<Buffer> {
  requireValue(path.isAbsolute(ref.path) && /^[a-f0-9]{64}$/.test(ref.sha256), "invalid pinned reference");
  requireValue(await fs.realpath(ref.path) === path.resolve(ref.path), "reference must be canonical");
  const f = await fs.open(ref.path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const st = await f.stat(); requireValue(st.isFile() && st.size <= 128 * 1024 * 1024, "invalid reference size");
    const b = await f.readFile(); requireValue(sha(b) === ref.sha256, "reference hash mismatch: " + ref.path);
    return b;
  } finally { await f.close(); }
}
function gdsNames(data: Buffer): Set<string> {
  let i = 0, inStructure = false, named = false, ended = false;
  const names = new Set<string>();
  while (i < data.length) {
    requireValue(i + 4 <= data.length, "truncated GDS");
    const size = data.readUInt16BE(i), kind = data[i + 2], type = data[i + 3];
    requireValue(size >= 4 && size % 2 === 0 && i + size <= data.length, "invalid GDS record");
    if (kind === 5) { requireValue(!inStructure, "nested GDS"); inStructure = true; named = false; }
    if (kind === 6) {
      requireValue(inStructure && !named && type === 6, "invalid GDS structure name");
      const name = data.subarray(i + 4, i + size).toString("ascii").replace(/\0+$/, "");
      requireValue(/^[A-Za-z_][A-Za-z0-9_$]*$/.test(name) && !names.has(name), "invalid or duplicate GDS structure");
      names.add(name); named = true;
    }
    if (kind === 7) { requireValue(inStructure && named, "invalid GDS structure end"); inStructure = false; }
    if (kind === 4) { requireValue(!inStructure && i + size === data.length, "invalid GDS end"); ended = true; }
    i += size;
  }
  requireValue(ended && names.size > 0, "incomplete GDS"); return names;
}
/** Remove only complete explicitly named top structures; retain all other bytes. */
function filterStructures(data: Buffer, remove: Set<string>) {
  const chunks: Buffer[] = []; const removed: string[] = [];
  let i = 0, start = -1, current = "";
  while (i < data.length) {
    const size = data.readUInt16BE(i), kind = data[i + 2];
    if (kind === 5) { start = i; current = ""; }
    if (start >= 0 && kind === 6) current = data.subarray(i + 4, i + size).toString("ascii").replace(/\0+$/, "");
    if (start < 0) chunks.push(data.subarray(i, i + size));
    if (kind === 7) {
      requireValue(start >= 0 && current.length > 0, "invalid structure during filtering");
      if (remove.has(current)) removed.push(current); else chunks.push(data.subarray(start, i + size));
      start = -1;
    }
    i += size;
  }
  return { bytes: Buffer.concat(chunks), removed };
}
async function run(argv: string[], timeoutMs: number, signal?: AbortSignal) {
  requireValue(!signal?.aborted, "assembly cancelled");
  await new Promise<void>((resolve, reject) => {
    const child = spawn(argv[0], argv.slice(1), {
      detached: true, stdio: ["ignore", "ignore", "pipe"],
      env: { PATH: "/usr/bin:/bin", LC_ALL: "C", PYTHONNOUSERSITE: "1", PYTHONDONTWRITEBYTECODE: "1" },
    });
    let message = "", reason: string | undefined, settled = false;
    let hard: NodeJS.Timeout | undefined;
    const kill = (s: NodeJS.Signals) => { if (child.pid) { try { process.kill(-child.pid, s); } catch (e: any) { if (e.code !== "ESRCH") reason = "process cleanup unknown"; } } };
    const stop = (why: string) => { reason ??= why; kill("SIGTERM"); hard ??= setTimeout(() => kill("SIGKILL"), 1000); };
    const timer = setTimeout(() => stop("assembly deadline exceeded"), timeoutMs);
    const abort = () => stop("assembly cancelled");
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) abort();
    child.stderr?.on("data", (b: Buffer) => { if (message.length < 8192) message += b.toString("utf8").slice(0, 8192 - message.length); });
    const done = (err?: Error) => {
      if (settled) return; settled = true; clearTimeout(timer); if (hard) clearTimeout(hard); signal?.removeEventListener("abort", abort);
      if (err) reject(err); else resolve();
    };
    child.once("error", e => done(e));
    child.once("close", code => {
      // This non-daemonized stdlib-only script owns a fresh session. Always kill the
      // session on timeout/cancel and never convert a failed child into a successful result.
      if (reason) { kill("SIGKILL"); done(new Error(reason)); }
      else if (code !== 0) done(new Error("GDS assembly failed: " + message));
      else done();
    });
  });
}
/** Geometry-only merge; no site compatibility, qualification, or PPA claim. */
export async function assembleCandidateGds(input: CandidateGdsAssemblyInput, signal?: AbortSignal) {
  const began = performance.now();
  const remaining = () => input.timeoutMs - (performance.now() - began);
  const fence = () => { requireValue(!input.ownsFence || input.ownsFence(), "assembly worker fence lost"); requireValue(!signal?.aborted, "assembly cancelled"); requireValue(remaining() > 0, "assembly deadline exceeded"); };
  requireValue(Number.isInteger(input.timeoutMs) && input.timeoutMs >= 1000 && input.timeoutMs <= 120000, "invalid deadline");
  requireValue(input.baselineGds.length > 0 && input.candidates.length > 0 &&
    input.requiredMasters.length > 0 && new Set(input.requiredMasters).size === input.requiredMasters.length, "empty or duplicate assembly inputs");
  requireValue(new Set(input.candidates.map(x => x.master)).size === input.candidates.length, "duplicate candidate master");
  requireValue(input.candidates.every(c => /^[A-Za-z_][A-Za-z0-9_$]*$/.test(c.master) && input.requiredMasters.includes(c.master)), "candidate master not required");
  requireValue(/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(input.outputName) && input.outputName !== "." && input.outputName !== "..", "invalid output name");
  requireValue(input.sources.length === SOURCE_NAMES.length && new Set(input.sources.map(x => path.basename(x.path))).size === SOURCE_NAMES.length &&
    input.sources.every(x => SOURCE_NAMES.includes(path.basename(x.path))), "incomplete source closure");
  await checked(input.python);
  const sourceBytes = await Promise.all(input.sources.map(checked));
  const policy = input.replacementPolicy;
  if (policy) {
    requireValue(policy.referenceGds.length > 0 && policy.treatmentBaselineGds.length > 0 &&
      JSON.stringify(policy.treatmentBaselineGds) === JSON.stringify(input.baselineGds), "treatment baseline must match baselineGds");
    requireValue(policy.referenceRequiredMasters.length > 0 &&
      new Set(policy.referenceRequiredMasters).size === policy.referenceRequiredMasters.length, "invalid reference master list");
    requireValue(Object.keys(policy.operations).length === input.candidates.length &&
      input.candidates.every(c => policy.operations[c.master] === "add" || policy.operations[c.master] === "replace"),
      "candidate operation mapping mismatch");
  }
  const referenceGds = policy?.referenceGds ?? input.baselineGds;
  const referenceBytes = await Promise.all(referenceGds.map(checked));
  const baselineBytes = await Promise.all(input.baselineGds.map(checked));
  const candidateBytes = await Promise.all(input.candidates.map(x => checked(x.gds)));
  const baselineSets = baselineBytes.map(gdsNames);
  const referenceNames = new Set(referenceBytes.flatMap(b => [...gdsNames(b)]));
  if (policy) requireValue(policy.referenceRequiredMasters.every(n => referenceNames.has(n)), "reference required master missing");
  const removedMasters = new Set<string>();
  input.candidates.forEach((c, i) => {
    requireValue(gdsNames(candidateBytes[i]).has(c.master), "candidate GDS lacks declared master: " + c.master);
    const count = baselineSets.filter(set => set.has(c.master)).length;
    const op = policy?.operations[c.master] ?? "add";
    if (op === "replace") {
      requireValue(count === 1, "replacement master must have exactly one treatment baseline definition: " + c.master);
      removedMasters.add(c.master);
    } else requireValue(count === 0, "same-name GDS replacement is unsupported without explicit server policy: " + c.master);
  });
  const parent = await fs.realpath(input.outputParent);
  requireValue(parent === path.resolve(input.outputParent) && path.isAbsolute(input.outputParent), "output parent must be canonical");
  const stat = await fs.stat(parent); requireValue(stat.isDirectory() && (stat.mode & 0o077) === 0, "output parent must be private");
  const dest = path.join(parent, input.outputName), tmp = path.join(parent, "." + input.outputName + "." + randomUUID());
  const releaseLock = await acquireAssemblyLock(parent, input.outputName);
  try {
    let exists = false;
    try { const st = await fs.lstat(dest); requireValue(st.isDirectory() && !st.isSymbolicLink(), "invalid existing output"); exists = true; }
    catch (e: any) { if (e.code !== "ENOENT") throw e; }
    const identity = { baselineGds: input.baselineGds, replacementPolicy: policy ?? null, candidates: input.candidates, requiredMasters: [...input.requiredMasters].sort(),
      python: input.python, sources: input.sources };
    if (exists) {
      fence();
      const manifestPath = path.join(dest, "manifest.json");
      requireValue(await fs.realpath(manifestPath) === manifestPath, "manifest must be canonical");
      const mf = await fs.open(manifestPath, constants.O_RDONLY | constants.O_NOFOLLOW);
      let rawManifest: Buffer;
      try { const st = await mf.stat(); requireValue(st.isFile() && st.size <= 1024 * 1024, "invalid manifest"); rawManifest = await mf.readFile(); }
      finally { await mf.close(); }
      const existing = JSON.parse(rawManifest.toString("utf8"));
      requireValue(existing.schema === "acg.candidate-common-gds.v1" && existing.eligible === false &&
        JSON.stringify(existing.identity) === JSON.stringify(identity), "existing assembly identity mismatch");
      const commonGds = { path: path.join(dest, "common.gds"), sha256: existing.commonGdsSha256 };
      const evidence = { path: path.join(dest, "evidence.json"), sha256: existing.evidenceSha256 };
      const rawRef = { path: path.join(dest, "script-evidence.json"), sha256: existing.scriptEvidenceSha256 };
      await Promise.all([checked(commonGds), checked(evidence), checked(rawRef),
        ...(existing.derivatives ?? []).map((d: {file: string; sha256: string}) => checked({path:path.join(dest,d.file),sha256:d.sha256}))]); fence();
      return { directory: dest, commonGds, evidence, manifest: { path: path.join(dest, "manifest.json"), sha256: sha(rawManifest) }, eligible: false as const };
    }
    fence();
    await fs.mkdir(tmp, { mode: 0o700 });
    const staged = await Promise.all(input.sources.map(async (ref, i) => {
      const p = path.join(tmp, path.basename(ref.path)); await fs.writeFile(p, sourceBytes[i], { flag: "wx", mode: 0o400 });
      return { path: p, sha256: ref.sha256 };
    }));
    const put = async (file: string, data: string | Buffer): Promise<AssemblyRef> => {
      const p = path.join(tmp, file), b = Buffer.from(data); const f = await fs.open(p, "wx", 0o400);
      try { await f.writeFile(b); await f.sync(); } finally { await f.close(); }
      return { path: p, sha256: sha(b) };
    };
    const refs = [...referenceGds, ...input.baselineGds, ...input.candidates.map(c => c.gds)];
    const derivatives: {file:string;sha256:string;source:AssemblyRef;removed:string[]}[] = [];
    const treatment: AssemblyRef[] = [];
    for (let i = 0; i < baselineBytes.length; i++) {
      const filtered = filterStructures(baselineBytes[i], removedMasters);
      if (filtered.removed.length === 0) { treatment.push(input.baselineGds[i]); continue; }
      const file = "treatment-base-" + i + ".gds";
      const ref = await put(file, filtered.bytes);
      derivatives.push({ file, sha256: ref.sha256, source: input.baselineGds[i], removed: filtered.removed.sort() });
      if ([...baselineSets[i]].some(n => !removedMasters.has(n))) treatment.push(ref);
    }
    treatment.push(...input.candidates.map(c => c.gds));
    const toMapping = (names: string[]) => Object.fromEntries([...names].sort().map((n, i) => [String(i), { master: n }]));
    const bringup = { branches: {
      reference: { mapping: toMapping(policy?.referenceRequiredMasters ?? input.requiredMasters), support: {} },
      treatment: { mapping: toMapping(input.requiredMasters), support: {} } },
      gdsSources: { reference: policy ? referenceGds : [...referenceGds, ...input.candidates.map(c => c.gds)], treatment } };
    const bringupRef = await put("bringup.json", JSON.stringify(bringup));
    const request = await put("request.json", JSON.stringify({ schemaVersion: "acg.common-gds-assembly.request.v1", bringup: bringupRef,
      additionalSources: [], missingRoles: [], sources: staged }));
    fence();
    await run([input.python.path, "-B", path.join(tmp, "common_gds_assembly.py"), "--request", request.path,
      "--request-sha256", request.sha256, "--output", path.join(tmp, "common.gds"), "--evidence", path.join(tmp, "script-evidence.json")], Math.max(1, remaining()), signal);
    const raw = await fs.readFile(path.join(tmp, "script-evidence.json"));
    const evidence = JSON.parse(raw.toString("utf8"));
    const gds = await fs.readFile(path.join(tmp, "common.gds"));
    requireValue(evidence?.schemaVersion === "acg.common-gds-assembly.evidence.v1" &&
      evidence.bundle?.path === path.join(tmp, "common.gds") && evidence.bundle?.sha256 === sha(gds), "script output mismatch");
    const outputNames = gdsNames(gds);
    requireValue(input.requiredMasters.every(x => outputNames.has(x)) &&
      (policy?.referenceRequiredMasters ?? input.requiredMasters).every(x => outputNames.has(x)), "output master missing");
    await Promise.all([checked(input.python), ...input.sources.map(checked), ...refs.map(checked)]);
    const publishedEvidence = { schema: "acg.candidate-common-gds.provenance.v1", eligible: false,
      sourceInputs: refs, derivatives, requiredMasters: [...input.requiredMasters].sort(),
      commonGds: { path: path.join(dest, "common.gds"), sha256: sha(gds) },
      executionEvidence: { path: path.join(dest, "script-evidence.json"), sha256: sha(raw) },
      limitation: "Execution receipt preserves original temporary paths; this wrapper binds stable output and original input refs without claiming qualification." };
    const normalizedEvidence = await put("evidence.json", JSON.stringify(publishedEvidence, null, 2) + "\n");
    const manifestData = { schema: "acg.candidate-common-gds.v1", eligible: false,
      limitation: "Geometry-only superset; no site compatibility, physical qualification, or admission. Same-name conflicts between reference and treatment are rejected.",
      identity, derivatives, scriptEvidenceSha256: sha(raw), evidenceSha256: normalizedEvidence.sha256, commonGdsSha256: sha(gds) };
    await put("manifest.json", JSON.stringify(manifestData, null, 2) + "\n");
    for (const file of ["common.gds", "script-evidence.json"]) { const f = await fs.open(path.join(tmp, file), "r"); try { await f.sync(); } finally { await f.close(); } }
    const d = await fs.open(tmp, "r"); try { await d.sync(); } finally { await d.close(); }
    await fs.chmod(tmp, 0o500); fence(); await fs.rename(tmp, dest);
    const pd = await fs.open(parent, "r"); try { await pd.sync(); } finally { await pd.close(); }
    const manifest = await fs.readFile(path.join(dest, "manifest.json"));
    return { directory: dest, commonGds: { path: path.join(dest, "common.gds"), sha256: sha(gds) },
      evidence: { path: path.join(dest, "evidence.json"), sha256: normalizedEvidence.sha256 },
      manifest: { path: path.join(dest, "manifest.json"), sha256: sha(manifest) }, eligible: false as const };
  } finally {
    await releaseLock();
    await fs.chmod(tmp, 0o700).catch(() => {}); await fs.rm(tmp, { recursive: true, force: true });
  }
}
