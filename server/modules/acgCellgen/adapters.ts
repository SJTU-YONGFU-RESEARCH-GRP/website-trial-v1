import { ACG_CELLGEN_MODULE_IDS, type DraftValidationContextV1, type ModuleAdapterV1, type ModuleId } from "../../../shared/contracts/v1.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import { unavailableControls, validateIdentity } from "./contracts.ts";

/** Runtime implementations are server-owned and must validate native output provenance. */
export type AcgStageRuntimes = Partial<Record<ModuleId, ModuleAdapterV1>>;
type Validation = Awaited<ReturnType<ModuleAdapterV1["validateDraft"]>>;
const canonical=(v:unknown):string=>Array.isArray(v)?`[${v.map(canonical).join(",")}]`:v && typeof v==="object"?`{${Object.keys(v).sort().map(k=>`${JSON.stringify(k)}:${canonical((v as Record<string,unknown>)[k])}`).join(",")}}`:JSON.stringify(v);
const invalid=(code:string,message:string):Validation=>({valid:false,warnings:[],errors:[{type:"configuration",code,message,stepId:null,retryable:false,details:null}]});
/** A public draft cannot impersonate a workflow child, even if its module is allowed. */
export function createAcgCellgenAdapters(repositories:Repositories,runtimes:AcgStageRuntimes={}, allowAdminDiagnostics=false, authorize:(ownerId:string,jobId:string)=>boolean=(ownerId)=>repositories.users.get(ownerId)?.role==="admin"):ModuleAdapterV1[] {
 return ACG_CELLGEN_MODULE_IDS.map(moduleId=>{
  const runtime=runtimes[moduleId];
  if(runtime && runtime.moduleId!==moduleId)throw new Error("Incorrect ACG stage runtime");
  const validate=async(context:DraftValidationContextV1):Promise<Validation>=>{
   const row=repositories.database.sqlite.prepare("SELECT w.owner_id,w.status,w.cancel_requested,w.identity_json,s.module_id,s.status stage_status FROM acg_cellgen_stages s JOIN acg_cellgen_workflows w ON w.id=s.workflow_id WHERE s.job_id=?").get(context.job.id) as {owner_id:string;status:string;cancel_requested:number;identity_json:string;module_id:string;stage_status:string}|undefined;
   if(!row || row.owner_id!==context.job.ownerId || row.module_id!==moduleId || row.status!=="running" || row.cancel_requested || row.stage_status!=="preparing")return invalid("ACG_WORKFLOW_FENCE","A live owned cell workflow stage is required");
   try {const snapshot=JSON.parse(row.identity_json);validateIdentity(snapshot.identity);if(unavailableControls(snapshot.identity).length && !(allowAdminDiagnostics && runtime && context.job.parameters.acgDiagnostic===true && authorize(context.job.ownerId,context.job.id)))return invalid("ACG_CONTROLS_UNAVAILABLE","Native implementation of all requested controls has not been verified");}catch{return invalid("ACG_INVALID_SNAPSHOT","Invalid frozen cell workflow identity");}
   if(runtime && canonical(context.job.parameters.acgCellgenIdentity)!==canonical(JSON.parse(row.identity_json).identity))return invalid("ACG_IDENTITY_MISMATCH","Child candidate does not match frozen workflow identity");
   if(!runtime)return invalid("ACG_RUNTIME_UNAVAILABLE","Native research cell runtime is not configured and verified");
   const result=await runtime.validateDraft(context);if(!result.valid || result.errors.length)return result;
   return runtime.validate ? runtime.validate(context) : result;
  };
  const need=()=>{if(!runtime)throw new Error("Native research cell runtime is unavailable");return runtime;};
  return {moduleId,capabilities:context=>runtime?runtime.capabilities(context):Promise.resolve([]),validate,validateDraft:validate,
   async buildPlan(context){const check=await validate(context);if(!check.valid || check.errors.length)throw new Error(check.errors.map(e=>e.code).join(", "));return need().buildPlan(context);},
   executeStep:context=>need().executeStep(context),parseResult:context=>need().parseResult(context),publishResult:(context,result)=>need().publishResult(context,result),collectArtifacts:context=>need().collectArtifacts(context)};
 });
}
