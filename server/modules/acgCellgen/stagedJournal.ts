import type {ScientificInput} from '../../../shared/contracts/acgPairedIbex.ts';
import { createHash } from 'node:crypto';
import { hasStagedFinalPublication } from './stagedPublicationPresence.ts';
import { constants, closeSync, fstatSync, fsyncSync, openSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import type { AcgPairedIbexRepository } from './pairedRepository.ts';

/** Exact order is shared with the staged producer; later stages remain unavailable. */
export const STAGED_STEPS = ['rtl-map','initial-placement','repair','floorplan','placement','cts','domain-pg','global-route','detail-route','fill-export','final-gds','ppa'] as const;
export type StagedStep = typeof STAGED_STEPS[number];
export type HashedRef = {path:string;sha256:string};
export type SealCandidate = HashedRef & {bytesBase64:string};
const digest = (s:string) => /^[a-f0-9]{64}$/.test(s);
const ref = (r:HashedRef) => !!r && typeof r.path==='string' && r.path.length>0 && digest(r.sha256);
const serial = (v:unknown) => JSON.stringify(v);
type Row = Record<string,unknown>;

/** Internal journal; no public method accepts these paths from HTTP callers. */
export class StagedJournal {
 constructor(readonly pair:AcgPairedIbexRepository,readonly ownsFence:()=>boolean) {}
 private get db(){return this.pair.repos.database;}
 private live(owner:string,id:string):boolean {
  const p=this.pair.get(owner,id);
  return this.ownsFence() && this.pair.authorized(owner) && !hasStagedFinalPublication(this.pair.repos,owner,id) && !!p && ['queued','running'].includes(String(p.status)) && !p.cancel_requested;
 }
 get(owner:string,id:string):Row|null {
  if(!this.pair.get(owner,id))return null;
  return this.db.sqlite.prepare('SELECT * FROM acg_paired_staged_runs WHERE run_id=?').get(id) as Row|undefined??null;
 }
 attempt(owner:string,id:string,stage:StagedStep):Row|null {
  if(!this.get(owner,id))return null;
  return this.db.sqlite.prepare('SELECT * FROM acg_paired_staged_attempts WHERE run_id=? AND stage=?').get(id,stage) as Row|undefined??null;
 }
 /** Server-owned admission reserves the pair before any asynchronous initializer effect. */
 enroll(owner:string,id:string):boolean {
  return this.db.transaction(()=>{
   if(!this.live(owner,id))return false;
   if(this.db.sqlite.prepare('SELECT 1 FROM acg_paired_staged_enrollments WHERE run_id=?').get(id))return true;
   if(this.pair.branches(owner,id).some(b=>b.status!=='pending'||b.job_id))return false;
   const now=new Date().toISOString();
   const manifest={schemaVersion:'eda.input-manifest.v1' as const,files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:now};
   const job=this.pair.repos.jobs.createDraft(owner,'acg-paired-ibex','staged-controller','acg-cellgen',manifest);
   const plan={schemaVersion:'eda.job-plan.v1',capabilityVersion:'staged-controller.v1',steps:[],sweep:null,warnings:[]};
   this.db.sqlite.prepare("UPDATE jobs SET status='ready',capability_version=?,plan_json=?,updated_at=? WHERE id=? AND status='draft'").run('staged-controller.v1',JSON.stringify(plan),now,job.id);
   this.db.sqlite.prepare('INSERT INTO acg_paired_staged_enrollments(run_id,controller_job_id,created_at) VALUES(?,?,?)').run(id,job.id,now);
   return true;
  });
 }
 /** Called only after the server-owned runtime has verified its recipe and immutable run. */
 initialize(owner:string,id:string,recipe:HashedRef,lock:string,run:HashedRef):boolean {
  if(!ref(recipe)||!ref(run)||!digest(lock))throw new Error('Invalid staged identity');
  return this.db.transaction(()=>{
   if(!this.live(owner,id))return false;
   const old=this.get(owner,id);
   if(!old && this.pair.branches(owner,id).some(b=>b.status!=='pending'||b.job_id))throw new Error('Paired branch already claimed');
   if(old){if(old.recipe_json!==serial(recipe)||old.run_ref_json!==serial(run)||old.common_lock_sha256!==lock)throw new Error('Staged identity conflict');return true;}
   const now=new Date().toISOString();
   this.db.sqlite.prepare("INSERT INTO acg_paired_staged_runs VALUES(?,?,?,?,?,'ready',?,?)").run(id,serial(recipe),lock,serial(run),STAGED_STEPS[0],now,now);
   return true;
  });
 }
 recordWait(owner:string,id:string,stage:StagedStep,outcome:"prepare-failed"|"final-evidence-unavailable"|"final-registry-unavailable",missingInputs?:ScientificInput[]):void {
  this.db.transaction(()=>{
   const row=this.get(owner,id);
   const expectedState=outcome==='prepare-failed'?'ready':'finalizing';
   if(!this.live(owner,id)||row?.state!==expectedState||row.current_stage!==stage)return;
   const entry=this.db.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get(id) as {controller_job_id:string}|undefined;
   if(!entry)return;
   const jobId=entry.controller_job_id;
   const recorded=this.db.sqlite.prepare(`
    SELECT json_extract(payload_json,'$.outcome') AS outcome,json_extract(payload_json,'$.missingInputs') AS missing FROM job_events
    WHERE job_id=? AND json_extract(payload_json,'$.stage')=? AND json_extract(payload_json,'$.outcome') IS NOT NULL
    ORDER BY id DESC LIMIT 1
   `).get(jobId,stage) as {outcome:string;missing:string|null}|undefined;
   if(recorded?.outcome!==outcome||recorded.missing!==(missingInputs?JSON.stringify(missingInputs):null))this.pair.repos.jobs.appendEvent(jobId,null,'warning','system',outcome==='prepare-failed'?'Could not prepare '+stage:outcome==='final-registry-unavailable'?'Final verification registry unavailable':'Waiting for verified paired final results',
    {stage,runId:id,outcome,...(missingInputs?{missingInputs}:{})});
  });
 }
 /** Durable attempted marker is committed before any process starts. There is no retry. */
 begin(owner:string,id:string,stage:StagedStep,intent:HashedRef,lease:HashedRef|null=null):boolean {
  if(!ref(intent)||(lease!==null&&!ref(lease)))throw new Error('Invalid staged intent or lease');
  return this.db.transaction(()=>{
   const row=this.get(owner,id);
   if(!this.live(owner,id)||!row||row.state!=='ready'||row.current_stage!==stage||this.attempt(owner,id,stage))return false;
   const entry=this.db.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get(id) as {controller_job_id:string}|undefined;
   if(entry){const job=this.pair.repos.jobs.get(entry.controller_job_id);if(job?.status==='ready'){this.pair.repos.jobs.start(job.id);this.pair.repos.jobs.transition(job.id,'running');}else if(job?.status!=='running')throw new Error('Controller job is not runnable');}
   this.db.sqlite.prepare("UPDATE acg_paired_ibex_runs SET status='running' WHERE id=? AND status='queued'").run(id);
   const now=new Date().toISOString();
   this.db.sqlite.prepare("INSERT INTO acg_paired_staged_attempts VALUES(?,?,?,?, 'attempted',NULL,NULL,?,?)").run(id,stage,serial(intent),lease===null?null:serial(lease),now,now);
   this.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='attempted',updated_at=? WHERE run_id=?").run(now,id);
   if(entry)this.pair.repos.jobs.appendEvent(entry.controller_job_id,null,'info','system','Starting '+stage,{stage,runId:id,outcome:'started'});
   return true;
  });
 }
 /** A verified cleanup is mandatory even when a controller reports failure or cancellation. */
 finish(owner:string,id:string,stage:StagedStep,cleanup:HashedRef,candidate:SealCandidate|null,dispatchFailed=false):boolean {
  if(!ref(cleanup))throw new Error('Invalid verified evidence');
  return this.db.transaction(()=>{
   const row=this.get(owner,id),attempt=this.attempt(owner,id,stage),p=this.pair.get(owner,id);
   if(!this.ownsFence()||hasStagedFinalPublication(this.pair.repos,owner,id)||!row||!attempt||attempt.state!=='attempted'||row.current_stage!==stage||!p)return false;
   const cancelled=!!p.cancel_requested || p.status==='cancelled'||row.state==='cancel_pending'||!this.pair.authorized(owner);
   // Revocation must never publish a verified stage or advance the run.
   const success=!cancelled&&this.live(owner,id)&&candidate!==null;
   let seal:HashedRef|null=null;
   if(success) {
    const bytes=Buffer.from(candidate!.bytesBase64,'base64');
    if(bytes.length>1048576 || bytes.toString('base64')!==candidate!.bytesBase64 || createHash('sha256').update(bytes).digest('hex')!==candidate!.sha256)throw new Error('Invalid seal bytes');
    const run=JSON.parse(String(row.run_ref_json)) as HashedRef;
    const parent=path.join(path.dirname(run.path),`${String(STAGED_STEPS.indexOf(stage)).padStart(2,'0')}-${stage}`);
    const target=path.join(parent,'verified.json');
    if(!ref(run)||!ref(candidate!)||candidate!.path!==target||realpathSync(parent)!==parent)throw new Error('Invalid seal location');
    let fd:number|undefined;
    try {
     try {fd=openSync(target,constants.O_WRONLY|constants.O_CREAT|constants.O_EXCL|constants.O_NOFOLLOW,0o600);writeFileSync(fd,bytes);fsyncSync(fd);}
     catch(error) {
      if((error as NodeJS.ErrnoException).code!=='EEXIST')throw error;
      const existing=openSync(target,constants.O_RDONLY|constants.O_NOFOLLOW);
      try {const stat=fstatSync(existing);if(!stat.isFile()||stat.size!==bytes.length||!readFileSync(existing).equals(bytes))throw new Error('Existing seal differs');} finally {closeSync(existing);}
     }
    } finally {if(fd!==undefined)closeSync(fd);}
    const dir=openSync(parent,constants.O_RDONLY|constants.O_DIRECTORY|constants.O_NOFOLLOW);try {fsyncSync(dir);} finally {closeSync(dir);}
    seal={path:target,sha256:candidate!.sha256};
   }
   const terminal=cancelled?'cancelled_clean':success?'verified':'failed_clean';
   const index=STAGED_STEPS.indexOf(stage),next=STAGED_STEPS[index+1];
   const now=new Date().toISOString();
   this.db.sqlite.prepare('UPDATE acg_paired_staged_attempts SET state=?,seal_json=?,cleanup_json=?,updated_at=? WHERE run_id=? AND stage=? AND state=\'attempted\'').run(terminal,success?serial(seal):null,serial(cleanup),now,id,stage);
   this.db.sqlite.prepare('UPDATE acg_paired_staged_runs SET state=?,current_stage=?,updated_at=? WHERE run_id=?').run(cancelled?'cancelled_clean':success?(next?'ready':'finalizing'):'blocked',success&&next?next:stage,now,id);
   const entry=this.db.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get(id) as {controller_job_id:string}|undefined;
   if(entry){
    const jobs=this.pair.repos.jobs;
    const message=cancelled?'Cancelled after process cleanup':success?'Checkpoint verified':
      dispatchFailed?'Native dispatch failed and the stage output could not be verified':'Stage output could not be verified';
    jobs.appendEvent(entry.controller_job_id,null,success?'success':cancelled?'warning':'error','system',
      stage+' · '+message,{runId:id,stage,status:terminal,outcome:success?'verified':cancelled?'cancelled':dispatchFailed?'dispatch-failed':'verification-failed',...(seal?{checkpointSha256:seal.sha256}:{})});
    if(!success&&jobs.get(entry.controller_job_id)?.status==='running')jobs.transition(entry.controller_job_id,cancelled?'cancelled':'failed');
   }
   if(!cancelled&&!success){
    this.db.sqlite.prepare("UPDATE acg_paired_ibex_runs SET status='failed',finished_at=? WHERE id=? AND owner_id=?").run(now,id,owner);
    this.db.sqlite.prepare("UPDATE acg_paired_ibex_branches SET status='failed',finished_at=? WHERE run_id=? AND status IN ('pending','preparing')").run(now,id);
   }
   if(cancelled){
    this.db.sqlite.prepare("UPDATE acg_paired_ibex_runs SET status='cancelled',cancel_requested=1,finished_at=? WHERE id=? AND owner_id=?").run(now,id,owner);
    this.db.sqlite.prepare("UPDATE acg_paired_ibex_branches SET status='cancelled',finished_at=? WHERE run_id=? AND status IN ('pending','preparing')").run(now,id);
   }
   return true;
  });
 }
 requestCancel(owner:string,id:string):void {
  this.db.transaction(()=>{
   const row=this.get(owner,id);if(!row||!this.ownsFence()||hasStagedFinalPublication(this.pair.repos,owner,id))return;
   if(row.state==='attempted')this.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='cancel_pending',updated_at=? WHERE run_id=?").run(new Date().toISOString(),id);
   else if(row.state==='ready'||row.state==='finalizing'){
    const now=new Date().toISOString();
    const entry=this.db.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get(id) as {controller_job_id:string}|undefined;const job=entry&&this.pair.repos.jobs.get(entry.controller_job_id);if(job?.status==='ready'){this.pair.repos.jobs.start(job.id);this.pair.repos.jobs.transition(job.id,'cancelled');}else if(job?.status==='running')this.pair.repos.jobs.transition(job.id,'cancelled');
    this.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='cancelled_clean',updated_at=? WHERE run_id=?").run(now,id);
    this.db.sqlite.prepare("UPDATE acg_paired_ibex_runs SET status='cancelled',cancel_requested=1,finished_at=? WHERE id=? AND owner_id=?").run(now,id,owner);
    this.db.sqlite.prepare("UPDATE acg_paired_ibex_branches SET status='cancelled',finished_at=? WHERE run_id=? AND status IN ('pending','preparing')").run(now,id);
   }
  });
 }
}
