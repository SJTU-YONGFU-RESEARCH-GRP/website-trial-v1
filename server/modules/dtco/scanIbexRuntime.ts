import fs from "node:fs/promises";
import path from "node:path";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import type { DraftValidationContextV1, JobPlanV1, JsonObject, StepExecutionContextV1 } from "../../../shared/contracts/v1.ts";
import type { LoadedScanLock } from "./scanLock.ts";
import { renderScanSdc } from "./scanLock.ts";
import { loadScanScorePolicy } from "./scanScorePolicy.ts";
import { scanPhysicalPointKey } from "./scanLibcharRuntime.ts";
import type { ScanNativeRuntime } from "./scanAdapters.ts";

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
/** Administrator-frozen, point-specific ORFS request. This is not native-run certification. */
export interface ScanIbexConfig {
  configAsset: string;
  pythonToolId: string;
  nativeToolIds: string[];
  scriptSha256: string;
  auditScriptSha256: string;
  scorePolicy: { metric: "wnsNs"; direction: "higher-is-better" } | null;
  /** Canonical grid-index key, for example w1_l2. */
  pointPhysicalLayouts: Record<string, { provenanceAsset: string; driverTemplate: Record<string, Json> }>;
}
const root = fileURLToPath(new URL("../../../scripts/dtco/", import.meta.url));
const script = path.join(root,"scan_ibex.py");
const auditScript = path.join(root,"scan_ibex_inputs.py");
const sha = (value: string | Uint8Array) => createHash("sha256").update(value).digest("hex");
const isHash = (value: unknown): value is string => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const canonical = (v: unknown): string => Array.isArray(v) ? "[" + v.map(canonical).join(",") + "]" :
  v && typeof v === "object" ? "{" + Object.keys(v).sort().map(k => JSON.stringify(k) + ":" + canonical((v as Record<string, unknown>)[k])).join(",") + "}" : JSON.stringify(v);
