import { createHash, randomUUID } from "node:crypto";
import { constants } from "node:fs";
import fs from "node:fs/promises";
import { TextDecoder } from "node:util";
import type { AcgCellgenIdentity, AcgCharBridgeResult, AcgCellRegistryRecord } from "../../../shared/contracts/acgCellgen.ts";
import type { StructuredJobErrorV1 } from "../../../shared/contracts/v1.ts";
import type { ProcessRunResult } from "../../app/process/safeProcess.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { AcgCellRegistry } from "./registry.ts";
import { validateBridge, validateIdentity } from "./contracts.ts";

// Declared sequential (DFF_RESET/DFF_SET) characterization results use the dedicated
// `acg.dff-char-result.v1` schema published by the trusted declared producer; their semantic
// validation (records, Liberty binding, admission) is performed by the sequential runtime parser.
const isDeclaredDffResult = (value: unknown): boolean => !!value && typeof value === "object" && (value as { schemaVersion?: unknown }).schemaVersion === "acg.dff-char-result.v1";
const validateDeclaredDffResult = (value: unknown): void => {
  if (!value || typeof value !== "object") throw new Error("Invalid declared DFF characterization result");
  const result = value as Record<string, unknown>;
  const liberty = result.liberty as { sha256?: unknown } | undefined;
  if (typeof result.accepted !== "boolean" || !["PASS", "TOOL_CRASH"].includes(String(result.code)) || result.declared !== true) throw new Error("Invalid declared DFF characterization decision");
  if (typeof result.cellName !== "string" || !result.cellName || typeof result.master !== "string" || !result.master || result.cellName !== result.master) throw new Error("Invalid declared DFF characterization identity");
  if (!liberty || typeof liberty.sha256 !== "string" || !/^[0-9a-f]{64}$/.test(liberty.sha256)) throw new Error("Invalid declared DFF Liberty binding");
  if (!Number.isSafeInteger(result.records) || (result.records as number) < 0) throw new Error("Invalid declared DFF record count");
  if (!Array.isArray(result.limitations) || result.limitations.length === 0 || !result.limitations.every((item) => typeof item === "string" && item.length > 0)) throw new Error("Invalid declared DFF limitations");
};

// Fixed by the server's trusted adapter plan, never supplied by a request.
export const ACG_BRIDGE_REPORT = "output/acg-char-bridge/result.json";
const canonical=(value:unknown):string => Array.isArray(value) ? `[${value.map(canonical).join(",")}]` : value && typeof value === "object" ? `{${Object.keys(value).sort().map(k=>`${JSON.stringify(k)}:${canonical((value as Record<string,unknown>)[k])}`).join(",")}}` : JSON.stringify(value);
/** JSON.parse accepts duplicate object keys; reject them for immutable evidence. */
function strictJson(text:string):unknown {
 const value:unknown=JSON.parse(text,(_key,item)=>{if(typeof item==="number" && !Number.isFinite(item)) throw new Error("Non-finite JSON number");return item;});
 let i=0; const space=()=>{while(/\s/.test(text[i]??"") && i<text.length)i++;};
 const string=():string=>{const start=i++; while(i<text.length){if(text[i]==="\\"){i+=2;continue;} if(text[i++]==='"')break;}return JSON.parse(text.slice(start,i)) as string;};
 const visit=():void=>{space(); const c=text[i]; if(c==='"'){string();return;} if(c==='{'){i++;space();const seen=new Set<string>();if(text[i]==='}'){i++;return;}while(true){space();const key=string();if(seen.has(key))throw new Error("Duplicate JSON key");seen.add(key);space();i++;visit();space();if(text[i++]==='}')return;}} if(c==='['){i++;space();if(text[i]===']'){i++;return;}while(true){visit();space();if(text[i++]===']')return;}} while(i<text.length && !/[\s,\]\}]/.test(text[i]!))i++;};
 visit();return value;
}
const invalidResult=(reason:string):AcgCharBridgeResult=>({schemaVersion:"acg.char-bridge-result.v1",accepted:false,code:"TOOL_CRASH",artifacts:{},kpi_snapshot:{directMetrics:{},libcharxMetrics:{},diagnosis:{issues:[{reason}],mismatches:[],comparedMetrics:[],metricCount:0}}});
export type BridgeOutcome = { kind:"success"; report:AcgCharBridgeResult; sha256:string } | { kind:"rejected"; record:AcgCellRegistryRecord; artifactId:string; sha256:string; replayed:boolean };

