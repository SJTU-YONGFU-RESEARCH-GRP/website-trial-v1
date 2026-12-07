import type { JsonObject } from "../../../shared/contracts/v1.ts";
import { SCAN_MODULE_IDS } from "../../../shared/contracts/v1.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { ModuleRegistry } from "../../app/modules/registry.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { prepareModuleJob, verifiedPipelineArtifact, type PreparedModuleInput } from "./preparedModuleJob.ts";
import { ScanRepository, type ScanArtifactRef, type ScanStage } from "./scanRepository.ts";

type Row = Record<string, unknown>;
export interface ScanPreparation {
 inputs: PreparedModuleInput[];
 parameters: JsonObject;
 expectedConfigurationHash?: string;
}
/** Implementations bind trusted, frozen assets and native adapter parameters, never synthetic results. */
export interface ScanRuntime {
 lockDigest?: string;
 ready?(): boolean;
 coversGeometry?(widthsUm: number[], lengthsUm: number[]): boolean;
 prepare(context: { batch: Row; stage: ScanStage; run: Row | null; upstream: ScanArtifactRef[] }): Promise<ScanPreparation>;
}
export class ScanCoordinator {
 readonly scans: ScanRepository;
 private active = false;
 constructor(readonly repositories: Repositories, readonly storage: StorageService, readonly registry: ModuleRegistry, readonly runtime: ScanRuntime | null, readonly maxActive = 4, private readonly cancelRunning?: (id: string) => void, private readonly fenceHeld: () => boolean = () => true) {
  if (!Number.isSafeInteger(maxActive) || maxActive < 1) throw new Error("maxActive must be positive");
  this.scans = new ScanRepository(repositories.database);
 }
 ready(lockDigest?: string): boolean { return !!this.runtime && (!this.runtime.ready || this.runtime.ready()) && (!lockDigest || !this.runtime.lockDigest || this.runtime.lockDigest === lockDigest) && SCAN_MODULE_IDS.every(id => !!this.registry.get(id)); }
 coversGeometry(widthsUm: number[], lengthsUm: number[]): boolean { return !!this.runtime && (!this.runtime.coversGeometry || this.runtime.coversGeometry(widthsUm,lengthsUm)); }
 /** Call only under a caller-held exclusive worker startup fence after all old coordinators have stopped. */
 recoverExclusive(): number {
  const rows=this.repositories.database.sqlite.prepare("SELECT id FROM dtco_scan_batches WHERE status='running'").all() as Row[];
  let total=0;
  for(const row of rows) { const id=String(row.id); total+=this.scans.recover(id); this.cleanup(id); }
  return total;
 }
 async tick(): Promise<void> {
  if(this.active || !this.fenceHeld()) return; this.active=true;
  try {
   const batches=this.repositories.database.sqlite.prepare("SELECT * FROM dtco_scan_batches WHERE status IN ('queued','running') OR EXISTS (SELECT 1 FROM dtco_scan_stages s WHERE s.batch_id=dtco_scan_batches.id AND (s.status IN ('preparing','queued','running') OR EXISTS (SELECT 1 FROM jobs j WHERE j.id=s.job_id AND j.status IN ('draft','validating','ready','queued','running')))) ORDER BY created_at,id").all() as Row[];
   for(const batch of batches) await this.advance(String(batch.id));
  } finally { this.active=false; }
 }
 private async advance(id:string):Promise<void> {
  let batch=this.scans.get(id); if(!batch)return;
  if (!["queued","running"].includes(String(batch.status))) { this.cleanup(id); return; }
  const owner=this.repositories.users.get(String(batch.owner_id));
  if(!owner?.enabled || owner.deletedAt || !owner.allowedModules.includes("dtco")) {
   const active=this.scans.stages(id).find(s=>["preparing","queued","running"].includes(s.status));
   if(active) this.scans.fail(id,active.id,{code:"SCAN_FORBIDDEN"}); else this.scans.cancel(id);
   this.cleanup(id); return;
  }
  for(const node of this.scans.stages(id).filter(s=>s.jobId && ["preparing","queued","running"].includes(s.status))) {
   const job=this.repositories.jobs.get(node.jobId!);
   if(!job) { this.scans.fail(id,node.id,{code:"SCAN_JOB_MISSING"}); break; }
   if(job.status==="succeeded") {
    try {
     if(!job.resultId)throw new Error("Completed scan job has no result");
     const refs=this.repositories.artifacts.listJob(job.id).filter(a=>a.resultId===job.resultId).map(a=>({artifactId:a.id,sourceJobId:job.id,resultId:job.resultId!,relativePath:a.relativePath,sha256:a.sha256,sizeBytes:a.sizeBytes}));
     if(!refs.length)throw new Error("Completed scan job has no artifacts");
     for(const ref of refs)await verifiedPipelineArtifact(this.repositories,this.storage,owner.id,ref);
     if(!this.fenceHeld()) return;
     this.scans.finish(id,node.id,refs);
    } catch(error) { if(!this.fenceHeld()) return; this.scans.fail(id,node.id,{code:"SCAN_ARTIFACT_INVALID",message:error instanceof Error?error.message:String(error)}); break; }
   } else if(["failed","cancelled","interrupted"].includes(job.status)) { this.scans.fail(id,node.id,{code:"SCAN_JOB_TERMINATED",status:job.status,error:job.error}); break; }
   else if(["queued","running"].includes(job.status)) this.scans.syncJob(id,node.id);
  }
  batch=this.scans.get(id); if(!batch||!["queued","running"].includes(String(batch.status))) { this.cleanup(id); return; }
  if(!this.ready()) return;
  for(const candidate of this.scans.readyStages(id)) {
   if(!this.fenceHeld() || !this.scans.claim(id,candidate.id,this.maxActive)) break;
   try {
    const stages=this.scans.stages(id), node=stages.find(s=>s.id===candidate.id)!;
    const dependencies=this.scans.dependencies(id).filter(d=>d.stage_id===node.id).map(d=>stages.find(s=>s.id===d.prerequisite_id)!);
    const upstream=dependencies.flatMap(s=>s.artifacts);
    for(const ref of upstream)await verifiedPipelineArtifact(this.repositories,this.storage,owner.id,ref);
    if(!this.fenceHeld()) return;
    if(node.kind==="benchmark-gate") { if(!this.scans.finishPassThrough(id,node.id))throw new Error("Scan gate was cancelled or lost its prerequisite"); continue; }
    if(!this.fenceHeld()) throw new Error("Worker fence lost");
    const jobId=this.scans.createBoundJob(this.repositories,id,node.id);
    if(!jobId) throw new Error("Scan job reservation was cancelled or unauthorized");
    const run=node.runId ? this.scans.runs(id).find(r=>r.id===node.runId)??null : null;
    const prepared=await this.runtime!.prepare({batch:this.scans.get(id)!,stage:{...node,jobId},run,upstream});
    await prepareModuleJob(this.repositories,this.storage,this.registry,jobId,prepared.inputs,prepared.parameters,prepared.expectedConfigurationHash,this.fenceHeld);
    this.scans.syncJob(id,node.id);
   } catch(error) {
    const current=this.scans.get(id);
    if(this.fenceHeld() && current && ["queued","running"].includes(String(current.status))) this.scans.fail(id,candidate.id,{code:"SCAN_PREPARATION_FAILED",message:error instanceof Error?error.message:String(error)});
    if(this.fenceHeld()) this.cleanup(id); break;
   }
  }
 }
 /** Terminalize unfinished drafts and request cancellation for queued/running children; never alter success. */
 private cleanup(id:string):void {
  const batch=this.scans.get(id); if(!batch||["queued","running"].includes(String(batch.status)))return;
  const status=batch.status==="cancelled"?"cancelled":batch.status==="interrupted"?"interrupted":"failed", at=new Date().toISOString();
  for(const node of this.scans.stages(id).filter(s=>s.jobId || ["preparing","queued","running"].includes(s.status))) {
   const job=node.jobId?this.repositories.jobs.get(node.jobId):null;
   if(job && ["queued","running"].includes(job.status)) {
    this.repositories.jobs.requestCancel(job.id); if(job.status==="running")this.cancelRunning?.(job.id);
    if(job.status==="running")continue;
   } else if(job && ["draft","validating","ready"].includes(job.status)) {
    this.repositories.database.sqlite.prepare("UPDATE jobs SET status=?,finished_at=?,updated_at=? WHERE id=? AND status IN ('draft','validating','ready')").run(status,at,at,job.id);
   }
   this.repositories.database.sqlite.prepare("UPDATE dtco_scan_stages SET status=?,finished_at=? WHERE id=? AND status IN ('preparing','queued','running')").run(status,at,node.id);
  }
 }
}
