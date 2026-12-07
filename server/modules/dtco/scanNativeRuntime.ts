import { createHash } from "node:crypto";
import { readFile, realpath, lstat, readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import type { DraftValidationContextV1, JsonObject, JobPlanV1, StepExecutionContextV1 } from "../../../shared/contracts/v1.ts";
import type { CoreStepExecutionContextV1 } from "../../app/process/coreContext.ts";
import type { LoadedScanLock } from "./scanLock.ts";
import { verifyNgspiceStartup, verifyNgspiceEnvironment, verifyNgspiceWorkspace, type ScanNgspiceStartup } from "./scanNgspiceStartup.ts";
import type { ScanNativeRuntime, ScanNativeRuntimes } from "./scanAdapters.ts";
import type { ScanRuntime } from "./scanCoordinator.ts";
import { scanStageCacheKey, type DtcoScanStage } from "./scanIdentity.ts";
import { loadScanScorePolicy } from "./scanScorePolicy.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import { moduleConfigurationHash, type PreparedModuleInput } from "./preparedModuleJob.ts";

type Device = { name: string; kind: "primitive" | "subckt" };
/** All fields are administrator-owned and must identify real, pre-audited installations. */
export interface ScanEarlyConfig {
  ngspiceStartup?: ScanNgspiceStartup;
  iv: { pythonToolId: string; ngspiceToolId: string; scriptPath: string; scriptSha256: string; modelSection: string | null; modelKind: "primitive" | "subckt"; modelEntry?: string; dimensionUnit?: "metres" | "micrometres"; frequencyHz: number };
  substitute: { pythonToolId: string; scriptPath: string; scriptSha256: string; astRoot: string; astFiles: Record<string,string>; cells: { INV: string; NAND2: string; XOR3: string }; nmos: Device[]; pmos: Device[]; dimensionUnit?: "metres" | "micrometres" };
}
const hash = (bytes: Uint8Array | string) => createHash("sha256").update(bytes).digest("hex");
const digest = /^[a-f0-9]{64}$/;
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") { const obj=value as Record<string,unknown>; return `{${Object.keys(obj).sort().map(k=>JSON.stringify(k)+":"+canonical(obj[k])).join(",")}}`; }
  return JSON.stringify(value);
}
const ident = /^[A-Za-z_][A-Za-z0-9_.$-]*$/;
const fail = (message: string) => ({valid:false, errors:[{type:"configuration" as const, code:"SCAN_NATIVE_UNAVAILABLE", message, stepId:null, retryable:false, details:null}], warnings:[]});
async function checkedFile(filename: string, expected: string): Promise<Buffer> {
  if (!path.isAbsolute(filename) || !digest.test(expected)) throw new Error("untrusted file binding");
  const actual = await realpath(filename);
  if (!(await lstat(actual)).isFile()) throw new Error("native file is not regular");
  const bytes = await readFile(actual);
  if (hash(bytes) !== expected) throw new Error("native file checksum changed");
  return bytes;
}
async function walkPython(root: string, dir = root): Promise<string[]> {
  const result: string[] = [];
  for (const ent of await readdir(dir, {withFileTypes:true})) {
    if (ent.isSymbolicLink()) throw new Error("AST installation contains a symlink");
    const full = path.join(dir, ent.name);
    if (ent.isDirectory() && ent.name !== "__pycache__" && !ent.name.startsWith(".")) result.push(...await walkPython(root, full));
    else if (ent.isFile() && (ent.name.endsWith(".py") || path.relative(root,full) === "pyproject.toml")) result.push(path.relative(root,full));
  }
  return result;
}
async function verifyAst(config: ScanEarlyConfig["substitute"]) {
  if (!path.isAbsolute(config.astRoot)) throw new Error("AST root must be absolute");
  const root = await realpath(config.astRoot);
  const names = (await walkPython(root)).sort();
  if (!names.includes("pyproject.toml") || !names.includes("src/spice_ast/lossless.py") || JSON.stringify(names) !== JSON.stringify(Object.keys(config.astFiles).sort())) throw new Error("AST source closure is incomplete");
  for (const name of names) await checkedFile(path.join(root,name), config.astFiles[name]);
}
const asset = (loaded: LoadedScanLock, role: string) => {
  const items = loaded.assets.filter(a => a.role === role);
  if (items.length !== 1) throw new Error("Exactly one " + role + " asset is required");
  return items[0];
};
const inputName = (role: string, filename: string) => "locked/" + role + "/" + path.basename(filename);
function inputsFor(loaded: LoadedScanLock, kind: "S1" | "S2"): PreparedModuleInput[] {
  if (kind === "S1") return loaded.assets.filter(a => a.role === "model").map(a => ({relativePath:"locked/"+a.path,role:a.role,sourcePath:a.absolutePath,sha256:a.sha256}));
  const a = asset(loaded, "teaching-cells");
  return [{relativePath:inputName(a.role,a.path),role:a.role,sourcePath:a.absolutePath,sha256:a.sha256}];
}
async function verifyModelClosure(loaded: LoadedScanLock, entry: string) {
  const models = new Map(loaded.assets.filter(a => a.role === "model").map(a => [a.path, a]));
  const visited = new Set<string>();
  async function visit(name: string): Promise<void> {
    if (visited.has(name)) return;
    const item = models.get(name);
    if (!item) throw new Error("model include absent from lock: " + name);
    visited.add(name);
    const source = (await checkedFile(item.absolutePath, item.sha256)).toString("utf8");
    for (const line of source.split(/\r?\n/)) {
      const include = /^\s*\.(?:include|inc)\s+(?:"([^"]+)"|'([^']+)'|(\S+))\s*(?:\$.*)?$/i.exec(line);
      const lib = /^\s*\.lib\s+(?:"([^"]+)"|'([^']+)'|(\S+))\s+\S+\s*$/i.exec(line);
      const match = include ?? lib;
      if (!match) {
        if (/^\s*\.(?:include|inc)\b/i.test(line) || /^\s*\.lib\s+\S+\s+\S+/i.test(line)) throw new Error("unsupported model include syntax");
        continue;
      }
      const relative = match[1] ?? match[2] ?? match[3];
      if (path.posix.isAbsolute(relative) || relative.includes("\\") || relative.includes("\0")) throw new Error("unsafe model include path");
      const child = path.posix.normalize(path.posix.join(path.posix.dirname(name), relative));
      if (child === ".." || child.startsWith("../")) throw new Error("model include escapes lock");
      await visit(child);
    }
  }
  await visit(entry);
}
async function verifyBindings(loaded: LoadedScanLock, config: ScanEarlyConfig) {
  await verifyNgspiceStartup(loaded, config.ngspiceStartup);
  let configBound = false;
  for (const candidate of loaded.assets.filter(a => a.role === "other")) {
    const bytes = await checkedFile(candidate.absolutePath,candidate.sha256);
    try { if (canonical(JSON.parse(bytes.toString("utf8"))) === canonical(config)) configBound = true; } catch { /* other assets need not be JSON */ }
  }
  if (!configBound) throw new Error("early-stage configuration is not bound to the locked manifest");
  const models = loaded.assets.filter(a => a.role === "model");
  if (!models.length || (models.length > 1 && !config.iv?.modelEntry) || (config.iv?.modelEntry && !models.some(a => a.path === config.iv.modelEntry))) throw new Error("locked model entry missing");
  for (const model of models) await checkedFile(model.absolutePath, model.sha256);
  await verifyModelClosure(loaded, config.iv.modelEntry ?? models[0].path);
  const cell = asset(loaded,"teaching-cells"); await checkedFile(cell.absolutePath,cell.sha256);
  const iv = config.iv, sub = config.substitute;
  if (!iv || !sub || !ident.test(loaded.manifest.design.nmosModel) || !["primitive","subckt"].includes(iv.modelKind) || iv.modelSection !== null && !ident.test(iv.modelSection) || !Number.isFinite(iv.frequencyHz) || iv.frequencyHz <= 0) throw new Error("IV configuration incomplete");
  if ((iv.dimensionUnit && !["metres","micrometres"].includes(iv.dimensionUnit)) || (sub.dimensionUnit && !["metres","micrometres"].includes(sub.dimensionUnit)) || (iv.modelKind === "subckt" && !iv.dimensionUnit) || (iv.modelKind === "primitive" && iv.dimensionUnit === "micrometres") || (sub.dimensionUnit === "micrometres" && sub.nmos.some(d => d.kind === "primitive")) || (sub.nmos.some(d => d.kind === "subckt") && !sub.dimensionUnit)) throw new Error("explicit subcircuit dimension unit required");
  if (!iv.pythonToolId || !iv.ngspiceToolId || !sub.pythonToolId || !sub.cells || Object.keys(sub.cells).sort().join(",") !== "INV,NAND2,XOR3" || Object.values(sub.cells).some(v => !ident.test(v)) || new Set(Object.values(sub.cells)).size !== 3 || ![sub.nmos,sub.pmos].every(v => Array.isArray(v) && v.length && v.every(d => ident.test(d.name) && ["primitive","subckt"].includes(d.kind)))) throw new Error("cell configuration incomplete");
  if (JSON.stringify([...Object.values(sub.cells)].sort()) !== JSON.stringify([...loaded.manifest.design.teachingCells].sort())) throw new Error("target cells differ from lock");
  await checkedFile(iv.scriptPath,iv.scriptSha256); await checkedFile(sub.scriptPath,sub.scriptSha256); await verifyAst(sub);
  if (!loaded.tools.some(t => t.name === iv.ngspiceToolId)) throw new Error("ngspice is not locked");
  for (const tool of loaded.tools) await checkedFile(tool.absolutePath,tool.sha256);
}
function authenticate(context: DraftValidationContextV1, loaded: LoadedScanLock) {
  const scan = context.job.parameters.scan as unknown as Record<string,unknown>;
  if (!scan || scan.lockDigest !== loaded.digest || JSON.stringify(scan.lock) !== JSON.stringify(loaded.manifest.lock)) throw new Error("scan lock identity does not match trusted manifest");
}
async function verifyInputs(context: StepExecutionContextV1) {
  for (const item of context.job.inputManifest.files) {
    const full = path.resolve(context.workspacePath,"input",item.relativePath);
    if (!full.startsWith(path.resolve(context.workspacePath,"input") + path.sep) || (await realpath(full)) !== full) throw new Error("input path changed");
    await checkedFile(full,item.sha256);
  }
}
function configured(context: DraftValidationContextV1, id: string, script: string, loaded: LoadedScanLock) {
  const tool = context.job.toolConfigurations.find(t => t.toolId === id && t.enabled);
  if (!tool || !tool.executablePath || !tool.interpreterPath || tool.entryPoint !== script || !loaded.tools.some(t => t.name === id && (t.path === tool.interpreterPath || t.absolutePath === tool.interpreterPath))) throw new Error("trusted Python tool configuration unavailable");
  return tool;
}
function makeEarly(loaded: LoadedScanLock, config: ScanEarlyConfig, kind: "S1" | "S2"): ScanNativeRuntime {
  const isIv = kind === "S1", stage = isIv ? config.iv : config.substitute;
  return {
    async capabilities() { return []; },
    async validate(context) {
      try {
        authenticate(context,loaded); await verifyBindings(loaded,config);
        configured(context,stage.pythonToolId,stage.scriptPath,loaded);
        for (const wanted of inputsFor(loaded,kind)) if (!context.job.inputManifest.files.some(f => f.relativePath === wanted.relativePath && f.sha256 === wanted.sha256)) throw new Error("locked stage input missing");
        if (isIv) {
          if (config.ngspiceStartup) verifyNgspiceEnvironment(context.job.toolConfigurations.filter(t => [config.iv.pythonToolId, config.iv.ngspiceToolId].includes(t.toolId)));
          const binding = loaded.tools.find(t => t.name === config.iv.ngspiceToolId)!;
          if (!context.job.toolConfigurations.some(t => t.toolId === binding.name && t.enabled && t.executablePath === binding.path)) throw new Error("locked ngspice configuration unavailable");
        }
        return {valid:true,errors:[],warnings:[]};
      } catch (error) { return fail(error instanceof Error ? error.message : String(error)); }
    },
    async buildPlan(context) {
      const tool = configured(context,stage.pythonToolId,stage.scriptPath,loaded);
      const ng = isIv ? context.job.toolConfigurations.find(t => t.toolId === config.iv.ngspiceToolId)! : null;
      const argv = ["--input","work/scan-config.json","--output",isIv ? "output/iv" : "output/substitute", ...(isIv ? ["--ngspice",ng!.executablePath!,"--timeout","120"] : ["--ast-root",config.substitute.astRoot])];
      return {schemaVersion:"eda.job-plan.v1", capabilityVersion:"dtco.scan.native.v1", sweep:null,warnings:[],steps:[{id:"native",name:"Native scan",description:"Trusted configured native stage",required:true,weight:1,inputRoles:[isIv?"model":"teaching-cells"],outputRoles:[isIv?"metrics":"netlist"],process:{toolConfigurationId:tool.id,executableDisplay:tool.executablePath!,argv,cwdRelative:".",environmentNames:[],timeoutSeconds:Math.min(900,tool.timeoutSeconds),expectedOutputs:[isIv?"output/iv/metrics.json":"output/substitute/audit.json"],...(ng ? {additionalToolConfigurationIds:[ng.id]} : {})}}]} as JobPlanV1;
    },
    async executeStep(context) {
      await verifyBindings(loaded,config); await verifyInputs(context);
      if (isIv && config.ngspiceStartup) { verifyNgspiceEnvironment(context.job.toolConfigurations.filter(t => [config.iv.pythonToolId, config.iv.ngspiceToolId].includes(t.toolId))); await verifyNgspiceWorkspace(context.workspacePath); }
      authenticate(context as unknown as DraftValidationContextV1,loaded);
      const scan = context.job.parameters.scan as unknown as {widthUm:number;lengthUm:number};
      const files = inputsFor(loaded,kind);
      const file = isIv && config.iv.modelEntry ? files.find(f => f.relativePath === "locked/"+config.iv.modelEntry)! : files[0];
      const source = path.join(context.workspacePath,"input",file.relativePath);
      const request = isIv ? {modelFiles:files.map(f => path.join(context.workspacePath,"input",f.relativePath)),entry:source,dimensionUnit:config.iv.dimensionUnit ?? "metres",section:config.iv.modelSection,modelName:loaded.manifest.design.nmosModel,modelKind:config.iv.modelKind,polarity:"n",wUm:scan.widthUm,lUm:scan.lengthUm,vddV:loaded.manifest.conditions.supplyVolts,vssV:0,temperatureC:loaded.manifest.conditions.temperatureC,frequencyHz:config.iv.frequencyHz} : {sourceNetlists:[source],entry:source,cells:config.substitute.cells,nmos:config.substitute.nmos,pmos:config.substitute.pmos,dimensionUnit:config.substitute.dimensionUnit ?? "metres",wUm:scan.widthUm,lUm:scan.lengthUm};
      await writeFile(path.join(context.workspacePath,"work/scan-config.json"),JSON.stringify(request),{flag:"wx",mode:0o600});
      const result = await (context as CoreStepExecutionContextV1).runPlannedProcess();
      await verifyBindings(loaded,config); await verifyInputs(context);
      if (isIv && config.ngspiceStartup) await verifyNgspiceWorkspace(context.workspacePath);
      if (result.timedOut || result.outputLimitExceeded || result.signal) throw new Error("native scan execution did not complete normally");
      return {exitCode:result.exitCode,outputs:{timedOut:result.timedOut,outputLimitExceeded:result.outputLimitExceeded}};
    },
    async parseResult(context): ReturnType<ScanNativeRuntime["parseResult"]> {
      if (isIv) {
        const native = JSON.parse(await readFile(path.join(context.workspacePath,"output/iv/metrics.json"),"utf8"));
        if (native.schemaVersion !== "dtco.native-iv.v1" || !native.metrics || !["IdriveA","IoffA","CggF"].every(k => typeof native.metrics[k] === "number" && Number.isFinite(native.metrics[k]))) throw new Error("Invalid native IV result");
        const { IdriveA, IoffA, CggF } = native.metrics as {IdriveA:number;IoffA:number;CggF:number};
        const policy = await loadScanScorePolicy(loaded);
        let score: JsonObject = {};
        if (policy?.l1Formula === "idrive-a-per-cgg-f-v1") {
          if (IdriveA <= 0 || CggF <= 0 || !Number.isFinite(IdriveA / CggF)) throw new Error("Cannot compute the locked L1 policy from native IV measurements");
          score = {l1Score:IdriveA / CggF,scorePolicy:policy as unknown as JsonObject};
        }
        return {title:"Native IV scan",summary:{},data:{scanMetrics:{schemaVersion:"dtco.scan.metrics.v1",IdriveA,IoffA,CggF,...score}},artifactRoles:["metrics","iv-plot"],parserId:"dtco-native-iv",parserVersion:"1"};
      }
      const audit = JSON.parse(await readFile(path.join(context.workspacePath,"output/substitute/audit.json"),"utf8"));
      if (audit.schemaVersion !== "dtco.cell-substitution.v1" || !Array.isArray(audit.changes) || !audit.changes.length || !Array.isArray(audit.files) || audit.files.length !== 1) throw new Error("Invalid native substitution audit");
      const lockedInput = inputsFor(loaded,"S2")[0];
      const emitted = path.join(context.workspacePath,"output/substitute",path.basename(lockedInput.relativePath));
      const record = audit.files[0];
      if (record.sourceSha256 !== lockedInput.sha256 || record.outputSha256 !== hash(await readFile(emitted))) throw new Error("Substitution audit checksum mismatch");
      return {title:"Native cell substitution",summary:{},data:{schemaVersion:"dtco.substitution.result.v1",changes:audit.changes.length},artifactRoles:["netlist","audit"],parserId:"dtco-native-substitution",parserVersion:"1"};
    },
    async publishResult() {},
    async collectArtifacts() {
      if (isIv) return [
        {role:"metrics",relativePath:"output/iv/metrics.json",mediaType:"application/json",required:true,publish:true},
        {role:"iv-plot",relativePath:"output/iv/iv.png",mediaType:"image/png",required:true,publish:true},
        ...["scan.cir","ngspice.log","ac.dat","iv_0.dat","iv_1.dat","iv_2.dat","iv_3.dat","iv_4.dat"].map(name=>({role:"iv-evidence",relativePath:"output/iv/"+name,mediaType:"text/plain",required:true,publish:true})),
      ];
      return [{role:"netlist",relativePath:"output/substitute/"+path.basename(asset(loaded,"teaching-cells").path),mediaType:"text/plain",required:true,publish:true},{role:"audit",relativePath:"output/substitute/audit.json",mediaType:"application/json",required:true,publish:true}];
    },
  };
}
/** Refuses configuration unless every asset, script, and installed tool is verifiable. */
export async function createScanEarlyRuntimes(loaded: LoadedScanLock, config: ScanEarlyConfig): Promise<ScanNativeRuntimes | null> {
  try { await verifyBindings(loaded,config); return {"spice-iv-scan":makeEarly(loaded,config,"S1"),"cell-substitute":makeEarly(loaded,config,"S2")}; } catch { return null; }
}