const error = (message: string) => ({ valid: false, errors: [{ type: "configuration" as const, code: "SCAN_IBEX_UNAVAILABLE", message, stepId: null, retryable: false, details: null }], warnings: [] });
function asset(loaded: LoadedScanLock, name: string, role?: string) {
  const list = loaded.assets.filter(a => a.path === name && (!role || a.role === role));
  if (list.length !== 1) throw new Error("missing locked asset: " + name);
  return list[0]!;
}
async function verified(filename: string, hash: string) {
  if (!isHash(hash) || await fs.realpath(filename) !== filename || !(await fs.lstat(filename)).isFile()) throw new Error("invalid frozen file: " + filename);
  const bytes = await fs.readFile(filename);
  if (sha(bytes) !== hash) throw new Error("frozen file hash mismatch: " + filename);
  return bytes;
}
async function verifyStatic(loaded: LoadedScanLock, config: ScanIbexConfig) {
  if (!config || !config.configAsset || !config.pythonToolId || !Array.isArray(config.nativeToolIds) || config.nativeToolIds.length < 4 || new Set(config.nativeToolIds).size !== config.nativeToolIds.length) throw new Error("native executable bindings are incomplete");
  const policy = await loadScanScorePolicy(loaded);
  if (config.scorePolicy === null ? !!policy : canonical(config.scorePolicy) !== canonical({metric:"wnsNs",direction:"higher-is-better"}) || !policy) throw new Error("score policy differs from locked policy");
  const cfg = asset(loaded, config.configAsset, "other");
  if (canonical(JSON.parse((await verified(cfg.absolutePath,cfg.sha256)).toString())) !== canonical(config)) throw new Error("Ibex config differs from frozen asset");
  await verified(script,config.scriptSha256); await verified(auditScript,config.auditScriptSha256);
  if (!config.pointPhysicalLayouts || !Object.keys(config.pointPhysicalLayouts).length) throw new Error("point physical layouts missing");
  for (const [key, point] of Object.entries(config.pointPhysicalLayouts)) {
    if (!/^w[1-9]\d*_l[1-9]\d*$/.test(key) || !point || !point.driverTemplate || !point.provenanceAsset) throw new Error("invalid physical point entry");
    for (const field of ["flowSource","flowInventory","makeExecutable","closureAudit","makeVariables","frozenInputs","activity","platform","designNickname"]) if (!point.driverTemplate[field]) throw new Error("incomplete Ibex driver template: " + field);
    await verified(asset(loaded,point.provenanceAsset,"other").absolutePath,asset(loaded,point.provenanceAsset,"other").sha256);
  }
  for (const a of loaded.assets) await verified(a.absolutePath,a.sha256);
  for (const id of [config.pythonToolId,...config.nativeToolIds]) {
    const tool = loaded.tools.find(t => t.name === id);
    if (!tool) throw new Error("native tool absent from lock: " + id);
    await verified(tool.absolutePath,tool.sha256);
  }
}
/** This only probes static bindings; it does not prove the native flow works. */
export async function probeScanIbexConfig({loaded,config}:{loaded:LoadedScanLock;config:ScanIbexConfig}): Promise<boolean> {
  try { await verifyStatic(loaded,config); return true; } catch { return false; }
}
function authenticate(loaded: LoadedScanLock, job: DraftValidationContextV1["job"]) {
  const scan = job.parameters.scan as unknown as Record<string,unknown>;
  if (!scan || scan.lockDigest !== loaded.digest || canonical(scan.lock) !== canonical(loaded.manifest.lock)) throw new Error("scan differs from authoritative lock");
  if (typeof scan.widthUm !== "number" || typeof scan.lengthUm !== "number" || !Number.isSafeInteger(scan.seed)) throw new Error("invalid point or seed");
  return scan as unknown as {widthUm:number;lengthUm:number;seed:number};
}
function input(job: DraftValidationContextV1["job"], role: string, relativePath?: string) {
  const matches = job.inputManifest.files.filter(f => f.role === role && (!relativePath || f.relativePath === relativePath));
  if (matches.length !== 1 || !isHash(matches[0]!.sha256)) throw new Error("missing or ambiguous input: " + role);
  return matches[0]!;
}
async function workspaceFile(ctx: StepExecutionContextV1, item: ReturnType<typeof input>) {
  const base = path.resolve(ctx.workspacePath,"input"), full = path.resolve(base,item.relativePath);
  if (!full.startsWith(base + path.sep)) throw new Error("input path escapes workspace");
  await verified(full,item.sha256);
  return full;
}
function tools(job: DraftValidationContextV1["job"], loaded: LoadedScanLock, config: ScanIbexConfig) {
  return [config.pythonToolId,...config.nativeToolIds].map(id => {
    const t = job.toolConfigurations.find(x => x.toolId === id && x.enabled);
    const binding = loaded.tools.find(x => x.name === id);
    if (!t?.executablePath || t.interpreterPath || t.entryPoint || !binding || t.executablePath !== binding.path && t.executablePath !== binding.absolutePath) throw new Error("locked tool unavailable: " + id);
    return t;
  });
}
function checkJob(loaded: LoadedScanLock, config: ScanIbexConfig, job: DraftValidationContextV1["job"]) {
  const scan = authenticate(loaded,job), point = config.pointPhysicalLayouts[scanPhysicalPointKey(scan.widthUm,scan.lengthUm,loaded.manifest.lock)];
  if (!point) throw new Error("no frozen physical layout for point");
  for (const a of loaded.assets.filter(x => ["ibex-rtl","sdc-template","tech","lef","gds","rcx","other"].includes(x.role))) {
    if (input(job,a.role,"locked/"+a.path).sha256 !== a.sha256) throw new Error("staged input differs from lock");
  }
  const lib = input(job,"liberty"), provenance = input(job,"provenance");
  const refs = job.parameters.dtcoPipelineInputs;
  if (!Array.isArray(refs)) throw new Error("S3 lineage missing");
  const l = refs.find(x => x && typeof x === "object" && !Array.isArray(x) && x.sha256 === lib.sha256);
  const p = refs.find(x => x && typeof x === "object" && !Array.isArray(x) && x.sha256 === provenance.sha256);
  if (!l || !p || Array.isArray(l) || Array.isArray(p) || typeof l !== "object" || typeof p !== "object" || !l.sourceJobId || !l.resultId || l.sourceJobId !== p.sourceJobId || l.resultId !== p.resultId) throw new Error("S3 artifact lineage differs");
  return {scan, point, lib, provenance, sourceJobId:String(l.sourceJobId), sourceResultId:String(l.resultId)};
}


