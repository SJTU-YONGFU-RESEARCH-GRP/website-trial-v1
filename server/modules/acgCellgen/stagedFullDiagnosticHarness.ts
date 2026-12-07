import {performance} from 'node:perf_hooks';
import {STAGED_STEPS,type StagedJournal} from './stagedJournal.ts';
import type {StagedCoordinator} from './stagedCoordinator.ts';

/** Server-owned, isolated diagnostic only: twelve stages, one attempt each. */
export async function runStagedFullDiagnostic(journal:StagedJournal,coordinator:StagedCoordinator,owner:string,id:string){
 const start=performance.now();const totalMs=40340_000;let expired=false;
 let timer:ReturnType<typeof setTimeout>;
 const deadline=new Promise<never>((_,reject)=>{timer=setTimeout(()=>{
  expired=true;journal.requestCancel(owner,id);
  // A failed or still-running cancellation never establishes process cleanup.
  void coordinator.runtime?.requestCancel(owner,id).catch(()=>{});
  reject(new Error('Diagnostic harness deadline; cleanup remains unverified'));
 },totalMs);});
 const work=(async()=>{
  if(!journal.ownsFence()||!journal.enroll(owner,id))throw new Error('Diagnostic enrollment rejected');
  const stages:{stage:string;elapsedSeconds:number}[]=[];
  for(const expected of STAGED_STEPS){
   if(expired||!journal.ownsFence())throw new Error('Diagnostic authorization or fence lost');
   const before=journal.get(owner,id);
   if(before&&(before.current_stage!==expected||before.state!=='ready'))throw new Error('Diagnostic predecessor is not ready');
   const phase=performance.now();await coordinator.tick(owner,id);
   if(expired||!journal.ownsFence())throw new Error('Diagnostic authorization or fence lost');
   const attempt=journal.attempt(owner,id,expected);
   const row=journal.get(owner,id);
   const next=STAGED_STEPS[STAGED_STEPS.indexOf(expected)+1];
   if(attempt?.state!=='verified'||(next ? row?.state!=='ready'||row.current_stage!==next : row?.state!=='finalizing'))throw new Error('Diagnostic stage was not verified');
   stages.push({stage:expected,elapsedSeconds:(performance.now()-phase)/1000});
  }
  return {status:'TWELVE_STAGE_DIAGNOSTIC_ONLY',stages,elapsedSeconds:(performance.now()-start)/1000};
 })();
 try{return await Promise.race([work,deadline]);}finally{clearTimeout(timer!);}
}
