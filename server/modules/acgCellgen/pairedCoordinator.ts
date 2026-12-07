import {publishPairedComparison} from './pairedComparisonPublication.ts';
import type {JsonObject} from '../../../shared/contracts/v1.ts';
import type {DtcoPipelineArtifactRef} from '../../../shared/contracts/dtcoPipeline.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {ModuleRegistry} from '../../app/modules/registry.ts';
import {prepareModuleJob,enqueuePipelineChild,type PreparedModuleInput} from '../dtco/preparedModuleJob.ts';
import {AcgPairedIbexRepository} from './pairedRepository.ts';

/** Admin-owned builder must derive every input from the single frozen pair plan. */
export interface PairedIbexRuntime {
 prepare(owner:string,run:string,branch:string):Promise<{inputs:PreparedModuleInput[];parameters:JsonObject;configurationHash:string}>;
 artifacts(owner:string,run:string,branch:string):Promise<DtcoPipelineArtifactRef[]>;
}
/** Call only while holding the worker's exclusive process fence. A null runtime cannot dispatch. */
export class PairedIbexCoordinator {
 private readonly busy=new Set<string>();
 constructor(private readonly journal:AcgPairedIbexRepository,private readonly storage:StorageService,private readonly registry:ModuleRegistry,private readonly runtime:PairedIbexRuntime|null,private readonly ownsFence:()=>boolean){}
 async tickAll():Promise<void>{
  if(!this.runtime || !this.ownsFence())return;
  const rows=this.journal.repos.database.sqlite.prepare("SELECT id,owner_id FROM acg_paired_ibex_runs WHERE status IN ('queued','running') AND NOT EXISTS (SELECT 1 FROM acg_paired_staged_enrollments s WHERE s.run_id=acg_paired_ibex_runs.id) AND NOT EXISTS (SELECT 1 FROM acg_paired_staged_runs s WHERE s.run_id=acg_paired_ibex_runs.id) ORDER BY created_at LIMIT 8").all() as {id:string;owner_id:string}[];
  for(const row of rows){if(!this.ownsFence())return;try{await this.tick(row.owner_id,row.id);}catch{/* One broken run cannot starve other owners. */}}
  const completed=this.journal.repos.database.sqlite.prepare("SELECT r.id,r.owner_id FROM acg_paired_ibex_runs r WHERE r.status='succeeded' AND (SELECT count(DISTINCT b.kind) FROM acg_paired_ibex_branches b JOIN artifacts a ON a.job_id=b.job_id AND a.owner_id=r.owner_id WHERE b.run_id=r.id AND a.role='shared-lock')=2 AND NOT EXISTS (SELECT 1 FROM acg_paired_ibex_branches b JOIN artifacts a ON a.job_id=b.job_id WHERE b.run_id=r.id AND a.role='comparative-ppa') ORDER BY r.created_at LIMIT 8").all() as {id:string;owner_id:string}[];
  for(const row of completed){if(!this.ownsFence())return;try{await publishPairedComparison(this.journal.repos,this.storage,row.owner_id,row.id,this.ownsFence);}catch{/* A missing report never changes native branch status. */}}
 }
 async tick(owner:string,id:string):Promise<void>{
  if(!this.runtime || !this.ownsFence() || this.busy.has(id) || this.journal.repos.database.sqlite.prepare('SELECT 1 FROM acg_paired_staged_enrollments WHERE run_id=? UNION SELECT 1 FROM acg_paired_staged_runs WHERE run_id=?').get(id,id))return;
  this.busy.add(id);
  try {
   this.journal.sync(owner,id);
   for(const kind of ['reference','treatment'] as const){
    const live=()=>{const run=this.journal.get(owner,id);return this.ownsFence() && this.journal.authorized(owner) && !!run && ['queued','running'].includes(String(run.status)) && !run.cancel_requested;};
    if(!live())return;
    let branch=this.journal.branches(owner,id).find(x=>x.kind===kind);
    if(branch?.status==='pending'){this.journal.claim(owner,id,kind);branch=this.journal.branches(owner,id).find(x=>x.kind===kind);}
    if(branch?.status!=='preparing'||!branch.job_id)continue;
    const job=this.journal.repos.jobs.get(String(branch.job_id));
    if(!job){this.journal.fail(owner,id,String(branch.id),'Reserved branch job missing');continue;}
    try {
     if(job.status==='draft'){
      const prepared=await this.runtime.prepare(owner,id,String(branch.id));if(!live())return;
      await prepareModuleJob(this.journal.repos,this.storage,this.registry,job.id,prepared.inputs,prepared.parameters,prepared.configurationHash,live);
     }else if(job.status==='ready'){if(live())enqueuePipelineChild(this.journal.repos,job.id,live);
     }else if(job.status==='validating'){
      this.journal.repos.jobs.transition(job.id,'failed',{error:{type:'configuration',code:'PAIRED_PREPARATION_INTERRUPTED',message:'Paired preparation was interrupted',stepId:null,retryable:false,details:null}});this.journal.sync(owner,id);
     }else if(job.status==='succeeded'){
      const refs=await this.runtime.artifacts(owner,id,String(branch.id));if(live())await this.journal.finish(owner,id,String(branch.id),refs);
     }
    }catch(error){if(live())this.journal.fail(owner,id,String(branch.id),error instanceof Error?error.message:'Paired branch failed verification');}
   }
   this.journal.sync(owner,id);
   await publishPairedComparison(this.journal.repos,this.storage,owner,id,this.ownsFence);
  }finally{this.busy.delete(id);}
 }
}
