import {createHash,randomUUID} from 'node:crypto';
import type {Repositories} from '../../app/db/repositories.ts';
import type {AcgCandidatePreparation,AcgCandidateRequest,AcgCandidateStatus} from '../../../shared/contracts/acgCandidates.ts';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import type {CandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
import {canonical} from './pairedReports.ts';
export interface CandidateSnapshot {config:AcgPairFile;selection:CandidateWorkflowInputs;retryOf:string|null;}
export type CandidateRow={id:string;owner_id:string;request_json:string;snapshot_json:string;snapshot_sha256:string;status:AcgCandidateStatus;phase:string;cancel_requested:number;claim_token:string|null;claim_fence:string|null;issues_json:string;result_json:string|null;created_at:string;updated_at:string};
export function candidateAuthorized(repos:Repositories,owner:string):boolean {const u=repos.users.get(owner);return !!u?.enabled&&!u.deletedAt&&u.allowedModules.includes('acg')&&u.allowedModules.includes('dtco');}
export function candidateRequest(value:unknown):AcgCandidateRequest {
 if(!value||typeof value!=='object'||Array.isArray(value))throw Error('Invalid candidate request');
 const v=value as Record<string,unknown>;
 if(Object.keys(v).sort().join(',')!=='idempotencyKey,templateId,workflowIds'||typeof v.templateId!=='string'||!/^[A-Za-z0-9_-]{1,64}$/.test(v.templateId)||typeof v.idempotencyKey!=='string'||!/^[A-Za-z0-9_-]{16,128}$/.test(v.idempotencyKey)||!Array.isArray(v.workflowIds)||!v.workflowIds.length||v.workflowIds.length>64||v.workflowIds.some(id=>typeof id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(id))||new Set(v.workflowIds).size!==v.workflowIds.length)throw Error('Invalid candidate request');
 return {templateId:v.templateId,idempotencyKey:v.idempotencyKey,workflowIds:[...v.workflowIds].sort() as string[]};
}
export class CandidateRepository {
 constructor(readonly repos:Repositories){}
 get(owner:string,id:string):CandidateRow|null{return (this.repos.database.sqlite.prepare('SELECT * FROM acg_candidate_preparations WHERE id=? AND owner_id=?').get(id,owner) as CandidateRow|undefined)??null;}
 list(owner:string):CandidateRow[]{return this.repos.database.sqlite.prepare('SELECT * FROM acg_candidate_preparations WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT 100').all(owner) as CandidateRow[];}
 existing(owner:string,request:AcgCandidateRequest,retryOf:string|null):CandidateRow|null {
  const row=this.repos.database.sqlite.prepare('SELECT * FROM acg_candidate_preparations WHERE owner_id=? AND request_key=?').get(owner,request.idempotencyKey) as CandidateRow|undefined;
  if(row&&(row.request_json!==canonical(request)||JSON.parse(row.snapshot_json).retryOf!==retryOf))throw Error('Candidate idempotency conflict');return row??null;
 }
 reserve(owner:string,request:AcgCandidateRequest,snapshot:CandidateSnapshot):CandidateRow {
  return this.repos.database.transaction(()=>{if(!candidateAuthorized(this.repos,owner))throw Error('Candidate authorization required');const old=this.existing(owner,request,snapshot.retryOf);if(old)return old;
   const id=randomUUID(),at=new Date().toISOString(),s=canonical(snapshot),h=createHash('sha256').update(s).digest('hex');
   this.repos.database.sqlite.prepare("INSERT INTO acg_candidate_preparations(id,owner_id,request_key,request_json,snapshot_json,snapshot_sha256,status,created_at,updated_at) VALUES(?,?,?,?,?,?,'queued',?,?)").run(id,owner,request.idempotencyKey,canonical(request),s,h,at,at);return this.get(owner,id)!;
  });
 }
 fence(token:string):boolean{return this.repos.database.sqlite.prepare('SELECT token FROM worker_fence_generation WHERE id=1').get()?.token===token;}
 recover(fence:string):void {
  this.repos.database.transaction(()=>{if(!this.fence(fence))throw Error('Candidate worker fence lost');
   this.repos.database.sqlite.prepare("UPDATE acg_candidate_preparations SET status='queued',phase='recovered',claim_token=NULL,claim_fence=NULL,updated_at=? WHERE status='preparing' AND (claim_fence IS NULL OR claim_fence<>?)").run(new Date().toISOString(),fence);
  });
 }
 claim(owner:string,id:string,fence:string):string|null {
  return this.repos.database.transaction(()=>{if(!this.fence(fence)||!candidateAuthorized(this.repos,owner))return null;const token=randomUUID();
   const r=this.repos.database.sqlite.prepare("UPDATE acg_candidate_preparations SET status='preparing',phase='validating-inputs',claim_token=?,claim_fence=?,updated_at=? WHERE id=? AND owner_id=? AND status='queued' AND cancel_requested=0").run(token,fence,new Date().toISOString(),id,owner);return r.changes?token:null;
  });
 }
 active(owner:string,id:string,token:string,fence:string):boolean {const r=this.get(owner,id);return this.fence(fence)&&candidateAuthorized(this.repos,owner)&&r?.status==='preparing'&&!r.cancel_requested&&r.claim_token===token&&r.claim_fence===fence;}
 phase(owner:string,id:string,token:string,fence:string,phase:string):void {if(this.active(owner,id,token,fence))this.repos.database.sqlite.prepare('UPDATE acg_candidate_preparations SET phase=?,updated_at=? WHERE id=? AND claim_token=?').run(phase,new Date().toISOString(),id,token);}
 finish(owner:string,id:string,token:string,fence:string,status:'constructed'|'pending'|'failed',issues:AcgCandidatePreparation['issues'],result:unknown=null):boolean {
  return this.repos.database.transaction(()=>{if(!this.active(owner,id,token,fence))return false;
   this.repos.database.sqlite.prepare('UPDATE acg_candidate_preparations SET status=?,phase=?,issues_json=?,result_json=?,updated_at=? WHERE id=? AND claim_token=?').run(status,status,JSON.stringify(issues),result?JSON.stringify(result):null,new Date().toISOString(),id,token);return true;
  });
 }
 cancel(owner:string,id:string):void {this.repos.database.sqlite.prepare("UPDATE acg_candidate_preparations SET status='cancelled',phase='cancelled',cancel_requested=1,updated_at=? WHERE id=? AND owner_id=? AND status IN ('queued','preparing','pending')").run(new Date().toISOString(),id,owner);}
 view(row:CandidateRow):AcgCandidatePreparation {
  const r=JSON.parse(row.request_json) as AcgCandidateRequest,s=JSON.parse(row.snapshot_json) as CandidateSnapshot,out=row.result_json?JSON.parse(row.result_json):null;
  return {id:row.id,retryOf:s.retryOf,templateId:r.templateId,workflowIds:r.workflowIds,status:row.status,cancelRequested:!!row.cancel_requested,eligibleForFlow:false,qualification:'NOT_EVALUATED',unappliedControls:s.selection.unappliedControls??[],phase:row.phase,issues:JSON.parse(row.issues_json),result:out?{manifestSha256:out.manifest.sha256,stagedPlanSha256:out.stagedPlan.sha256,qualificationPlanSha256:out.qualificationPlan.sha256}:null,createdAt:row.created_at,updatedAt:row.updated_at};
 }
}
