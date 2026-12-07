import type {MissingScientificInputs} from '../../../shared/contracts/acgPairedIbex.ts';
import { hasStagedFinalPublication } from './stagedPublicationPresence.ts';
import { StagedJournal, STAGED_STEPS, type HashedRef, type SealCandidate, type StagedStep } from './stagedJournal.ts';

/** Only an admin-owned implementation may derive these inputs from the frozen pair plan.
 * Production intentionally has no implementation until the complete native and final gates are reviewed. */
export interface StagedRuntime {
 initialize(owner:string,run:string):Promise<{recipe:HashedRef;commonLockSha256:string;run:HashedRef}>;
 prepare(owner:string,run:string,stage:StagedStep):Promise<{intent:HashedRef;lease?:HashedRef}>;
 dispatch(owner:string,run:string,stage:StagedStep):Promise<void>;
 requestCancel(owner:string,run:string):Promise<void>;
 /** Must inspect actual owned OS process groups, not just a persisted Boolean. */
 verifyCleanup(owner:string,run:string,stage:StagedStep):Promise<HashedRef>;
 /** Must authenticate producer, predecessor, lease and parent-only verified seal. */
 verifyStage(owner:string,run:string,stage:StagedStep):Promise<SealCandidate>;
}

/** Pair-level dispatcher. A missing runtime cannot dispatch; unfinished attempts are never retried. */
export class StagedCoordinator {
 private busy=new Set<string>();
 private cursor={createdAt:"",id:""};
 constructor(readonly journal:StagedJournal,readonly runtime:StagedRuntime|null,readonly finalizer?:{finalize(owner:string,id:string):Promise<'published'|'unavailable'|'registry-unavailable'|MissingScientificInputs>}) {}
 async tickAll():Promise<void> {
  if(!this.runtime||!this.journal.ownsFence())return;
  const rows=this.journal.pair.repos.database.sqlite.prepare(`
   SELECT r.owner_id,r.id,e.created_at
   FROM acg_paired_staged_enrollments e JOIN acg_paired_ibex_runs r ON r.id=e.run_id
   LEFT JOIN acg_paired_staged_runs s ON s.run_id=e.run_id
   WHERE r.status IN ('queued','running')
     AND (s.run_id IS NULL OR s.state IN ('ready','attempted','cancel_pending','finalizing'))
     AND NOT EXISTS (SELECT 1 FROM acg_paired_staged_final_publications p WHERE p.run_id=r.id AND p.owner_id=r.owner_id)
   ORDER BY (e.created_at,r.id) <= (?,?), e.created_at,r.id LIMIT 8
  `).all(this.cursor.createdAt,this.cursor.id) as {owner_id:string;id:string;created_at:string}[];
  for(const row of rows){
   if(!this.journal.ownsFence())return;
   this.cursor={createdAt:row.created_at,id:row.id};
   try{await this.tick(row.owner_id,row.id);}catch{/* retain attempt until cleanup can be verified */}
  }
 }
 async tick(owner:string,id:string):Promise<void> {
  if(!this.runtime || this.busy.has(id) || !this.journal.ownsFence())return;
  this.busy.add(id);
  try {
   const pair=this.journal.pair.get(owner,id);
   if(!pair||hasStagedFinalPublication(this.journal.pair.repos,owner,id))return;
   let row=this.journal.get(owner,id);
   if(!row){
    if(!this.journal.pair.authorized(owner)||pair.cancel_requested||!['queued','running'].includes(String(pair.status)))return;
    const init=await this.runtime.initialize(owner,id);
    if(!this.journal.initialize(owner,id,init.recipe,init.commonLockSha256,init.run))return;
    row=this.journal.get(owner,id);
   }
   if(!row)return;
   if(row.state==='finalizing'){
    if(pair.cancel_requested||!this.journal.pair.authorized(owner))this.journal.requestCancel(owner,id);
    else if(this.journal.ownsFence() && this.finalizer){
     const outcome=await this.finalizer.finalize(owner,id);
     if(outcome!=='published')this.journal.recordWait(owner,id,'ppa',
      outcome==='registry-unavailable'?'final-registry-unavailable':'final-evidence-unavailable',typeof outcome==='object'?outcome.missingInputs:undefined);
    }
    return;
   }
   const stage=String(row.current_stage) as StagedStep;
   if(!STAGED_STEPS.includes(stage))throw new Error('Unknown persisted stage');
   const latest=this.journal.pair.get(owner,id);
   const cancelling=!!latest?.cancel_requested||latest?.status==='cancelled'||row.state==='cancel_pending'||!this.journal.pair.authorized(owner);
   if(cancelling){
    this.journal.requestCancel(owner,id);
    await this.runtime.requestCancel(owner,id);
    // A restart reconciles attempted work; it never starts a second attempt.
    if(this.journal.attempt(owner,id,stage)?.state==='attempted'){
     const cleanup=await this.runtime.verifyCleanup(owner,id,stage);
     this.journal.finish(owner,id,stage,cleanup,null);
    }
    return;
   }
   if(row.state==='attempted'){
    // Without authenticated cleanup this throws and leaves the run blocked.
    const cleanup=await this.runtime.verifyCleanup(owner,id,stage);
    let seal:SealCandidate|null=null;
    const p=this.journal.pair.get(owner,id);
    if(this.journal.ownsFence() && this.journal.pair.authorized(owner) && p && !p.cancel_requested && p.status!=='cancelled')
     try {seal=await this.runtime.verifyStage(owner,id,stage);} catch {/* cleanup is proven, stage failed */}
    this.journal.finish(owner,id,stage,cleanup,seal);
    return;
   }
   if(row.state!=='ready')return;
   const prepared=await this.runtime.prepare(owner,id,stage).catch(error=>{
    this.journal.recordWait(owner,id,stage,'prepare-failed');
    throw error;
   });
   if(!this.journal.begin(owner,id,stage,prepared.intent,prepared.lease??null))return;
   let signalTask:Promise<void>|null=null;
   const monitor=setInterval(()=>{
    const p=this.journal.pair.get(owner,id);
    if(!signalTask && (!this.journal.ownsFence() || !this.journal.pair.authorized(owner) || !p || !!p.cancel_requested || p.status==='cancelled')) {
     if(this.journal.ownsFence())this.journal.requestCancel(owner,id);
     signalTask=this.runtime!.requestCancel(owner,id).catch(()=>{});
    }
   },250);
   let dispatchError:unknown;let dispatchFailed=false;
   try { await this.runtime.dispatch(owner,id,stage); }
   catch(error){dispatchFailed=true;dispatchError=error;}
   try {
    clearInterval(monitor);if(signalTask)await signalTask;
    const current=this.journal.pair.get(owner,id);
    if(this.journal.ownsFence() && (!this.journal.pair.authorized(owner) || !current || !!current.cancel_requested || current.status==='cancelled'))this.journal.requestCancel(owner,id);
    // On failure/timeout only an actual verified cleanup can mark a terminal state.
    const cleanup=await this.runtime.verifyCleanup(owner,id,stage);
    let seal:SealCandidate|null=null;
    const afterCleanup=this.journal.pair.get(owner,id);
    if(this.journal.ownsFence() && this.journal.pair.authorized(owner) && afterCleanup && !afterCleanup.cancel_requested && afterCleanup.status!=='cancelled' && this.journal.get(owner,id)?.state!=='cancel_pending')
     try {seal=await this.runtime.verifyStage(owner,id,stage);} catch {/* failed diagnostic, not a verified stage */}
    this.journal.finish(owner,id,stage,cleanup,seal,dispatchFailed);
   } catch(cleanupError) {
    if(dispatchFailed)throw new AggregateError([dispatchError,cleanupError],`Dispatch failed: ${String(dispatchError)}; cleanup failed: ${String(cleanupError)}`);
    throw cleanupError;
   }
   if(dispatchFailed)throw dispatchError;
  } finally {this.busy.delete(id);}
 }
}
