import type { JsonObject } from "../../../shared/contracts/v1.ts";
import type { DtcoPipelineArtifactRef } from "../../../shared/contracts/dtcoPipeline.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import type { ModuleRegistry } from "../../app/modules/registry.ts";
import { enqueuePipelineChild,prepareModuleJob, type PreparedModuleInput } from "../dtco/preparedModuleJob.ts";
import { AcgWorkflowRepository } from "./workflowRepository.ts";

/** Server-owned builder must derive all files from locked config and verified predecessor artifacts. */
export interface AcgStagePreparation {
 inputs:PreparedModuleInput[]; parameters:JsonObject; configurationHash:string;
}
export interface AcgCoordinatorRuntime {
 prepare(ownerId:string,workflowId:string,stageId:string):Promise<AcgStagePreparation>;
 artifacts(ownerId:string,workflowId:string,stageId:string):Promise<DtcoPipelineArtifactRef[]>;
}
/** Caller must hold the worker's exclusive process fence. No runtime means no work. */
export class AcgWorkflowCoordinator {
 private busy=new Set<string>();
 constructor(private workflows:AcgWorkflowRepository,private storage:StorageService,private registry:ModuleRegistry,private runtime:AcgCoordinatorRuntime|null,private ownsFence:()=>boolean) {}
 async tickAll():Promise<void> {
  if(!this.runtime || !this.ownsFence())return;
  const rows=this.workflows.repos.database.sqlite.prepare("SELECT id,owner_id FROM acg_cellgen_workflows WHERE status IN ('queued','running') ORDER BY created_at LIMIT 8").all() as Array<{id:string;owner_id:string}>;
  for(const row of rows){if(!this.ownsFence())return;try{await this.tick(row.owner_id,row.id);}catch{/* Isolate workflows; their state and evidence remain durable. */}}
 }
 async tick(ownerId:string,id:string):Promise<void> {
  if(!this.runtime || !this.ownsFence() || this.busy.has(id))return;
  this.busy.add(id);
  try {
   this.workflows.sync(ownerId,id);
   const workflow=this.workflows.get(ownerId,id);if(!workflow || !["queued","running"].includes(String(workflow.status)) || workflow.cancel_requested)return;
   let stage=this.workflows.stages(ownerId,id).find(s=>s.status==="preparing");
   if(!stage){const claimed=this.workflows.claim(ownerId,id);if(!claimed)return;stage=this.workflows.stages(ownerId,id).find(s=>s.id===claimed.stageId);}
   if(!stage?.job_id)return;
   const job=this.workflows.repos.jobs.get(String(stage.job_id));if(!job)throw new Error("Missing reserved ACG child");
   const stillOwned=()=>this.ownsFence() && this.workflows.get(ownerId,id)?.status==="running" && !this.workflows.get(ownerId,id)?.cancel_requested;
   if(job.status==="draft"){
    try {const prepared=await this.runtime.prepare(ownerId,id,String(stage.id));if(!stillOwned())return;
     await prepareModuleJob(this.workflows.repos,this.storage,this.registry,job.id,prepared.inputs,prepared.parameters,prepared.configurationHash,stillOwned);
    } catch(error) {if(stillOwned())this.workflows.failPreparation(ownerId,id,String(stage.id),error instanceof Error?error.message:"Native preparation failed");}
   } else if(job.status==="ready") {
    // Only a fenced startup owner may resume a fully frozen child.
    if(stillOwned())enqueuePipelineChild(this.workflows.repos,job.id,stillOwned);
   } else if(job.status==="validating") {
    // A previous preparer died before freezing: retain the failed child, never duplicate it.
    this.workflows.repos.jobs.transition(job.id,"failed",{error:{type:"configuration",code:"ACG_PREPARATION_INTERRUPTED",message:"Cell stage preparation was interrupted",stepId:null,retryable:false,details:null}});
    this.workflows.sync(ownerId,id);
   } else if(job.status==="succeeded") {
    try {const refs=await this.runtime.artifacts(ownerId,id,String(stage.id));
     if(stillOwned())await this.workflows.finish(ownerId,id,String(stage.id),refs,this.storage);
    } catch(error){if(stillOwned())this.workflows.failVerification(ownerId,id,String(stage.id),error instanceof Error?error.message:"Artifact verification failed");}
   }
  } finally {this.busy.delete(id);}
 }
}
