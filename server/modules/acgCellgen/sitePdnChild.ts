import {createHash, randomUUID} from 'node:crypto';
import path from 'node:path';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {CandidateQualificationRepository} from './candidateQualificationRepository.ts';
import {canonical} from './pairedReports.ts';

export type SitePdnBranch='reference'|'treatment';
export type SitePdnKind='fixture'|'measurement';
export type SitePdnRef={path:string;sha256:string};
export type SitePdnStepInput={source:SitePdnRef;closure:SitePdnRef[];inputs:Record<string,SitePdnRef>};

/** Internal worker API; input refs must come from the server-owned candidate resolver. */
export function reserveSitePdnChild(repos:Repositories,storage:StorageService,owner:string,qualification:string,token:string,fence:string,branch:SitePdnBranch,kind:SitePdnKind,input:SitePdnStepInput) {
 if(!['reference','treatment'].includes(branch)||!['fixture','measurement'].includes(kind))throw Error('Invalid site/PDN child identity');
 return repos.database.transaction(()=>{
  if(!new CandidateQualificationRepository(repos).active(owner,qualification,token,fence))throw Error('Qualification claim changed');
  const old=repos.database.sqlite.prepare('SELECT * FROM acg_qualification_site_pdn_children WHERE qualification_id=? AND branch=? AND kind=? AND claim_token=? AND claim_fence=?').get(qualification,branch,kind,token,fence) as {owner_id:string;claim_token:string;claim_fence:string;job_id:string;request_json:string}|undefined;
  if(old){if(old.owner_id!==owner||old.claim_token!==token||old.claim_fence!==fence)throw Error('Site/PDN child belongs to another qualification claim');const job=repos.jobs.get(old.job_id);if(!job||job.ownerId!==owner||job.moduleId!=='acg-site-pdn')throw Error('Site/PDN child job changed');const output=path.resolve(storage.root,job.workspaceRelativePath,'output','site-pdn');if(old.request_json!==canonical({schemaVersion:'acg.site-pdn-managed-step.v1',phase:kind,source:input.source,closure:input.closure,inputs:input.inputs,output}))throw Error('Site/PDN child input changed');return old.job_id;}
  const previous=repos.database.sqlite.prepare("SELECT j.status FROM acg_qualification_site_pdn_children c JOIN jobs j ON j.id=c.job_id WHERE c.qualification_id=? AND c.branch=? AND c.kind=?").all(qualification,branch,kind) as {status:string}[];
  if(previous.some(row=>['validating','queued','running'].includes(row.status)))throw Error('Previous SITE/PG child is still active');
  const id=randomUUID(),at=new Date().toISOString();
  const job=repos.jobs.createDraft(owner,'acg-site-pdn','run','acg-cellgen',{schemaVersion:'eda.input-manifest.v1',files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:at},id);
  const output=path.resolve(storage.root,job.workspaceRelativePath,'output','site-pdn');
  const request=canonical({schemaVersion:'acg.site-pdn-managed-step.v1',phase:kind,source:input.source,closure:input.closure,inputs:input.inputs,output});
  const sha=createHash('sha256').update(request).digest('hex');
  repos.database.sqlite.prepare('INSERT INTO acg_qualification_site_pdn_children(qualification_id,owner_id,branch,kind,job_id,claim_token,claim_fence,request_json,request_sha256,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)').run(qualification,owner,branch,kind,id,token,fence,request,sha,at);
  return id;
 });
}

/** Prepare and enqueue an already reserved, server-owned child under the same live claim. */
export async function enqueueSitePdnChild(repos:Repositories,storage:StorageService,registry:import('../../app/modules/registry.ts').ModuleRegistry,owner:string,qualification:string,token:string,fence:string,jobId:string):Promise<void>{
 const q=new CandidateQualificationRepository(repos);
 const row=repos.database.sqlite.prepare('SELECT owner_id,qualification_id,claim_token,claim_fence,request_json,request_sha256 FROM acg_qualification_site_pdn_children WHERE job_id=?').get(jobId) as {owner_id:string;qualification_id:string;claim_token:string;claim_fence:string;request_json:string;request_sha256:string}|undefined;
 if(!row||row.owner_id!==owner||row.qualification_id!==qualification||row.claim_token!==token||row.claim_fence!==fence||!q.active(owner,qualification,token,fence)||createHash('sha256').update(row.request_json).digest('hex')!==row.request_sha256)throw Error('Site/PDN child binding changed');
 const {prepareModuleJob,moduleConfigurationHash}=await import('../dtco/preparedModuleJob.ts');
 await prepareModuleJob(repos,storage,registry,jobId,[{relativePath:'site-pdn-request.json',role:'site-pdn-request',content:row.request_json,sha256:row.request_sha256}],{},moduleConfigurationHash(repos,'acg-site-pdn'),()=>q.active(owner,qualification,token,fence));
}