/** Invoked only by the server adapter after runPlannedProcess has returned. */
export class AcgBridgeOutcomeService {
 constructor(readonly repositories:Repositories, readonly storage:StorageService, readonly registry:AcgCellRegistry) {}
 async record(ownerId:string, jobId:string, stepId:string, identity:AcgCellgenIdentity, process:ProcessRunResult):Promise<BridgeOutcome> {
  validateIdentity(identity);
  if(!Number.isSafeInteger(process.processId) || process.processId<=0 || !Number.isSafeInteger(process.processGroupId) || process.processGroupId<=0 || !Number.isSafeInteger(process.exitCode) || process.signal!==null || process.timedOut || process.outputLimitExceeded) throw new Error("Bridge process did not finish normally");
  const job=this.repositories.jobs.get(jobId);
  if(!job || job.ownerId!==ownerId || job.workspaceRelativePath!==`jobs/${job.id}` || canonical(job.parameters.acgCellgenIdentity)!==canonical(identity)) throw new Error("Bridge job owner or frozen candidate identity differs");
  const relative=`${job.workspaceRelativePath}/${ACG_BRIDGE_REPORT}`;
  // Reject symlinks in every path component and open with NOFOLLOW. The report
  // resides under this job's fixed output path, not an adapter/user path.
  const reportPath=this.storage.resolve(relative);
  const actual=await this.storage.resolveExisting(relative);
  if(actual!==reportPath) throw new Error("Bridge report path contains a symlink");
  const file=await fs.open(reportPath,constants.O_RDONLY | constants.O_NOFOLLOW);
  let bytes:Buffer;
  try {
   const before=await file.stat(); if(!before.isFile() || before.size<=0 || before.size>16*1024*1024) throw new Error("Bridge report is not a bounded regular file");
   bytes=await file.readFile(); const after=await file.stat();
   if(bytes.length!==before.size || after.size!==before.size || after.mtimeMs!==before.mtimeMs || after.ctimeMs!==before.ctimeMs) throw new Error("Bridge report changed during read");
  } finally { await file.close(); }
  const sha256=createHash("sha256").update(bytes).digest("hex");
  let report:AcgCharBridgeResult, malformed=false;
  try { const raw:unknown=strictJson(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
   if(isDeclaredDffResult(raw)) { validateDeclaredDffResult(raw); report=raw as unknown as AcgCharBridgeResult; }
   else { validateBridge(raw); report=raw; }
   if((process.exitCode===0)!==report.accepted) throw new Error("Bridge exit code disagrees with report");
  } catch(error) { malformed=true; report=invalidResult("Invalid bridge output: " + (error instanceof Error ? error.message : "invalid JSON")); }
  const assertLive=()=>{
   const current=this.repositories.jobs.get(jobId), step=this.repositories.jobs.steps(jobId).find(s=>s.id===stepId);
   if(!current || current.ownerId!==ownerId || current.status!=="running" || this.repositories.jobs.isCancelRequested(jobId) || canonical(current.parameters.acgCellgenIdentity)!==canonical(identity) || !step || step.stepKey!=="char-bridge" || step.status!=="running" || step.processId!==process.processId || step.processGroupId!==process.processGroupId) throw new Error("Bridge job no longer owns a live matching process");
  };
  const prior=this.repositories.database.sqlite.prepare("SELECT * FROM acg_bridge_outcomes WHERE job_id=?").get(jobId) as Record<string,unknown>|undefined;
  if(prior) {
   if(prior.step_id!==stepId || prior.report_sha256!==sha256 || Number(prior.process_id)!==process.processId || Number(prior.exit_code)!==process.exitCode) throw new Error("Bridge outcome conflicts with prior recording");
   const record=this.registry.get(ownerId,String(prior.registry_id)); if(!record) throw new Error("Bridge outcome registry record missing");
   return {kind:"rejected",record,artifactId:String(prior.artifact_id),sha256,replayed:true};
  }
  assertLive();
  if(report.accepted) return {kind:"success",report,sha256};
  const artifactDirectory=this.storage.resolve(`${job.workspaceRelativePath}/artifacts`);
  if(await this.storage.resolveExisting(`${job.workspaceRelativePath}/artifacts`)!==artifactDirectory) throw new Error("Bridge artifact directory contains a symlink");
  const artifactId=randomUUID(), artifactRelative=`${job.workspaceRelativePath}/artifacts/acg-bridge-${artifactId}.json`, target=await this.storage.safeDestination(artifactRelative);
  await fs.writeFile(target,bytes,{flag:"wx",mode:0o440});
  try {
   const result=this.repositories.database.transaction(()=>{
    const existing=this.repositories.database.sqlite.prepare("SELECT * FROM acg_bridge_outcomes WHERE job_id=?").get(jobId) as Record<string,unknown>|undefined;
    if(existing) {
     if(existing.step_id!==stepId || existing.report_sha256!==sha256 || Number(existing.process_id)!==process.processId || Number(existing.exit_code)!==process.exitCode) throw new Error("Bridge outcome conflicts with prior recording");
     const record=this.registry.get(ownerId,String(existing.registry_id)); if(!record) throw new Error("Bridge outcome registry record missing");
     return {kind:"rejected" as const,record,artifactId:String(existing.artifact_id),sha256,replayed:true};
    }
    assertLive();
    const code=malformed?"TOOL_OUTPUT_INVALID":"TOOL_CRASH";
    const error:StructuredJobErrorV1={type:malformed?"parser":"tool_exit",code,message:malformed?"Invalid characterization bridge output":"Characterization bridge rejected the cell",stepId,retryable:false,details:{reportSha256:sha256,reportArtifactId:artifactId}};
    const record=this.registry.reject(ownerId,identity,report), now=new Date().toISOString();
    this.repositories.artifacts.insert({id:artifactId,jobId,resultId:null,ownerId,moduleId:job.moduleId,stepId,role:"acg-char-bridge-diagnostic",relativePath:artifactRelative,mediaType:malformed?"application/octet-stream":"application/json",sizeBytes:bytes.length,sha256,visibility:"private",createdAt:now});
    this.repositories.jobs.updateStep(stepId,"failed",0,undefined,undefined,process.exitCode,error);
    this.repositories.jobs.transition(jobId,"failed",{error,exitCode:process.exitCode});
    this.repositories.database.sqlite.prepare("INSERT INTO acg_bridge_outcomes VALUES(?,?,?,?,?,?,?,?)").run(jobId,stepId,record.id,artifactId,sha256,process.processId,process.exitCode,now);
    return {kind:"rejected" as const,record,artifactId,sha256,replayed:false};
   });
   if(result.replayed) await fs.unlink(target).catch(()=>{});
   return result;
  } catch(error) { await fs.unlink(target).catch(()=>{}); throw error; }
 }
}