function expand(value: Json, inputRoot: string, sdc: string, liberty: string, libertyHash: string, loaded: LoadedScanLock): Json {
  if (Array.isArray(value)) return value.map(v => expand(v,inputRoot,sdc,liberty,libertyHash,loaded));
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k,v])=>[k,expand(v,inputRoot,sdc,liberty,libertyHash,loaded)]));
  if (typeof value !== "string") return value;
  return value.replace(/@(?:LIBERTY_SHA256|SDC|LIBERTY|INPUT\/[^\s]+|TOOL\/[^\s]+)/g, token => {
    if (token === "@LIBERTY_SHA256") return libertyHash;
    if (token === "@SDC") return sdc;
    if (token === "@LIBERTY") return liberty;
    if (token.startsWith("@INPUT/")) {
      const full = path.resolve(inputRoot,token.slice(7));
      if (!full.startsWith(inputRoot+path.sep)) throw new Error("template input path escapes workspace");
      return full;
    }
    const tool = loaded.tools.find(t => t.name === token.slice(6));
    if (!tool) throw new Error("unknown frozen template tool");
    return tool.absolutePath;
  });
}
/** The trusted driver reserves exit 42 solely for a verified nonzero router marker count. */
export function classifyIbexExit(exitCode:number, stepId:string) {
  return exitCode===42 ? {type:"tool_exit" as const,code:"DRC_LVS_FAIL",message:"OpenROAD detailed routing reported residual DRC violations",stepId,retryable:false,details:{scope:"router DRC; no independent foundry DRC or LVS"}} : null;
}
export function createScanIbexRuntime({loaded,config}:{loaded:LoadedScanLock;config:ScanIbexConfig}): ScanNativeRuntime {
  const validate = async (ctx: DraftValidationContextV1) => {
    try { await verifyStatic(loaded,config); checkJob(loaded,config,ctx.job); tools(ctx.job,loaded,config); return {valid:true,errors:[],warnings:["Ibex native flow must be validated with the frozen assets before production admission."]}; }
    catch (e) { return error(e instanceof Error ? e.message : "invalid Ibex configuration"); }
  };
  return {
    async capabilities() { return []; },
    validate,
    async buildPlan(ctx) {
      const v = await validate(ctx); if (!v.valid) throw new Error(v.errors[0]!.message);
      const [python,...native] = tools(ctx.job,loaded,config);
      const timeout = Math.min(900,python!.timeoutSeconds,...native.map(t=>t.timeoutSeconds));
      return {schemaVersion:"eda.job-plan.v1",capabilityVersion:"dtco.ibex.v1",sweep:null,warnings:v.warnings,steps:[
        {id:"prepare",name:"Prepare locked Ibex inputs",description:"Verify point provenance and render locked constraints.",required:true,weight:1,process:null,inputRoles:["liberty","provenance"],outputRoles:[]},
        {id:"native",name:"Run locked Ibex physical flow",description:"Synthesize, route, extract and analyze Ibex.",required:true,weight:9,inputRoles:["liberty","provenance"],outputRoles:["gds","def","spef","sta","ir","provenance"],process:{
          toolConfigurationId:python!.id,executableDisplay:python!.executablePath!,additionalToolConfigurationIds:native.map(t=>t.id),
          argv:[script,"--input","work/scan-ibex.json","--output","output/ibex"],cwdRelative:".",environmentNames:[],timeoutSeconds:timeout,expectedOutputs:["output/ibex/result.json"]
        }}
      ]} as JobPlanV1;
    },
    async executeStep(ctx): Promise<{exitCode:number;outputs:JsonObject}> {
      await verifyStatic(loaded,config);
      const info = checkJob(loaded,config,ctx.job);
      for (const f of ctx.job.inputManifest.files) await workspaceFile(ctx,f);
      if (ctx.step.stepKey === "prepare") {
        const lib = await workspaceFile(ctx,info.lib), s3path = await workspaceFile(ctx,info.provenance);
        const s3 = JSON.parse(await fs.readFile(s3path,"utf8"));
        if (s3.schemaVersion !== "dtco.libchar.provenance.v1" || s3.lockDigest !== loaded.digest || s3.widthUm !== info.scan.widthUm || s3.lengthUm !== info.scan.lengthUm || s3.libertySha256 !== info.lib.sha256 || typeof s3.sourceJobId !== "string" || !s3.sourceJobId || typeof s3.sourceResultId !== "string" || !s3.sourceResultId || !isHash(s3.s2NetlistSha256) || !isHash(s3.s2AuditSha256)) throw new Error("S3 provenance differs from point or upstream lineage");
        const physicalAsset = asset(loaded,info.point.provenanceAsset,"other");
        const physicalPath = await workspaceFile(ctx,input(ctx.job,"other","locked/"+physicalAsset.path));
        const physical = JSON.parse(await fs.readFile(physicalPath,"utf8"));
        if (s3.physicalProvenanceSha256 !== physicalAsset.sha256 || !isHash(s3.lefSha256) || !Array.isArray(physical.lefSha256) || !physical.lefSha256.includes(s3.lefSha256)) throw new Error("S3 physical asset differs from Ibex point");
        const fixed = physical.mode === "fixed-official-layout-recharacterization";
        if (physical.mode !== undefined && physical.mode !== "geometry-matched" && !fixed) throw new Error("unknown physical provenance mode");
        if (physical.geometryLockHash !== sha(canonical(loaded.manifest.lock)) || s3.physicalMode !== (physical.mode ?? "geometry-matched") || (fixed ? !isHash(physical.referenceNetlistSha256) || s3.referenceNetlistSha256 !== physical.referenceNetlistSha256 || !loaded.assets.some(a=>a.role === "teaching-cells" && a.sha256 === physical.referenceNetlistSha256) : scanPhysicalPointKey(physical.widthUm,physical.lengthUm,loaded.manifest.lock) !== scanPhysicalPointKey(info.scan.widthUm,info.scan.lengthUm,loaded.manifest.lock) || physical.s2NetlistSha256 !== s3.s2NetlistSha256)) throw new Error("point physical provenance mismatch");
        const work = path.join(ctx.workspacePath,"work"); await fs.mkdir(work,{recursive:true});
        const sdc = path.join(work,"scan-rendered.sdc"), rendered = renderScanSdc(loaded.manifest.lock,loaded.sdcTemplate);
        await fs.writeFile(sdc,rendered,{flag:"wx"});
        const request = expand(info.point.driverTemplate,path.resolve(ctx.workspacePath,"input"),sdc,lib,info.lib.sha256,loaded) as Record<string,Json>;
        const pythonBinding = loaded.tools.find(t => t.name === config.pythonToolId);
        if (!pythonBinding) throw new Error("locked Python interpreter unavailable");
        request.pythonExecutable = {path:pythonBinding.absolutePath,sha256:pythonBinding.sha256};
        request.point = {lockDigest:loaded.digest,geometryLockHash:sha(canonical(loaded.manifest.lock)),widthUm:info.scan.widthUm,lengthUm:info.scan.lengthUm,s2NetlistSha256:s3.s2NetlistSha256};
        request.physicalProvenance = physical; request.s3Provenance = s3;
        request.seed = info.scan.seed; request.scorePolicy = config.scorePolicy;
        request.renderedSdc = {path:sdc,sha256:sha(rendered),normalizedClockPeriodNs:loaded.manifest.lock.normalizedClockPeriodNs};
        const variables = request.makeVariables as Record<string,Json>;
        const frozen = request.frozenInputs as Record<string,Json>;
        if (!variables || !frozen || variables.SDC_FILE !== sdc) throw new Error("driver SDC binding missing");
        const nativePaths = new Set(config.nativeToolIds.map(id => loaded.tools.find(t => t.name === id)!.absolutePath));
        const make = request.makeExecutable as Record<string,Json>, audit = request.closureAudit as Record<string,Json>;
        const klayout = audit?.klayout as Record<string,Json>;
        if (!make || typeof make.path !== "string" || !nativePaths.has(make.path) || typeof variables.OPENROAD_EXE !== "string" || !nativePaths.has(variables.OPENROAD_EXE) || typeof variables.YOSYS_EXE !== "string" || !nativePaths.has(variables.YOSYS_EXE) || !klayout || typeof klayout.path !== "string" || !nativePaths.has(klayout.path)) throw new Error("driver native executable is not reserved");
        frozen.SDC_FILE = {path:sdc,sha256:sha(rendered)};
        await fs.writeFile(path.join(work,"scan-ibex.json"),JSON.stringify(request),{flag:"wx"});
        return {exitCode:0,outputs:{prepared:true}};
      }
      if (ctx.step.stepKey !== "native") throw new Error("unknown Ibex step");
      const run = (ctx as StepExecutionContextV1 & {runPlannedProcess?:()=>Promise<{exitCode:number;timedOut?:boolean;outputLimitExceeded?:boolean}>}).runPlannedProcess;
      if (!run) throw new Error("native process runner unavailable");
      const result = await run();
      if (result.timedOut || result.outputLimitExceeded) throw new Error("Ibex process interrupted");
      const classified=classifyIbexExit(result.exitCode,ctx.step.id);
      if (classified) throw classified;
      await verifyStatic(loaded,config);
      for (const f of ctx.job.inputManifest.files) await workspaceFile(ctx,f);
      return {exitCode:result.exitCode,outputs:{completed:result.exitCode===0}};
    },
    async parseResult(ctx) {
      const dir = path.join(ctx.workspacePath,"output/ibex"), data = JSON.parse(await fs.readFile(path.join(dir,"result.json"),"utf8"));
      const metrics = data.scanMetrics;
      if (!metrics || !["wnsNs","tnsNs","powerW","areaUm2","irDropV"].every(k=>typeof metrics[k] === "number" && Number.isFinite(metrics[k])) || (config.scorePolicy === null ? metrics.l3Score !== undefined : metrics.l3Score !== metrics.wnsNs) || metrics.powerW < 0 || metrics.areaUm2 <= 0 || metrics.irDropV < 0 || metrics.routerDrcCount !== 0 || data.provenance?.routerDrc?.count !== 0) throw new Error("invalid native Ibex metrics");
      const sdcHash = sha(renderScanSdc(loaded.manifest.lock,loaded.sdcTemplate));
      if (data.provenance?.renderedSDCsha256 !== sdcHash || data.provenance?.normalizedClockPeriodNs !== loaded.manifest.lock.normalizedClockPeriodNs || canonical(data.provenance?.scorePolicy) !== canonical(config.scorePolicy)) throw new Error("invalid native SDC/score provenance");
      const paths: Record<string,string> = {gds:"gds.gds",def:"def.def",spef:"spef.spef",sta:"sta.rpt",ir:"ir.txt","route-drc-metrics":"route-drc-metrics.json",provenance:"provenance.json",sdc:"rendered.sdc","activity-hook":"activity-hook.tcl","report-hook":"report-hook.tcl"};
      for (const [role,filename] of Object.entries(paths)) {
        const entry = data.artifacts?.[role];
        if (!entry || !isHash(entry.sha256) || entry.path !== path.join(dir,"artifacts",filename)) throw new Error("invalid native artifact: "+role);
        await verified(entry.path,entry.sha256);
      }
      const route = JSON.parse((await verified(data.artifacts["route-drc-metrics"].path,data.artifacts["route-drc-metrics"].sha256)).toString("utf8"));
      if (route?.detailedroute__route__drc_errors !== 0 || data.provenance?.artifacts?.["route-drc-metrics"]?.sha256 !== data.artifacts["route-drc-metrics"].sha256) throw new Error("invalid router DRC evidence");
      if (data.artifacts?.["route-drc-report"]) {
        const report = data.artifacts["route-drc-report"];
        if (report.path !== path.join(dir,"artifacts/route-drc-report.rpt")) throw new Error("invalid router DRC report");
        await verified(report.path,report.sha256);
      }
      if (data.artifacts.sdc.sha256 !== sdcHash) throw new Error("SDC artifact hash differs from rendered lock");
      if (data.artifacts?.["gds-preview"]) {
        const preview = data.artifacts["gds-preview"];
        if (preview.path !== path.join(dir,"artifacts/gds-preview.png") || preview.gdsSha256 !== data.artifacts.gds.sha256 || !isHash(preview.sha256)) throw new Error("invalid GDS preview binding");
        await verified(preview.path,preview.sha256);
      }
      const scorePolicy = await loadScanScorePolicy(loaded);
      if (!!scorePolicy !== !!config.scorePolicy) throw new Error("locked score policy changed");
      return {title:"Ibex physical scan",summary:{},data:{scanMetrics:{schemaVersion:"dtco.scan.metrics.v1",...metrics,...(scorePolicy ? {scorePolicy} : {})},provenance:data.provenance},artifactRoles:["gds","def","spef","sta","ir","route-drc-metrics",...(data.artifacts?.["route-drc-report"] ? ["route-drc-report"] : []),"provenance","sdc","activity-hook","report-hook",...(data.artifacts?.["gds-preview"] ? ["gds-preview"] : [])],parserId:"dtco-ibex",parserVersion:"1.0.0"};
    },
    async publishResult() {},
    async collectArtifacts(ctx) { return [
      {role:"gds",relativePath:"output/ibex/artifacts/gds.gds",mediaType:"application/octet-stream",required:true,publish:true},
      {role:"def",relativePath:"output/ibex/artifacts/def.def",mediaType:"text/plain",required:true,publish:true},
      {role:"spef",relativePath:"output/ibex/artifacts/spef.spef",mediaType:"text/plain",required:true,publish:true},
      {role:"sta",relativePath:"output/ibex/artifacts/sta.rpt",mediaType:"text/plain",required:true,publish:true},
      {role:"ir",relativePath:"output/ibex/artifacts/ir.txt",mediaType:"text/plain",required:true,publish:true},
      {role:"route-drc-metrics",relativePath:"output/ibex/artifacts/route-drc-metrics.json",mediaType:"application/json",required:true,publish:true},
      ...(await fs.stat(path.join(ctx.workspacePath,"output/ibex/artifacts/route-drc-report.rpt")).then(() => true, () => false) ? [{role:"route-drc-report",relativePath:"output/ibex/artifacts/route-drc-report.rpt",mediaType:"text/plain",required:false,publish:true}] : []),
      {role:"provenance",relativePath:"output/ibex/artifacts/provenance.json",mediaType:"application/json",required:true,publish:true},
      {role:"sdc",relativePath:"output/ibex/artifacts/rendered.sdc",mediaType:"text/plain",required:true,publish:true},
      {role:"activity-hook",relativePath:"output/ibex/artifacts/activity-hook.tcl",mediaType:"text/plain",required:true,publish:true},
      {role:"report-hook",relativePath:"output/ibex/artifacts/report-hook.tcl",mediaType:"text/plain",required:true,publish:true},
      ...(await fs.stat(path.join(ctx.workspacePath,"output/ibex/artifacts/gds-preview.png")).then(() => true, () => false) ? [{role:"gds-preview",relativePath:"output/ibex/artifacts/gds-preview.png",mediaType:"image/png",required:false,publish:true}] : []),
    ]; },
  };
}