/** Bind every child to the submitted lock snapshot and copy only verified upstream artifacts. */
export function createScanPreparationRuntime(loaded: LoadedScanLock, repositories: Repositories): ScanRuntime {
  return { async prepare({batch,stage,run,upstream}) {
    const snapshot = JSON.parse(String(batch.snapshot_json)) as {lock:unknown;widthsUm:number[];lengthsUm:number[];seeds:number[];inputHashes:Record<string,string>};
    if (snapshot.inputHashes?.executionManifest !== loaded.digest || JSON.stringify(snapshot.lock) !== JSON.stringify(loaded.manifest.lock)) throw new Error("scan manifest changed after submission");
    const widthIndex = Math.floor(stage.pointIndex / snapshot.lengthsUm.length), lengthIndex = stage.pointIndex % snapshot.lengthsUm.length;
    const widthUm = snapshot.widthsUm[widthIndex], lengthUm = snapshot.lengthsUm[lengthIndex];
    if (!Number.isFinite(widthUm) || !Number.isFinite(lengthUm)) throw new Error("invalid scan point");
    if (stage.kind === "S4" && (!run || Number(run.width_um) !== widthUm || Number(run.length_um) !== lengthUm || !snapshot.seeds.includes(Number(run.seed)))) throw new Error("scan run identity mismatch");
    if (stage.kind === "benchmark-gate") throw new Error("gate does not prepare a native job");
    const inputs: PreparedModuleInput[] = [];
    if (stage.kind === "S1" || stage.kind === "S2") inputs.push(...inputsFor(loaded,stage.kind));
    if (stage.kind === "S3") {
      for (const a of loaded.assets.filter(a => ["model","lef","other"].includes(a.role))) inputs.push({relativePath:"locked/"+a.path,role:a.role,sourcePath:a.absolutePath,sha256:a.sha256});
    }
    if (stage.kind === "S4") {
      for (const a of loaded.assets.filter(a => ["ibex-rtl","sdc-template","tech","lef","gds","rcx","other"].includes(a.role))) inputs.push({relativePath:"locked/"+a.path,role:a.role,sourcePath:a.absolutePath,sha256:a.sha256});
    }
    const wanted = stage.kind === "S2" ? ["metrics"] : stage.kind === "S3" ? ["netlist", "audit"] : stage.kind === "S4" ? ["liberty", "provenance"] : [];
    for (const role of wanted) {
      const matches = upstream.filter(ref => repositories.artifacts.get(ref.artifactId)?.role === role);
      if (matches.length !== 1) throw new Error("missing or ambiguous upstream " + role);
      const ref = matches[0];
      inputs.push({relativePath:"upstream/"+path.basename(ref.relativePath),role,artifact:ref});
    }
    const module = stage.kind === "S1" ? "spice-iv-scan" : stage.kind === "S2" ? "cell-substitute" : stage.kind === "S3" ? "libcharx-lite" : "ibex-flow";
    const scan = {lock:loaded.manifest.lock,lockDigest:loaded.digest,widthUm,lengthUm,...(stage.kind === "S4" ? {seed:Number(run!.seed)} : {})};
    const configurationHash = moduleConfigurationHash(repositories,module);
    const modelHash = hash(canonical(loaded.assets.filter(a=>a.role === "model").map(a=>({path:a.path,sha256:a.sha256})).sort((a,b)=>a.path.localeCompare(b.path))));
    const toolHash = hash(canonical({configurationHash,tools:loaded.tools.map(t=>({name:t.name,sha256:t.sha256,version:t.version})).sort((a,b)=>a.name.localeCompare(b.name))}));
    const identityStage: DtcoScanStage = stage.kind === "S1" ? "S1-iv" : stage.kind === "S2" ? "S2-substitute" : stage.kind === "S3" ? "S3-libchar" : "S4-ibex";
    const cacheKey = scanStageCacheKey({lock:loaded.manifest.lock,ownerId:String(batch.owner_id ?? ""),stage:identityStage,geometry:{widthUm,lengthUm},sourceHash:loaded.digest,modelHash,toolHash,parentHashes:inputs.flatMap(input=>input.artifact?[input.artifact.sha256]:[]).sort(),...(stage.kind === "S4" ? {seed:Number(run!.seed)} : {})});
    return {inputs,parameters:{scan:scan as unknown as JsonObject,scanIdentity:{cacheKey}},expectedConfigurationHash:configurationHash};
  }};
}

