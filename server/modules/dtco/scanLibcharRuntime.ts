import fs from "node:fs/promises";
import path from "node:path";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import type { DraftValidationContextV1, InputFileV1, JobPlanV1, JsonObject, StepExecutionContextV1, ToolConfigurationSnapshotV1 } from "../../../shared/contracts/v1.ts";
import { scanGridIndex, scanGridSteps, type DtcoScanLock } from "../../../shared/contracts/dtcoScan.ts";
import { loadScanScorePolicy, calibratedWns } from "./scanScorePolicy.ts";
import type { ScanNativeRuntime } from "./scanAdapters.ts";
import type { LoadedScanLock } from "./scanLock.ts";
import { verifyNgspiceStartup, verifyNgspiceEnvironment, verifyNgspiceWorkspace, type ScanNgspiceStartup } from "./scanNgspiceStartup.ts";

export interface ScanLibcharConfig {
  ngspiceStartup?: ScanNgspiceStartup;
  configAsset: string;
  pythonToolId: string;
  ngspiceToolId: string;
  libcharxRoot: string;
  libcharxSourceDigest: string;
  scriptSha256: string;
  helperSha256: string;
  modelPaths: string[];
  modelEntryPath: string;
  modelSection: string | null;
  pointPhysicalLayouts: Record<string, { provenanceAsset: string; lefPath: string }>;
  slewSeconds: number[];
  loadFarads: number[];
  powerWindowSeconds: number;
  powerTimeStepSeconds: number;
  powerPlateauTimeStepSeconds?: number;
  spiceScale?: "1u" | null;
  loadDefinition?: JsonObject;
  cells: { name: string; inputs: string[]; output: string; power: string; ground: string; bodyPins?: Record<string,string>; function: string; truthTable: Record<string, 0 | 1> }[];
}
const script = fileURLToPath(new URL("../../../scripts/dtco/scan_libchar.py", import.meta.url));
const helper = fileURLToPath(new URL("../../../scripts/ppa/characterize.py", import.meta.url));
const hash = (v: string | Buffer) => createHash("sha256").update(v).digest("hex");
const canonical = (v: unknown): string => Array.isArray(v) ? `[${v.map(canonical).join(",")}]` : v && typeof v === "object" ? `{${Object.keys(v).sort().map(k => `${JSON.stringify(k)}:${canonical((v as Record<string, unknown>)[k])}`).join(",")}}` : JSON.stringify(v);
const validHash = (s: string) => typeof s === "string" && /^[a-f0-9]{64}$/.test(s);
const ident = (s: string) => typeof s === "string" && /^[A-Za-z_][A-Za-z0-9_]*$/.test(s);
const positive = (v: number) => typeof v === "number" && Number.isFinite(v) && v > 0;
export function scanPhysicalPointKey(widthUm: number, lengthUm: number, lock: Pick<DtcoScanLock, "widthStepUm" | "lengthStepUm"> = {}): string {
  const steps = scanGridSteps(lock);
  return `w${scanGridIndex(widthUm, steps.widthStepUm)}_l${scanGridIndex(lengthUm, steps.lengthStepUm)}`;
}
const grid = (v: number[]) => Array.isArray(v) && v.length > 0 && v.length <= 5 && v.every(positive) && v.every((n, i) => i === 0 || n > v[i - 1]!);
const error = (message: string) => ({ valid: false, errors: [{ type: "configuration" as const, code: "SCAN_LIBCHAR_UNAVAILABLE", message, stepId: null, retryable: false, details: null }], warnings: [] as string[] });
const asset = (loaded: LoadedScanLock, name: string, role: string) => {
  const matches = loaded.assets.filter(a => a.path === name && a.role === role);
  if (matches.length !== 1) throw new Error("required locked asset is missing: " + role);
  return matches[0]!;
};
export async function scanLibcharSourceDigest(root: string): Promise<string> {
  const base = await fs.realpath(root);
  if (base !== root || !path.isAbsolute(root)) throw new Error("invalid LibCharX root");
  const files: Record<string, string> = {};
  async function walk(dir: string): Promise<void> {
    for (const entry of await fs.readdir(dir, { withFileTypes: true })) {
      const filename = path.join(dir, entry.name);
      if (entry.isSymbolicLink()) throw new Error("symlink in LibCharX sources");
      if (entry.isDirectory()) await walk(filename);
      else if (entry.isFile() && entry.name.endsWith(".py")) files[path.relative(base, filename)] = hash(await fs.readFile(filename));
    }
  }
  await walk(path.join(base, "libcharx"));
  if (!Object.keys(files).length) throw new Error("LibCharX source missing");
  return hash(canonical(files));
}
async function fileInWorkspace(ctx: StepExecutionContextV1, f: InputFileV1): Promise<string> {
  if (!f.relativePath || path.isAbsolute(f.relativePath) || f.relativePath.split(/[\\/]/).includes("..")) throw new Error("invalid input path");
  const root = await fs.realpath(ctx.workspacePath);
  const filename = path.resolve(root, "input", f.relativePath);
  if (!filename.startsWith(path.join(root, "input") + path.sep) || await fs.realpath(filename) !== filename) throw new Error("input escapes workspace");
  const bytes = await fs.readFile(filename);
  if (bytes.length !== f.sizeBytes || hash(bytes) !== f.sha256) throw new Error("frozen input changed");
  return filename;
}
function auth(loaded: LoadedScanLock, job: DraftValidationContextV1["job"]): void {
  const scan = job.parameters.scan as Record<string, unknown>;
  if (!scan || scan.lockDigest !== loaded.digest || canonical(scan.lock) !== canonical(loaded.manifest.lock)) throw new Error("scan lock differs from authoritative lock");
}
function input(job: DraftValidationContextV1["job"], role: string, relativePath?: string): InputFileV1 {
  const matches = job.inputManifest.files.filter(f => f.role === role && (!relativePath || f.relativePath === relativePath));
  if (matches.length !== 1 || !validHash(matches[0]!.sha256)) throw new Error("missing or duplicate frozen input " + role);
  return matches[0]!;
}
function toolsFor(job: DraftValidationContextV1["job"], config: ScanLibcharConfig): [ToolConfigurationSnapshotV1, ToolConfigurationSnapshotV1] {
  const python = job.toolConfigurations.find(t => t.toolId === config.pythonToolId);
  const ng = job.toolConfigurations.find(t => t.toolId === config.ngspiceToolId);
  if (!python?.enabled || !ng?.enabled || !python.executablePath || !ng.executablePath || python.interpreterPath || ng.interpreterPath || python.entryPoint || ng.entryPoint || !path.isAbsolute(python.executablePath) || !path.isAbsolute(ng.executablePath)) throw new Error("scan native tool configuration unavailable");
  return [python, ng];
}
async function verifyStatic(config: ScanLibcharConfig, loaded: LoadedScanLock): Promise<void> {
  await verifyNgspiceStartup(loaded, config.ngspiceStartup);
  const configAsset = asset(loaded, config.configAsset, "other");
  const configBytes = await fs.readFile(configAsset.absolutePath);
  if (hash(configBytes) !== configAsset.sha256 || canonical(JSON.parse(configBytes.toString("utf8"))) !== canonical(config)) throw new Error("S3 configuration differs from locked asset");
  if (!validHash(config.scriptSha256) || hash(await fs.readFile(script)) !== config.scriptSha256 || !validHash(config.helperSha256) || hash(await fs.readFile(helper)) !== config.helperSha256 || !validHash(config.libcharxSourceDigest) || await scanLibcharSourceDigest(config.libcharxRoot) !== config.libcharxSourceDigest) throw new Error("trusted characterization code changed");
  const plateauStep = config.powerPlateauTimeStepSeconds === undefined ? config.powerTimeStepSeconds : config.powerPlateauTimeStepSeconds;
  if (!grid(config.slewSeconds) || !grid(config.loadFarads) || !positive(config.powerWindowSeconds) || !positive(config.powerTimeStepSeconds) || !positive(plateauStep) || config.powerTimeStepSeconds > config.slewSeconds[0]! / 20 || config.powerWindowSeconds <= config.slewSeconds.at(-1)! * 2 || plateauStep < config.powerTimeStepSeconds || plateauStep > config.powerWindowSeconds / 20 || config.powerWindowSeconds / plateauStep > 100000 || (plateauStep !== config.powerTimeStepSeconds && (Math.max(100 * config.slewSeconds.at(-1)!, 1e-9) >= config.powerWindowSeconds / 2 || Math.ceil(Math.max(100 * config.slewSeconds.at(-1)!, 1e-9) / config.powerTimeStepSeconds) > 100000))) throw new Error("invalid characterized measurement grid");
  if (!Array.isArray(config.modelPaths) || !config.modelPaths.length || !config.modelPaths.includes(config.modelEntryPath)) throw new Error("missing model closure");
  for (const p of config.modelPaths) { const model = asset(loaded, p, "model"); if (hash(await fs.readFile(model.absolutePath)) !== model.sha256) throw new Error("locked model changed"); }
  if (!config.pointPhysicalLayouts || !Object.keys(config.pointPhysicalLayouts).length) throw new Error("point physical layouts missing");
  for (const [key, point] of Object.entries(config.pointPhysicalLayouts)) {
    if (!/^w[1-9]\d*_l[1-9]\d*$/.test(key) || !point) throw new Error("invalid point layout");
    const evidence = asset(loaded, point.provenanceAsset, "other"), lef = asset(loaded, point.lefPath, "lef");
    const bytes = await fs.readFile(evidence.absolutePath);
    if (hash(await fs.readFile(lef.absolutePath)) !== lef.sha256) throw new Error("locked LEF changed");
    if (hash(bytes) !== evidence.sha256) throw new Error("physical provenance changed");
    const data = JSON.parse(bytes.toString());
    for (const g of loaded.assets.filter(a => a.role === "gds" && Array.isArray(data.gdsSha256) && data.gdsSha256.includes(a.sha256))) if (hash(await fs.readFile(g.absolutePath)) !== g.sha256) throw new Error("locked GDS changed");
    const fixed = data.mode === "fixed-official-layout-recharacterization";
    if (data.mode !== undefined && data.mode !== "geometry-matched" && !fixed) throw new Error("unknown physical provenance mode");
    const binding = fixed ? validHash(data.referenceNetlistSha256) && loaded.assets.some(a => a.role === "teaching-cells" && a.sha256 === data.referenceNetlistSha256) : scanPhysicalPointKey(data.widthUm, data.lengthUm, loaded.manifest.lock) === key && validHash(data.s2NetlistSha256) && typeof data.builderIdentity === "string" && !!data.builderIdentity.trim() && validHash(data.builderSha256);
    if (data.geometryLockHash !== hash(canonical(loaded.manifest.lock)) || !binding || !Array.isArray(data.lefSha256) || !data.lefSha256.includes(lef.sha256) || !Array.isArray(data.gdsSha256) || !data.gdsSha256.length || data.gdsSha256.some((h: string) => !loaded.assets.some(a => a.role === "gds" && a.sha256 === h))) throw new Error("invalid physical layout provenance");
  }
  if (!Array.isArray(config.cells) || !config.cells.length || config.cells.some(c => !ident(c.name)) || canonical(config.cells.map(c => c.name).sort()) !== canonical([...loaded.manifest.design.teachingCells].sort())) throw new Error("teaching cell mapping differs from lock");
  if (config.spiceScale !== undefined && config.spiceScale !== null && config.spiceScale !== "1u") throw new Error("unsupported SPICE scale");
  if (config.loadDefinition?.method === "FO4" && (typeof config.loadDefinition.referenceArtifactSha256 !== "string" || !loaded.assets.some(a=>a.sha256 === config.loadDefinition!.referenceArtifactSha256))) throw new Error("FO4 reference measurement is not locked");
  for (const cell of config.cells) {
    if (cell.bodyPins && (typeof cell.bodyPins !== "object" || Array.isArray(cell.bodyPins) || Object.entries(cell.bodyPins).some(([pin,rail]) => !ident(pin) || [...cell.inputs,cell.output,cell.power,cell.ground].includes(pin) || (rail !== cell.power && rail !== cell.ground) || (pin === "VPB" && rail !== cell.power) || (pin === "VNB" && rail !== cell.ground)))) throw new Error("invalid body pin mapping");
    if (!Array.isArray(cell.inputs) || cell.inputs.length < 1 || cell.inputs.length > 3 || ![...cell.inputs, cell.output, cell.power, cell.ground].every(ident) || new Set([...cell.inputs, cell.output, cell.power, cell.ground]).size !== cell.inputs.length + 3 || typeof cell.function !== "string" || !/^[A-Za-z0-9_!&|^() ]+$/.test(cell.function) || !cell.truthTable || typeof cell.truthTable !== "object" || Object.keys(cell.truthTable).length !== 2 ** cell.inputs.length || Object.entries(cell.truthTable).some(([key, value]) => !new RegExp(`^[01]{${cell.inputs.length}}$`).test(key) || (value !== 0 && value !== 1))) throw new Error("incomplete cell pin mapping or truth table");
  }
  for (const name of [config.pythonToolId, config.ngspiceToolId]) {
    const bound = loaded.tools.find(x => x.name === name);
    if (!bound || hash(await fs.readFile(bound.absolutePath)) !== bound.sha256) throw new Error("native tool differs from lock");
  }
}
export async function probeScanLibcharConfig({ loaded, config }: { loaded: LoadedScanLock; config: ScanLibcharConfig }): Promise<boolean> {
  try { await verifyStatic(config, loaded); return true; } catch { return false; }
}
async function verify(config: ScanLibcharConfig, loaded: LoadedScanLock, job: DraftValidationContextV1["job"]): Promise<void> {
  auth(loaded, job);
  await verifyStatic(config, loaded);
  for (const p of config.modelPaths) {
    const a = asset(loaded, p, "model"), f = input(job, "model", "locked/" + p);
    if (a.sha256 !== f.sha256) throw new Error("model input differs from lock");
  }
  const scan = job.parameters.scan as Record<string, number>;
  const point = config.pointPhysicalLayouts[scanPhysicalPointKey(scan.widthUm!, scan.lengthUm!, loaded.manifest.lock)];
  if (!point) throw new Error("point-specific physical layout unavailable");
  const lef = asset(loaded, point.lefPath, "lef");
  if (input(job, "lef", "locked/" + point.lefPath).sha256 !== lef.sha256) throw new Error("LEF differs from lock");
  const evidence = asset(loaded, point.provenanceAsset, "other");
  const evidenceBytes = await fs.readFile(evidence.absolutePath);
  const physical = JSON.parse(evidenceBytes.toString());
  if (hash(evidenceBytes) !== evidence.sha256 || (physical.mode !== "fixed-official-layout-recharacterization" && physical.s2NetlistSha256 !== input(job, "netlist").sha256)) throw new Error("point layout netlist provenance mismatch");
  const netlist = input(job, "netlist");
  const audit = input(job, "audit");
  const lineage = job.parameters.dtcoPipelineInputs;
  if (!Array.isArray(lineage)) throw new Error("missing netlist lineage");
  const n = lineage.find(r => r && typeof r === "object" && !Array.isArray(r) && r.sha256 === netlist.sha256);
  const a = lineage.find(r => r && typeof r === "object" && !Array.isArray(r) && r.sha256 === audit.sha256);
  if (!n || !a || Array.isArray(n) || Array.isArray(a) || typeof n !== "object" || typeof a !== "object" || !n.sourceJobId || !n.resultId || n.sourceJobId !== a.sourceJobId || n.resultId !== a.resultId) throw new Error("substitution artifacts have different lineage");
  const [python, ng] = toolsFor(job, config);
  if (config.ngspiceStartup) verifyNgspiceEnvironment([python, ng]);
  for (const t of [python, ng]) {
    const bound = loaded.tools.find(x => x.name === t.toolId);
    if (!bound || await fs.realpath(t.executablePath!) !== bound.absolutePath || hash(await fs.readFile(bound.absolutePath)) !== bound.sha256) throw new Error("native tool differs from lock");
  }
}
export function createScanLibcharRuntime({ loaded, config }: { loaded: LoadedScanLock; config: ScanLibcharConfig }): ScanNativeRuntime {
  const validate = async (context: DraftValidationContextV1) => {
    try { await verify(config, loaded, context.job); return { valid: true, errors: [], warnings: ["Liberty power is a transient estimate, not signoff."] }; }
    catch (e) { return error(e instanceof Error ? e.message : "invalid S3 configuration"); }
  };
  const buildPlan = async (ctx: DraftValidationContextV1): Promise<JobPlanV1> => {
    const v = await validate(ctx); if (!v.valid) throw new Error(v.errors[0]!.message);
    const [python, ng] = toolsFor(ctx.job, config);
    const timeout = Math.min(900, python.timeoutSeconds, ng.timeoutSeconds);
    return { schemaVersion: "eda.job-plan.v1", capabilityVersion: "dtco.libchar.v1", sweep: null, warnings: v.warnings, steps: [
      { id: "prepare", name: "Prepare locked characterization", description: "Verify frozen inputs and construct native request.", required: true, weight: 1, process: null, inputRoles: ["model", "lef", "netlist"], outputRoles: [] },
      { id: "characterize", name: "Characterize teaching cells", description: "Measure timing and supply-current power using LibCharX and ngspice.", required: true, weight: 9, inputRoles: ["model", "lef", "netlist"], outputRoles: ["liberty", "provenance"], process: {
        toolConfigurationId: python.id, executableDisplay: python.executablePath!, additionalToolConfigurationIds: [ng.id], argv: [script, "--input", "work/scan-libchar.json", "--output", "output/libchar", "--libcharx-root", config.libcharxRoot, "--ngspice", ng.executablePath!, "--timeout", String(timeout)], cwdRelative: ".", environmentNames: [], timeoutSeconds: timeout, expectedOutputs: ["output/libchar/characterized.lib", "output/libchar/manifest.json"],
      } },
    ] };
  };
  return {
    async capabilities() { return []; },
    validate, buildPlan,
    async executeStep(ctx): Promise<{ exitCode: number; outputs: JsonObject }> {
      await verify(config, loaded, ctx.job);
      for (const f of ctx.job.inputManifest.files) await fileInWorkspace(ctx, f);
      const auditPath = await fileInWorkspace(ctx, input(ctx.job, "audit"));
      const audit = JSON.parse(await fs.readFile(auditPath, "utf8"));
      const net = input(ctx.job, "netlist"), scan = ctx.job.parameters.scan as Record<string, number>;
      const sources = loaded.assets.filter(a => a.role === "teaching-cells");
      if (audit.schemaVersion !== "dtco.cell-substitution.v1" || !Array.isArray(audit.files) || audit.files.length !== 1 || audit.files[0].outputSha256 !== net.sha256 || !sources.some(a => a.sha256 === audit.files[0].sourceSha256) || !Array.isArray(audit.changes) || !audit.changes.length || audit.changes.some((c: {cell?: string; after?: {wMetres?: number; lMetres?: number}}) => !config.cells.some(x => x.name === c.cell) || !c.after || Math.abs((c.after.wMetres ?? 0) - scan.widthUm! * 1e-6) > 1e-18 || Math.abs((c.after.lMetres ?? 0) - scan.lengthUm! * 1e-6) > 1e-18) || config.cells.some(c => !audit.changes.some((x: {cell?: string}) => x.cell === c.name))) throw new Error("substitution audit does not match inputs and geometry");
      {
        const pathFor = async (role: string, p: string) => fileInWorkspace(ctx, input(ctx.job, role, "locked/" + p));
        const models = await Promise.all(config.modelPaths.map(async p => ({ path: await pathFor("model", p), sha256: asset(loaded, p, "model").sha256 })));
        const entry = models[config.modelPaths.indexOf(config.modelEntryPath)]!;
        const scan = ctx.job.parameters.scan as Record<string, number>;
        const point = config.pointPhysicalLayouts[scanPhysicalPointKey(scan.widthUm!, scan.lengthUm!, loaded.manifest.lock)]!;
        const lef = { path: await pathFor("lef", point.lefPath), sha256: asset(loaded, point.lefPath, "lef").sha256 };
        const f = input(ctx.job, "netlist");
        const netlist = { path: await fileInWorkspace(ctx, f), sha256: f.sha256 };
        const payload = { models, modelEntry: entry, modelSection: config.modelSection, lef, ...loaded.manifest.conditions,
          spiceScale: config.spiceScale ?? null, ...(config.loadDefinition ? {loadDefinition: config.loadDefinition} : {}), slewSeconds: config.slewSeconds, loadFarads: config.loadFarads, powerWindowSeconds: config.powerWindowSeconds,
          powerTimeStepSeconds: config.powerTimeStepSeconds, ...(config.powerPlateauTimeStepSeconds === undefined ? {} : {powerPlateauTimeStepSeconds: config.powerPlateauTimeStepSeconds}), cells: config.cells.map(c => ({ ...c, netlist })) };
        const requestPath = path.join(ctx.workspacePath, "work/scan-libchar.json");
        const pointForAudit = config.pointPhysicalLayouts[scanPhysicalPointKey(scan.widthUm!, scan.lengthUm!, loaded.manifest.lock)]!;
        const physicalAssetForAudit = asset(loaded, pointForAudit.provenanceAsset, "other");
        const physicalBytesForAudit = await fs.readFile(physicalAssetForAudit.absolutePath);
        if (hash(physicalBytesForAudit) !== physicalAssetForAudit.sha256) throw new Error("physical provenance changed");
        const physicalForAudit = JSON.parse(physicalBytesForAudit.toString());
        if (physicalForAudit.mode === "fixed-official-layout-recharacterization" && audit.files[0].sourceSha256 !== physicalForAudit.referenceNetlistSha256) throw new Error("official layout reference does not match substitution source");
        if (ctx.step.stepKey === "prepare") {
          await fs.mkdir(path.dirname(requestPath), { recursive: true });
          await fs.writeFile(requestPath, JSON.stringify(payload), { flag: "wx" });
          return { exitCode: 0, outputs: { prepared: true } };
        }
        if (await fs.realpath(requestPath) !== requestPath || canonical(JSON.parse(await fs.readFile(requestPath, "utf8"))) !== canonical(payload)) throw new Error("native request changed after preparation");
      }
      if (ctx.step.stepKey !== "characterize") throw new Error("unknown characterization step");
      const run = (ctx as StepExecutionContextV1 & { runPlannedProcess?: () => Promise<{ exitCode: number; timedOut?: boolean; outputLimitExceeded?: boolean }> }).runPlannedProcess;
      if (!run) throw new Error("native process runner unavailable");
      if (config.ngspiceStartup) await verifyNgspiceWorkspace(ctx.workspacePath);
      const result = await run();
      await verifyNgspiceStartup(loaded, config.ngspiceStartup);
      if (config.ngspiceStartup) await verifyNgspiceWorkspace(ctx.workspacePath);
      if (result.timedOut || result.outputLimitExceeded) throw new Error("characterization process interrupted");
      return { exitCode: result.exitCode, outputs: { characterized: result.exitCode === 0 } };
    },
    async parseResult(ctx) {
      const dir = path.join(ctx.workspacePath, "output/libchar");
      const manifest = JSON.parse(await fs.readFile(path.join(dir, "manifest.json"), "utf8"));
      const bytes = await fs.readFile(path.join(dir, "characterized.lib"));
      if (manifest.schemaVersion !== "dtco.libchar.v1" || manifest.libertySha256 !== hash(bytes) || !manifest.power || !Array.isArray(manifest.cells) || canonical(manifest.cells.map((c: { name: string }) => c.name).sort()) !== canonical(config.cells.map(c => c.name).sort()) || !/internal_power\s*\(/.test(bytes.toString()) || !/leakage_power\s*\(/.test(bytes.toString())) throw new Error("incomplete measured Liberty");
      const scan = ctx.job.parameters.scan as Record<string, number>;
      const lineage = ctx.job.parameters.dtcoPipelineInputs as {sha256:string; sourceJobId:string; resultId:string}[];
      const s2NetlistSha256 = input(ctx.job, "netlist").sha256;
      const ref = lineage.find(r => r.sha256 === s2NetlistSha256);
      if (!ref) throw new Error("missing netlist lineage");
      const point = config.pointPhysicalLayouts[scanPhysicalPointKey(scan.widthUm!, scan.lengthUm!, loaded.manifest.lock)]!;
      const physical = asset(loaded, point.provenanceAsset, "other");
      const physicalBytes = await fs.readFile(physical.absolutePath);
      if (hash(physicalBytes) !== physical.sha256) throw new Error("physical provenance changed");
      const physicalData = JSON.parse(physicalBytes.toString());
      const provenance = { physicalMode: physicalData.mode ?? "geometry-matched", referenceNetlistSha256: physicalData.mode === "fixed-official-layout-recharacterization" ? physicalData.referenceNetlistSha256 : null, physicalProvenanceSha256: physical.sha256, lefSha256: asset(loaded, point.lefPath, "lef").sha256, schemaVersion: "dtco.libchar.provenance.v1", lockDigest: loaded.digest, widthUm: scan.widthUm!, lengthUm: scan.lengthUm!, s2NetlistSha256, s2AuditSha256: input(ctx.job, "audit").sha256, sourceJobId: ref.sourceJobId, sourceResultId: ref.resultId, libertySha256: hash(bytes) };
      await fs.writeFile(path.join(dir, "provenance.json"), JSON.stringify(provenance), { flag: "wx" });
      const policy = await loadScanScorePolicy(loaded);
      let scanMetrics: JsonObject | undefined;
      if (policy?.l1Formula === "calibrated-cell-delay-wns-v1") {
        if (!positive(manifest.worstCellDelayNs) || typeof manifest.characterizationIdentityCanonicalJson !== "string" || hash(manifest.characterizationIdentityCanonicalJson) !== policy.characterizationIdentitySha256 || manifest.characterizationIdentitySha256 !== policy.characterizationIdentitySha256 || canonical(JSON.parse(manifest.characterizationIdentityCanonicalJson)) !== canonical(manifest.characterizationIdentity)) throw new Error("characterization set differs from locked reference");
        scanMetrics = { schemaVersion: "dtco.scan.metrics.v1", worstCellDelayNs: manifest.worstCellDelayNs, characterizationIdentitySha256: manifest.characterizationIdentitySha256, l1Score: calibratedWns(policy,manifest.worstCellDelayNs), scorePolicy: { ...policy } };
      }
      return { title: "Teaching-cell characterization", summary: { cells: config.cells.length, power: "measured transient estimate" }, data: { schemaVersion: "dtco.libchar.result.v1", provenance, ...(scanMetrics ? {scanMetrics} : {}) }, artifactRoles: ["liberty", "provenance", "manifest"], parserId: "dtco-libchar", parserVersion: "1.0.0" };
    },
    async publishResult() {},
    async collectArtifacts() { return [
      { role: "liberty", relativePath: "output/libchar/characterized.lib", mediaType: "text/plain", required: true, publish: true },
      { role: "manifest", relativePath: "output/libchar/manifest.json", mediaType: "application/json", required: true, publish: true },
      { role: "provenance", relativePath: "output/libchar/provenance.json", mediaType: "application/json", required: true, publish: true },
    ]; },
  };
}
