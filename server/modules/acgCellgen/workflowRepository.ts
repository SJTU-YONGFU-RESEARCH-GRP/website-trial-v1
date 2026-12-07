import { createHash,randomUUID } from "node:crypto";
import type { AcgCellgenIdentity } from "../../../shared/contracts/acgCellgen.ts";
import type { DtcoPipelineArtifactRef } from "../../../shared/contracts/dtcoPipeline.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { verifiedPipelineArtifact } from "../dtco/preparedModuleJob.ts";
import type { ModuleId } from "../../../shared/contracts/v1.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import { validateIdentity } from "./contracts.ts";

const stages = [["generate","acg-cellgen"],["model-variant","acg-model-variant"],["lef","acg-lef-writer"],["pv","acg-pv"],["char-bridge","acg-char-bridge"]] as const;
export type AcgWorkflowStage = typeof stages[number][0];
const canonical=(v:unknown):string=>Array.isArray(v)?`[${v.map(canonical).join(",")}]`:v&&typeof v==="object"?`{${Object.keys(v).sort().map(k=>`${JSON.stringify(k)}:${canonical((v as Record<string,unknown>)[k])}`).join(",")}}`:JSON.stringify(v);
type Row=Record<string,unknown>;
/** Durable stage identities and owner fencing. Only a trusted coordinator can reserve. */
export class AcgWorkflowRepository {
 constructor(readonly repos:Repositories) {}
 reserve(ownerId:string,requestKey:string,identity:AcgCellgenIdentity,configSha256:string,catalogSha256?:string, binding?:{guard:()=>void; bind:(workflowId:string)=>void}):string {
  validateIdentity(identity);
  if(!ownerId || !/^[A-Za-z0-9_-]{16,128}$/.test(requestKey) || !/^[a-f0-9]{64}$/.test(configSha256)) throw new Error("Invalid workflow snapshot");
  if(catalogSha256 && !/^[a-f0-9]{64}$/.test(catalogSha256))throw new Error("Invalid catalog hash");
  const snapshot=canonical(catalogSha256?{identity,configSha256,catalogSha256}:{identity,configSha256}), hash=createHash("sha256").update(snapshot).digest("hex");
  return this.repos.database.transaction(()=>{
   binding?.guard();
   const old=this.repos.database.sqlite.prepare("SELECT id,snapshot_sha256 FROM acg_cellgen_workflows WHERE owner_id=? AND request_key=?").get(ownerId,requestKey) as Row|undefined;
   if(old){if(old.snapshot_sha256!==hash)throw new Error("Workflow idempotency conflict");binding?.bind(String(old.id));return String(old.id);}
   const owner=this.repos.users.get(ownerId);if(!owner?.enabled || owner.deletedAt || !owner.allowedModules.includes("acg"))throw new Error("ACG authorization required");
   const id=randomUUID(),at=new Date().toISOString();
   this.repos.database.sqlite.prepare("INSERT INTO acg_cellgen_workflows(id,owner_id,request_key,identity_json,snapshot_sha256,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run(id,ownerId,requestKey,snapshot,hash,at);
   const add=this.repos.database.sqlite.prepare("INSERT INTO acg_cellgen_stages(id,workflow_id,ordinal,kind,module_id,status,created_at) VALUES(?,?,?,?,?,'pending',?)");
   stages.forEach(([kind,module],i)=>add.run(randomUUID(),id,i,kind,module,at));binding?.bind(id);return id;
  });
 }
 findPublished(ownerId:string,identity:AcgCellgenIdentity,configSha256:string,catalogSha256:string):string|null {
  const snapshot=canonical({identity,configSha256,catalogSha256});
  const hash=createHash("sha256").update(snapshot).digest("hex");
  const row=this.repos.database.sqlite.prepare(
   "SELECT id FROM acg_cellgen_workflows WHERE owner_id=? AND snapshot_sha256=? AND identity_json=? "+
   "AND status='awaiting-qualification' AND cancel_requested=0 ORDER BY finished_at DESC,id LIMIT 1"
  ).get(ownerId,hash,snapshot);
  return row ? String(row.id) : null;
 }
 get(ownerId:string,id:string):Row|null{return (this.repos.database.sqlite.prepare("SELECT * FROM acg_cellgen_workflows WHERE id=? AND owner_id=?").get(id,ownerId) as Row|undefined)??null;}
 stages(ownerId:string,id:string):Row[]{if(!this.get(ownerId,id))return [];return this.repos.database.sqlite.prepare("SELECT * FROM acg_cellgen_stages WHERE workflow_id=? ORDER BY ordinal").all(id) as Row[];}
 /** Exactly one draft per stage, assigned atomically; never creates after cancel or changed owner permissions. */
 claim(ownerId:string,id:string):{stageId:string;jobId:string;moduleId:ModuleId}|null {
  return this.repos.database.transaction(()=>{
   const w=this.get(ownerId,id),owner=this.repos.users.get(ownerId);
   if(!w || !["queued","running"].includes(String(w.status)) || w.cancel_requested || !owner?.enabled || owner.deletedAt || !owner.allowedModules.includes("acg"))return null;
   const next=this.stages(ownerId,id).find(s=>s.status!=="succeeded");if(!next || next.status!=="pending")return null;
   const jobId=randomUUID(),at=new Date().toISOString();
   this.repos.jobs.createDraft(ownerId,next.module_id as ModuleId,"run","acg-cellgen",{schemaVersion:"eda.input-manifest.v1",files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:at},jobId);
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status='preparing',job_id=? WHERE id=? AND status='pending'").run(jobId,String(next.id));
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='running' WHERE id=? AND status='queued'").run(id);
   return {stageId:String(next.id),jobId,moduleId:next.module_id as ModuleId};
  });
 }
 /** Fail a fenced preparation without creating a replacement child after a partial write. */
 failPreparation(ownerId:string,id:string,stageId:string,message:string):void {
  this.repos.database.transaction(()=>{
   const w=this.get(ownerId,id),s=this.stages(ownerId,id).find(row=>row.id===stageId);
   if(!w || w.status!=="running" || w.cancel_requested || !s || s.status!=="preparing" || !s.job_id)return;
   const job=this.repos.jobs.get(String(s.job_id));if(!job || !["draft","validating","ready"].includes(job.status))return;
   const error={type:"configuration",code:"ACG_PREPARATION_FAILED",message:message.slice(0,500),stepId:null,retryable:false,details:null};
   if(job.status==="validating")this.repos.jobs.transition(job.id,"failed",{error});
   const at=new Date().toISOString();this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status='failed',error_json=?,finished_at=? WHERE id=?").run(JSON.stringify(error),at,stageId);
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status='skipped',finished_at=? WHERE workflow_id=? AND status='pending'").run(at,id);
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='failed',finished_at=? WHERE id=?").run(at,id);
  });
 }
 /** Verification fails the graph, without rewriting an already succeeded child job. */
 failVerification(ownerId:string,id:string,stageId:string,message:string):void {
  this.repos.database.transaction(()=>{
   const w=this.get(ownerId,id),s=this.stages(ownerId,id).find(row=>row.id===stageId);
   if(!w || w.status!=="running" || w.cancel_requested || !s || s.status!=="preparing" || !s.job_id)return;
   if(this.repos.jobs.get(String(s.job_id))?.status!=="succeeded")return;
   const error={type:"validation",code:"ACG_ARTIFACT_VERIFICATION_FAILED",message:message.slice(0,500),stepId:null,retryable:false,details:null},at=new Date().toISOString();
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status='failed',error_json=?,finished_at=? WHERE id=?").run(JSON.stringify(error),at,stageId);
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status='skipped',finished_at=? WHERE workflow_id=? AND status='pending'").run(at,id);
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='failed',finished_at=? WHERE id=?").run(at,id);
  });
 }
 /** A terminal child failure propagates; successful completion still needs independent qualification. */
 sync(ownerId:string,id:string):void {
  this.repos.database.transaction(()=>{
   const w=this.get(ownerId,id);if(!w || w.status!=="running" || w.cancel_requested)return;
   const active=this.stages(ownerId,id).find(s=>s.status==="preparing" || s.status==="running");if(!active?.job_id)return;
   const job=this.repos.jobs.get(String(active.job_id));if(!job || job.ownerId!==ownerId || job.moduleId!==active.module_id)throw new Error("Workflow child identity changed");
   if(["failed","cancelled","interrupted"].includes(job.status)){
    const at=new Date().toISOString();this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status=?,error_json=?,finished_at=? WHERE id=?").run(job.status,JSON.stringify(job.error),at,String(active.id));
    this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status='skipped',finished_at=? WHERE workflow_id=? AND status='pending'").run(at,id);
    this.repos.database.sqlite.prepare("UPDATE acg_cellgen_workflows SET status=?,finished_at=? WHERE id=?").run(job.status,at,id);
   }
   // A success is deliberately not promoted until its producer-specific artifacts are verified.
  });
 }
 /** Advance only from independently verified bytes and the stage's real producer result. */
 async finish(ownerId:string,id:string,stageId:string,refs:DtcoPipelineArtifactRef[],storage:StorageService):Promise<boolean> {
  const current=this.stages(ownerId,id).find(s=>s.id===stageId);
  if(!current || !current.job_id || !Array.isArray(refs) || !refs.length || new Set(refs.map(r=>r.artifactId)).size!==refs.length)throw new Error("Verified stage artifacts required");
  const job=this.repos.jobs.get(String(current.job_id));
  if(!job || job.ownerId!==ownerId || job.moduleId!==current.module_id || job.status!=="succeeded" || !job.resultId)throw new Error("Stage child has no successful result");
  const parser:Record<AcgWorkflowStage,string>={generate:"acg-cellgen","model-variant":"acg-model-variant",lef:"acg-lef-writer",pv:"acg-pv-sky130","char-bridge":"acg-char-bridge"};
  const result=this.repos.results.get(job.moduleId,job.resultId,ownerId,false);
  const expected=current.kind==="pv" && JSON.parse(String(this.get(ownerId,id)?.identity_json)).identity.profile==="gf180-strict"?"acg-pv":parser[current.kind as AcgWorkflowStage];
  if(!result || result.provenance.origin!=="computed" || result.provenance.jobId!==job.id || result.provenance.parserId!==expected)throw new Error("Unexpected stage producer");
  const required:Record<AcgWorkflowStage,string[]>={generate:["generation","gds"],"model-variant":["modelVariant"],lef:["lef","lefEvidence"],pv:["pv","drc-report","drc-report"],"char-bridge":["characterization","liberty"]};
  const roles:string[]=[];
  for(const ref of refs){
   if(ref.sourceJobId!==job.id || ref.resultId!==job.resultId)throw new Error("Stage artifact source differs");
   await verifiedPipelineArtifact(this.repos,storage,ownerId,ref);
   const artifact=this.repos.artifacts.get(ref.artifactId);if(!artifact)throw new Error("Missing stage artifact");roles.push(artifact.role);
  }
  const profile=JSON.parse(String(this.get(ownerId,id)?.identity_json)).identity.profile;
  const stageRequired=current.kind==="pv" && profile==="gf180-strict" ? ["pv","drc-report"] : required[current.kind as AcgWorkflowStage];
  for(const role of stageRequired){const i=roles.indexOf(role);if(i<0)throw new Error("Missing required stage artifact: "+role);roles.splice(i,1);}
  return this.repos.database.transaction(()=>{
   const w=this.get(ownerId,id),stage=this.stages(ownerId,id).find(s=>s.id===stageId);
   if(!w || w.status!=="running" || w.cancel_requested || !stage || stage.job_id!==job.id || stage.status!=="preparing" || this.repos.jobs.get(job.id)?.status!=="succeeded")return false;
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status='succeeded',artifacts_json=?,finished_at=? WHERE id=?").run(JSON.stringify(refs),new Date().toISOString(),stageId);
   if(!this.stages(ownerId,id).some(s=>s.status!=="succeeded"))this.repos.database.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='awaiting-qualification' WHERE id=? AND status='running'").run(id);
   return true;
  });
 }
 cancel(ownerId:string,id:string):string|null {
  return this.repos.database.transaction(()=>{
   const w=this.get(ownerId,id);if(!w || !["queued","running"].includes(String(w.status)))return null;
   const active=this.stages(ownerId,id).find(s=>s.job_id && ["preparing","running"].includes(String(s.status)));
   const at=new Date().toISOString();this.repos.database.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='cancelled',cancel_requested=1,finished_at=? WHERE id=?").run(at,id);
   this.repos.database.sqlite.prepare("UPDATE acg_cellgen_stages SET status='cancelled',finished_at=? WHERE workflow_id=? AND status IN ('pending','preparing','running')").run(at,id);
   const child=active?.job_id?this.repos.jobs.get(String(active.job_id)):null;
   if(child && ["queued","running"].includes(child.status))this.repos.jobs.requestCancel(child.id);
   return active?.job_id?String(active.job_id):null;
  });
 }
}
