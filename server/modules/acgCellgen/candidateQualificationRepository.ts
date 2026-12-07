import {randomUUID} from 'node:crypto';
import type {Repositories} from '../../app/db/repositories.ts';
import type {AcgCandidateQualification,AcgCandidateQualificationCheck,AcgSitePdnJob} from '../../../shared/contracts/acgCandidates.ts';
import {CandidateRepository,candidateAuthorized} from './candidateRepository.ts';
export type QualificationRow={id:string;candidate_id:string;owner_id:string;request_key:string;status:AcgCandidateQualification['status'];claim_token:string|null;claim_fence:string|null;checks_json:string;result_json:string|null;created_at:string;updated_at:string};
export class CandidateQualificationRepository {
 constructor(readonly repos:Repositories){}
 get(owner:string,id:string):QualificationRow|null{return this.repos.database.sqlite.prepare('SELECT * FROM acg_candidate_qualification WHERE id=? AND owner_id=?').get(id,owner) as QualificationRow??null;}
 latest(owner:string,candidate:string):QualificationRow|null {
  return this.repos.database.sqlite.prepare('SELECT * FROM acg_candidate_qualification WHERE candidate_id=? AND owner_id=? ORDER BY created_at DESC,id DESC LIMIT 1').get(candidate,owner) as QualificationRow??null;
 }
 list(owner:string,candidate:string):QualificationRow[]{return this.repos.database.sqlite.prepare('SELECT * FROM acg_candidate_qualification WHERE candidate_id=? AND owner_id=? ORDER BY created_at DESC,id DESC LIMIT 100').all(candidate,owner) as QualificationRow[];}
 reserve(owner:string,candidate:string,key:string):QualificationRow {
  if(!/^[A-Za-z0-9_-]{1,128}$/.test(key))throw Error('Invalid qualification request key');
  return this.repos.database.transaction(()=>{const c=new CandidateRepository(this.repos).get(owner,candidate);if(!candidateAuthorized(this.repos,owner)||c?.status!=='constructed')throw Error('Constructed owner candidate required');
   const old=this.repos.database.sqlite.prepare('SELECT * FROM acg_candidate_qualification WHERE candidate_id=? AND request_key=?').get(candidate,key) as QualificationRow|undefined;if(old)return old;
   const id=randomUUID(),at=new Date().toISOString();this.repos.database.sqlite.prepare("INSERT INTO acg_candidate_qualification(id,candidate_id,owner_id,request_key,status,created_at,updated_at) VALUES(?,?,?,?,'queued',?,?)").run(id,candidate,owner,key,at,at);return this.get(owner,id)!;
  });
 }
 recover(fence:string):void {if(!new CandidateRepository(this.repos).fence(fence))throw Error('Worker fence lost');this.repos.database.sqlite.prepare("UPDATE acg_candidate_qualification SET status='queued',claim_token=NULL,claim_fence=NULL WHERE status='checking' AND (claim_fence IS NULL OR claim_fence<>?)").run(fence);}
 claim(row:QualificationRow,fence:string):string|null{return this.repos.database.transaction(()=>{if(!new CandidateRepository(this.repos).fence(fence)||!candidateAuthorized(this.repos,row.owner_id))return null;const token=randomUUID(),r=this.repos.database.sqlite.prepare("UPDATE acg_candidate_qualification SET status='checking',claim_token=?,claim_fence=?,updated_at=? WHERE id=? AND status='queued'").run(token,fence,new Date().toISOString(),row.id);return r.changes?token:null;});}
 active(owner:string,id:string,token:string,fence:string):boolean {const r=this.get(owner,id);return new CandidateRepository(this.repos).fence(fence)&&candidateAuthorized(this.repos,owner)&&r?.status==='checking'&&r.claim_token===token&&r.claim_fence===fence;}
 finish(owner:string,id:string,token:string,fence:string,status:'checked'|'failed',checks:AcgCandidateQualificationCheck[],result:unknown):boolean {
  return this.repos.database.transaction(()=>{if(!this.active(owner,id,token,fence))return false;this.repos.database.sqlite.prepare('UPDATE acg_candidate_qualification SET status=?,checks_json=?,result_json=?,updated_at=? WHERE id=? AND claim_token=?').run(status,JSON.stringify(checks),result?JSON.stringify(result):null,new Date().toISOString(),id,token);return true;});
 }
 cancel(owner:string,id:string):void {this.repos.database.sqlite.prepare("UPDATE acg_candidate_qualification SET status='cancelled',updated_at=? WHERE id=? AND owner_id=? AND status IN ('queued','checking')").run(new Date().toISOString(),id,owner);}
 view(r:QualificationRow):AcgCandidateQualification {
  const sitePdnJobs=this.repos.database.sqlite.prepare(`
   SELECT c.branch,c.kind,c.job_id AS jobId,j.status
   FROM acg_qualification_site_pdn_children c
   JOIN jobs j ON j.id=c.job_id AND j.owner_id=c.owner_id AND j.module_id='acg-site-pdn'
   WHERE c.qualification_id=? AND c.owner_id=? AND c.claim_token=? AND c.claim_fence=?
   ORDER BY c.branch,c.kind
  `).all(r.id,r.owner_id,r.claim_token,r.claim_fence) as AcgSitePdnJob[];
  const checks=JSON.parse(r.checks_json) as AcgCandidateQualificationCheck[];return {id:r.id,candidateId:r.candidate_id,status:r.status,available:r.status==='checked'&&checks.length===8&&new Set(checks.map(c=>c.branch+':'+c.capability)).size===8&&['reference','treatment'].every(b=>['selectedInterface','geometryPhysical','measuredCharacterization','sitePdn'].every(k=>checks.some(c=>c.branch===b&&c.capability===k&&c.status==='pass'))),eligibleForFlow:false,checks,sitePdnJobs,createdAt:r.created_at,updatedAt:r.updated_at};}
}
