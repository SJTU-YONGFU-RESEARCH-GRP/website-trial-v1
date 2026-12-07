import { hasStagedFinalPublication } from './stagedPublicationPresence.ts';
import {validatePairedLock,canonical} from './pairedReports.ts';
import type {ResearchVerificationContext} from './researchAdmission.ts';
import { PAIRED_ARTIFACT_MAX_BYTES } from './pairedArtifactLimits.ts';
import {pairedOperatingMode} from './pairedOperatingMode.ts';
import {createHash,randomUUID} from 'node:crypto';
import fs from 'node:fs/promises';
import {constants,openSync,closeSync,fstatSync,readSync,realpathSync} from 'node:fs';
import path from 'node:path';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {DtcoPipelineArtifactRef} from '../../../shared/contracts/dtcoPipeline.ts';
import type {AcgPairFile, AcgPairedIbexPlan} from '../../../shared/contracts/acgPairedIbex.ts';
import {pairedIbexAvailability,loadPairedIbexPlan} from './pairedPlan.ts';
import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {CandidateQualificationRepository} from './candidateQualificationRepository.ts';
import {resolveQualifiedCandidate} from './candidateQualification.ts';

// Synchronous final fence: no event-loop yield between the last identity checks and reservation.
// This detects changed bytes; it does not prevent another process mutating files after the fence.
function verifyReservationRef(ref:AcgPairFile):void {
 if(!ref||typeof ref.path!=='string'||!path.isAbsolute(ref.path)||realpathSync(ref.path)!==ref.path||!/^[a-f0-9]{64}$/.test(ref.sha256))throw Error('Invalid reservation reference');
 const fd=openSync(ref.path,constants.O_RDONLY|constants.O_NOFOLLOW);
 try{
  const a=fstatSync(fd);if(!a.isFile()||a.size<=0||a.size>64*1024*1024)throw Error('Invalid reservation asset size');
  const hash=createHash('sha256'),buffer=Buffer.allocUnsafe(64*1024);let offset=0,n:number;
  while((n=readSync(fd,buffer,0,buffer.length,offset))>0){offset+=n;if(offset>a.size)throw Error('Reservation asset changed');hash.update(buffer.subarray(0,n));}
  const b=fstatSync(fd);if(offset!==a.size||a.size!==b.size||a.mtimeMs!==b.mtimeMs||a.ctimeMs!==b.ctimeMs||hash.digest('hex')!==ref.sha256)throw Error('Reservation asset changed');
 }finally{closeSync(fd);}
}
type Row=Record<string,unknown>;
/** Cross-check retained native evidence against the one immutable pair plan. */
export function validatePairedNativeEvidence(plan:AcgPairedIbexPlan,planSha256:string,branch:'reference'|'treatment',metrics:Record<string,unknown>,route:Record<string,unknown>,evidence:Record<string,unknown>,artifactHashes:Record<string,string>,scoped?:{readback:Row;policy:Row}):void {
 const locked=plan.branches?.[branch],outputs=evidence.artifacts as Record<string,{sha256?:unknown}>|undefined;
 if(!locked || !plan.common?.gds || !plan.common?.sdc)throw new Error('Invalid frozen paired plan');
 if(route.detailedroute__route__drc_errors!==0 || metrics.routerDrcCount!==0)throw new Error('Paired detailed-router DRC evidence is not zero');
 if(evidence.schemaVersion!=='acg.paired-ibex.provenance.v1' || evidence.planSha256!==planSha256 || evidence.branch!==branch || evidence.selectedLibertySha256!==locked.liberty.sha256 || evidence.selectedLefSha256!==locked.lef.sha256 || evidence.commonGdsSha256!==plan.common.gds.sha256 || evidence.renderedSDCsha256!==plan.common.sdc.sha256)throw new Error('Paired provenance differs from frozen plan');
 pairedOperatingMode(plan,evidence,artifactHashes,scoped);
 for(const role of ['gds','def','spef','sta','route-drc-metrics'])if(!artifactHashes[role] || outputs?.[role]?.sha256!==artifactHashes[role])throw new Error('Paired provenance artifact hash differs: '+role);
}

/** Internal durable journal. Only reserve can create runs, and its real admission currently denies all. */
export class AcgPairedIbexRepository {
 constructor(readonly repos:Repositories,readonly storage:StorageService){}
 authorized(owner:string):boolean{const user=this.repos.users.get(owner);return !!user?.enabled && !user.deletedAt && user.allowedModules.includes('acg') && user.allowedModules.includes('dtco');}
 get(owner:string,id:string):Row|null{return this.repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_runs WHERE owner_id=? AND id=?').get(owner,id) as Row|undefined??null;}
 branches(owner:string,id:string):Row[]{if(!this.get(owner,id))return [];return this.repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_branches WHERE run_id=? ORDER BY kind').all(id) as Row[];}
 findRequest(owner:string,key:string):Row|null{return this.repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_runs WHERE owner_id=? AND request_key=?').get(owner,key) as Row|undefined??null;}
 async reserve(owner:string,key:string,ref:AcgPairFile,research?:ResearchVerificationContext):Promise<string>{
  if(!/^[A-Za-z0-9_-]{16,128}$/.test(key))throw new Error('Invalid paired request key');
  if(!this.authorized(owner))throw new Error('Paired run authorization required');
  const previous=this.findRequest(owner,key);if(previous){if(previous.plan_sha256!==ref.sha256)throw new Error('Paired request key conflict');return String(previous.id);}
  const availability=await pairedIbexAvailability(ref,research);
  if(!availability.available)throw new Error('Paired Ibex unavailable: '+availability.reasons.join('; '));
  // This code remains unreachable until the real candidate-bound qualifier is implemented.
  const plan=await loadPairedIbexPlan(ref),json=JSON.stringify(plan);
  return this.repos.database.transaction(()=>{
   const user=this.repos.users.get(owner);if(!user?.enabled||user.deletedAt||!user.allowedModules.includes('acg')||!user.allowedModules.includes('dtco'))throw new Error('Paired run authorization required');
   const old=this.repos.database.sqlite.prepare('SELECT id,plan_sha256 FROM acg_paired_ibex_runs WHERE owner_id=? AND request_key=?').get(owner,key) as Row|undefined;
   if(old){if(old.plan_sha256!==ref.sha256)throw new Error('Paired request key conflict');return String(old.id);}
   const id=randomUUID(),now=new Date().toISOString();
   this.repos.database.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run(id,owner,key,ref.sha256,json,now);
   const insert=this.repos.database.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES(?,?,?,'pending',?)");for(const kind of ['reference','treatment'])insert.run(randomUUID(),id,kind,now);return id;
  });
 }
 /** Qualification is checked before the transaction; reservation and enrollment commit atomically. */
 async reserveStaged(owner:string,key:string,planRef:AcgPairFile,configRef:AcgPairFile,research:ResearchVerificationContext):Promise<string>{
  if(!/^[A-Za-z0-9_-]{16,128}$/.test(key)||!this.authorized(owner))throw Error('Paired run authorization required');
  const previous=this.findRequest(owner,key);if(previous){if(previous.plan_sha256!==planRef.sha256)throw Error('Paired request key conflict');return String(previous.id);}
  const plan=await loadStagedSubmissionPlan(planRef),availability=await pairedIbexAvailability(plan.qualificationPlan,research);
  if(!availability.available)throw Error('Paired Ibex unavailable: '+availability.reasons.join('; '));
  const config=JSON.parse((await verifiedFile(configRef)).toString('utf8')) as Record<string,unknown>;
  if(config.schemaVersion!=='acg.staged-worker-config.v2'||canonical(config.submissionPlan)!==canonical(planRef)||canonical(config.inputs)!==canonical(plan.inputs))throw Error('Staged worker plan binding mismatch');
  for(const ref of [planRef,configRef,plan.qualificationPlan,research.admission,research.python,research.verifier,...(research.physicalRegistry?[research.physicalRegistry]:[]),...(research.characterizationRegistry?[research.characterizationRegistry]:[]),...(research.geometryRegistry?[research.geometryRegistry]:[]),...(research.sitePdnRegistries?Object.values(research.sitePdnRegistries):[]),...(research.sitePdnSources?Object.values(research.sitePdnSources):[])])verifyReservationRef(ref);
  return this.repos.database.transaction(()=>{
   if(!this.authorized(owner))throw Error('Paired run authorization required');
   const old=this.findRequest(owner,key);if(old){if(old.plan_sha256!==planRef.sha256)throw Error('Paired request key conflict');return String(old.id);}
   const id=randomUUID(),now=new Date().toISOString();
   this.repos.database.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run(id,owner,key,planRef.sha256,JSON.stringify(plan),now);
   const insert=this.repos.database.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES(?,?,?,'pending',?)");for(const kind of ['reference','treatment'])insert.run(randomUUID(),id,kind,now);
   const manifest={schemaVersion:'eda.input-manifest.v1' as const,files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:now};
   const job=this.repos.jobs.createDraft(owner,'acg-paired-ibex','staged-controller','acg-cellgen',manifest);
   const jobPlan={schemaVersion:'eda.job-plan.v1',capabilityVersion:'staged-controller.v1',steps:[],sweep:null,warnings:[]};
   this.repos.database.sqlite.prepare("UPDATE jobs SET status='ready',capability_version=?,plan_json=?,updated_at=? WHERE id=? AND status='draft'").run('staged-controller.v1',JSON.stringify(jobPlan),now,job.id);
   this.repos.database.sqlite.prepare('INSERT INTO acg_paired_staged_enrollments(run_id,controller_job_id,created_at) VALUES(?,?,?)').run(id,job.id,now);
   this.repos.database.sqlite.prepare("INSERT INTO acg_paired_staged_bindings VALUES(?,?,?,?, 'staged-v1')").run(id,planRef.sha256,configRef.path,configRef.sha256);
   return id;
  });
 }
 /** Resolve only an owner-scoped server catalog identity; no client file paths are accepted. */
 async reserveCandidateStaged(owner:string,key:string,candidateId:string,configRef:AcgPairFile):Promise<string>{
  if(!/^[A-Za-z0-9_-]{16,128}$/.test(key)||!this.authorized(owner)||typeof candidateId!=='string'||!candidateId)throw Error('Paired run authorization required');
  const previous=this.findRequest(owner,key);
  if(previous){const bound=this.repos.database.sqlite.prepare('SELECT candidate_id FROM acg_paired_staged_candidate_bindings WHERE run_id=?').get(String(previous.id)) as {candidate_id:string}|undefined;if(bound?.candidate_id!==candidateId)throw Error('Paired request key conflict');return String(previous.id);}
  const candidate=await resolveQualifiedCandidate(this.repos,owner,candidateId);
  if(!candidate.available)throw Error('Candidate qualification unavailable');
  const qualifiedRow=this.repos.database.sqlite.prepare('SELECT * FROM acg_candidate_qualification WHERE id=? AND owner_id=? AND candidate_id=?').get(candidate.qualificationId,owner,candidateId) as Row|undefined;
  if(!qualifiedRow||qualifiedRow.status!=='checked')throw Error('Candidate qualification changed');
  const qualifiedSnapshot=JSON.stringify(qualifiedRow);
  const savedQualification=JSON.parse(String(qualifiedRow.result_json)) as {context:ResearchVerificationContext};
  const research=savedQualification.context;
  if(!research?.admission||!research.python||!research.verifier)throw Error('Candidate qualification context unavailable');
  const plan=await loadStagedSubmissionPlan(candidate.planRef);
  if(canonical(plan.qualificationPlan)!==canonical(candidate.qualificationPlanRef))throw Error('Candidate qualification plan differs');
  const availability=await pairedIbexAvailability(plan.qualificationPlan,research);
  if(!availability.available)throw Error('Paired Ibex unavailable: '+availability.reasons.join('; '));
  const config=JSON.parse((await verifiedFile(configRef)).toString('utf8')) as Record<string,unknown>;
  if(config.schemaVersion!=='acg.staged-worker-config.v3'||Object.keys(config).sort().join(',')!==['schemaVersion','metadata','dispatch','runRoot','resourcePool'].sort().join(','))throw Error('Staged worker plan binding mismatch');
  // All proof refs are checked again after the final await and before the atomic write.
  const nestedRefs:AcgPairFile[]=[];
  const visit=(x:unknown):void=>{if(!x||typeof x!=='object')return;if(Array.isArray(x)){x.forEach(visit);return;}const v=x as Record<string,unknown>;if(typeof v.path==='string'&&typeof v.sha256==='string'&&Object.keys(v).length===2){nestedRefs.push({path:v.path,sha256:v.sha256});return;}Object.values(v).forEach(visit);};
  visit(plan.inputs);visit(research);
  for(const ref of [candidate.manifestRef,candidate.planRef,candidate.qualificationPlanRef,candidate.verificationRef,configRef,research.admission,research.python,research.verifier,...(research.physicalRegistry?[research.physicalRegistry]:[]),...nestedRefs])verifyReservationRef(ref);
  return this.repos.database.transaction(()=>{
   if(!this.authorized(owner))throw Error('Paired run authorization required');
   const old=this.findRequest(owner,key);if(old){const bound=this.repos.database.sqlite.prepare('SELECT candidate_id FROM acg_paired_staged_candidate_bindings WHERE run_id=?').get(String(old.id)) as {candidate_id:string}|undefined;if(bound?.candidate_id!==candidateId)throw Error('Paired request key conflict');return String(old.id);}
   const row=this.repos.database.sqlite.prepare("SELECT status FROM acg_candidate_preparations WHERE owner_id=? AND id=?").get(owner,candidateId) as {status:string}|undefined;
   if(row?.status!=='constructed')throw Error('Candidate changed');
   const q=new CandidateQualificationRepository(this.repos).latest(owner,candidateId);
   if(!q||JSON.stringify(q)!==qualifiedSnapshot)throw Error('Candidate qualification changed');
   const checks=JSON.parse(String(q.checks_json)),result=JSON.parse(String(q.result_json));
   if(!Array.isArray(checks)||checks.length!==8||checks.some((c:{status?:string})=>c.status!=='pass')||canonical(checks.map((c:{branch?:string;capability?:string})=>String(c.branch)+':'+String(c.capability)).sort())!==canonical(['reference','treatment'].flatMap(branch=>['selectedInterface','geometryPhysical','measuredCharacterization','sitePdn'].map(capability=>branch+':'+capability)).sort())||canonical(result.context)!==canonical(research)||canonical(result.candidateManifest)!==canonical(candidate.manifestRef)||canonical(result.planRef)!==canonical(candidate.planRef)||canonical(result.qualificationPlanRef)!==canonical(candidate.qualificationPlanRef)||canonical(result.verificationRef)!==canonical(candidate.verificationRef))throw Error('Candidate qualification changed');
   const id=randomUUID(),now=new Date().toISOString();
   this.repos.database.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run(id,owner,key,candidate.planRef.sha256,JSON.stringify(plan),now);
   const insert=this.repos.database.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES(?,?,?,'pending',?)");for(const kind of ['reference','treatment'])insert.run(randomUUID(),id,kind,now);
   const manifest={schemaVersion:'eda.input-manifest.v1' as const,files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:now};
   const job=this.repos.jobs.createDraft(owner,'acg-paired-ibex','staged-controller','acg-cellgen',manifest);
   const jobPlan={schemaVersion:'eda.job-plan.v1',capabilityVersion:'staged-controller.v1',steps:[],sweep:null,warnings:[]};
   this.repos.database.sqlite.prepare("UPDATE jobs SET status='ready',capability_version=?,plan_json=?,updated_at=? WHERE id=? AND status='draft'").run('staged-controller.v1',JSON.stringify(jobPlan),now,job.id);
   this.repos.database.sqlite.prepare('INSERT INTO acg_paired_staged_enrollments(run_id,controller_job_id,created_at) VALUES(?,?,?)').run(id,job.id,now);
   this.repos.database.sqlite.prepare("INSERT INTO acg_paired_staged_bindings VALUES(?,?,?,?, 'staged-v1')").run(id,candidate.planRef.sha256,configRef.path,configRef.sha256);
   this.repos.database.sqlite.prepare('INSERT INTO acg_paired_staged_candidate_bindings VALUES(?,?,?,?,?,?,?,?,?)').run(id,candidateId,candidate.qualificationId,candidate.manifestRef.path,candidate.manifestRef.sha256,candidate.planRef.path,candidate.planRef.sha256,candidate.verificationRef.path,candidate.verificationRef.sha256);
   return id;
  });
 }
 /** Allocate exactly one stable draft per branch, with current owner and cancellation fence. */
 claim(owner:string,id:string,kind:'reference'|'treatment'):{branchId:string;jobId:string}|null{
  return this.repos.database.transaction(()=>{
   const run=this.get(owner,id),user=this.repos.users.get(owner),branch=this.branches(owner,id).find(x=>x.kind===kind);
   if(!run || this.repos.database.sqlite.prepare('SELECT 1 FROM acg_paired_staged_enrollments WHERE run_id=? UNION SELECT 1 FROM acg_paired_staged_runs WHERE run_id=?').get(id,id) || !['queued','running'].includes(String(run.status)) || run.cancel_requested || !user?.enabled || user.deletedAt || !user.allowedModules.includes('acg') || !user.allowedModules.includes('dtco') || !branch || branch.status!=='pending')return null;
   const jobId=randomUUID(),now=new Date().toISOString();this.repos.jobs.createDraft(owner,'acg-paired-ibex','run','acg-cellgen',{schemaVersion:'eda.input-manifest.v1',files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:now},jobId);
   this.repos.database.sqlite.prepare("UPDATE acg_paired_ibex_branches SET status='preparing',job_id=? WHERE id=? AND status='pending'").run(jobId,String(branch.id));
   this.repos.database.sqlite.prepare("UPDATE acg_paired_ibex_runs SET status='running' WHERE id=? AND status='queued'").run(id);
   return {branchId:String(branch.id),jobId};
  });
 }
 /** Record failed children without discarding evidence from the other branch. */
 sync(owner:string,id:string):void{
  this.repos.database.transaction(()=>{
   const run=this.get(owner,id);if(!run || run.status!=='running'||run.cancel_requested)return;
   for(const branch of this.branches(owner,id)){
    if(branch.status!=='preparing'||!branch.job_id)continue;
    const job=this.repos.jobs.get(String(branch.job_id));if(!job||job.ownerId!==owner||job.moduleId!=='acg-paired-ibex')throw new Error('Paired child identity changed');
    if(['failed','cancelled','interrupted'].includes(job.status))this.repos.database.sqlite.prepare('UPDATE acg_paired_ibex_branches SET status=?,error_json=?,finished_at=? WHERE id=?').run(job.status,JSON.stringify(job.error),new Date().toISOString(),String(branch.id));
   }
   const branches=this.branches(owner,id);
   if(branches.every(b=>['succeeded','failed','cancelled','interrupted'].includes(String(b.status))))this.repos.database.sqlite.prepare('UPDATE acg_paired_ibex_runs SET status=?,finished_at=? WHERE id=?').run(branches.every(b=>b.status==='succeeded')?'succeeded':'failed',new Date().toISOString(),id);
  });
 }
 /** Verify genuine owner-bound computed outputs before recording success; metrics retain explicit SI/physical units. */
 async finish(owner:string,id:string,branchId:string,refs:DtcoPipelineArtifactRef[]):Promise<boolean>{
  const branch=this.branches(owner,id).find(x=>x.id===branchId),job=branch?.job_id?this.repos.jobs.get(String(branch.job_id)):null;
  if(!job || job.ownerId!==owner || job.status!=='succeeded' || job.moduleId!=='acg-paired-ibex' || !job.resultId)throw new Error('Successful paired child required');
  const result=this.repos.results.get(job.moduleId,job.resultId,owner,false);
  if(!result || result.provenance.origin!=='computed' || result.provenance.jobId!==job.id || result.provenance.parserId!=='acg-paired-ibex')throw new Error('Invalid paired result producer');
  const metrics=result.data?.metrics as Record<string,unknown>|undefined;
  if(!metrics || !['wnsNs','tnsNs','powerW','areaUm2','irDropV'].every(k=>typeof metrics[k]==='number' && Number.isFinite(metrics[k])) || Number(metrics.areaUm2)<=0 || Number(metrics.powerW)<0 || Number(metrics.irDropV)<0)throw new Error('Missing native paired metrics');
  if(!Array.isArray(refs) || new Set(refs.map(x=>x.artifactId)).size!==refs.length)throw new Error('Invalid paired artifacts');
  const run=this.get(owner,id);
  if(!run || !branch || !['reference','treatment'].includes(String(branch.kind)))throw new Error('Paired run identity missing');
  let plan:AcgPairedIbexPlan;
  try {plan=JSON.parse(String(run.plan_json)) as AcgPairedIbexPlan;}catch{throw new Error('Invalid frozen paired plan');}
  const locked=plan.branches?.[branch.kind as 'reference'|'treatment'];
  if(!locked || !plan.common?.gds)throw new Error('Invalid frozen paired plan');
  const artifacts=new Map<string,{ref:DtcoPipelineArtifactRef;json?:Record<string,unknown>}>();
  for(const ref of refs){
   if(!this.authorized(owner))throw new Error('Paired owner authorization changed');
   if(ref.sourceJobId!==job.id||ref.resultId!==job.resultId)throw new Error('Paired artifact identity differs');
   const artifact=this.repos.artifacts.get(ref.artifactId);
   if(!artifact || artifact.ownerId!==owner || artifact.jobId!==job.id || artifact.resultId!==job.resultId || artifact.relativePath!==ref.relativePath || artifact.sha256!==ref.sha256 || artifact.sizeBytes!==ref.sizeBytes || !result.artifactIds.includes(artifact.id))throw new Error('Paired artifact identity differs');
   const role=artifact.role;if(artifacts.has(role))throw new Error('Duplicate paired artifact '+role);
   const jsonRole=['provenance','route-drc-metrics','scoped-activity-readback','scoped-activity-policy','shared-lock','comparative-ppa'].includes(role),limit=jsonRole?2*1024*1024:PAIRED_ARTIFACT_MAX_BYTES;
   if(!Number.isSafeInteger(ref.sizeBytes)||ref.sizeBytes<0||ref.sizeBytes>limit)throw new Error('Paired evidence exceeds size limit');
   const file=await this.storage.resolveExisting(artifact.relativePath);if(await fs.realpath(file)!==file)throw new Error('Noncanonical paired artifact');const handle=await fs.open(file,constants.O_RDONLY|constants.O_NOFOLLOW);
   let parsed:Record<string,unknown>|undefined;
   try{
    const before=await handle.stat();if(!before.isFile()||before.size!==ref.sizeBytes)throw new Error('Paired artifact size changed');
    const hash=createHash('sha256'),chunk=Buffer.allocUnsafe(64*1024),parts:Buffer[]=[];let total=0;
    for(;;){const {bytesRead}=await handle.read(chunk,0,chunk.length,null);if(!bytesRead)break;total+=bytesRead;if(total>ref.sizeBytes)throw new Error('Paired artifact grew during verification');hash.update(chunk.subarray(0,bytesRead));if(jsonRole)parts.push(Buffer.from(chunk.subarray(0,bytesRead)));}
    const after=await handle.stat();if(total!==ref.sizeBytes||after.size!==before.size||after.mtimeMs!==before.mtimeMs||after.ctimeMs!==before.ctimeMs||hash.digest('hex')!==ref.sha256)throw new Error('Paired artifact checksum changed');
    if(jsonRole){let value:unknown;try{value=JSON.parse(Buffer.concat(parts,total).toString('utf8'));}catch{throw new Error('Invalid paired evidence JSON');}if(!value||typeof value!=='object'||Array.isArray(value))throw new Error('Invalid paired evidence JSON');parsed=value as Record<string,unknown>;}
   }finally{await handle.close();}
   artifacts.set(role,{ref,json:parsed});
  }
  for(const role of ['gds','def','spef','sta','provenance','route-drc-metrics'])if(!artifacts.has(role))throw new Error('Missing paired artifact '+role);
  const route=artifacts.get('route-drc-metrics')!.json!,evidence=artifacts.get('provenance')!.json!;
  if(artifacts.has('shared-lock'))validatePairedLock(artifacts.get('shared-lock')!.json,plan,String(run.plan_sha256));
  validatePairedNativeEvidence(plan,String(run.plan_sha256),branch.kind as 'reference'|'treatment',metrics,route,evidence,Object.fromEntries([...artifacts].map(([role,item])=>[role,item.ref.sha256])),artifacts.has('scoped-activity-readback')&&artifacts.has('scoped-activity-policy')?{readback:artifacts.get('scoped-activity-readback')!.json!,policy:artifacts.get('scoped-activity-policy')!.json!}:undefined);
  return this.repos.database.transaction(()=>{const run=this.get(owner,id),current=this.branches(owner,id).find(x=>x.id===branchId);if(!this.authorized(owner)||!run||run.status!=='running'||run.cancel_requested||current?.status!=='preparing'||current.job_id!==job.id||this.repos.jobs.get(job.id)?.status!=='succeeded')return false;this.repos.database.sqlite.prepare("UPDATE acg_paired_ibex_branches SET status='succeeded',artifacts_json=?,finished_at=? WHERE id=?").run(JSON.stringify(refs),new Date().toISOString(),branchId);return true;});
 }
 /** Record a preparation or verification failure without altering a successful child. */
 fail(owner:string,id:string,branchId:string,message:string):void {
  this.repos.database.transaction(()=>{
   const run=this.get(owner,id),branch=this.branches(owner,id).find(x=>x.id===branchId);
   if(!run || run.status!=='running' || run.cancel_requested || branch?.status!=='preparing')return;
   this.repos.database.sqlite.prepare("UPDATE acg_paired_ibex_branches SET status='failed',error_json=?,finished_at=? WHERE id=? AND status='preparing'").run(JSON.stringify({code:'PAIRED_BRANCH_VERIFICATION_FAILED',message:message.slice(0,500)}),new Date().toISOString(),branchId);
  });
  this.sync(owner,id);
 }
 cancel(owner:string,id:string):void {this.repos.database.transaction(()=>{const run=this.get(owner,id);if(!run||hasStagedFinalPublication(this.repos,owner,id)||!['queued','running'].includes(String(run.status)))return;const now=new Date().toISOString();const staged=this.repos.database.sqlite.prepare("SELECT state FROM acg_paired_staged_runs WHERE run_id=?").get(id) as {state:string}|undefined;if(staged && ['attempted','cancel_pending'].includes(staged.state)){this.repos.database.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='cancel_pending',updated_at=? WHERE run_id=?").run(now,id);this.repos.database.sqlite.prepare("UPDATE acg_paired_ibex_runs SET cancel_requested=1 WHERE id=?").run(id);return;}this.repos.database.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='cancelled_clean',updated_at=? WHERE run_id=? AND state IN ('ready','finalizing')").run(now,id);const enrollment=this.repos.database.sqlite.prepare("SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?").get(id) as {controller_job_id:string}|undefined;const controller=enrollment&&this.repos.jobs.get(enrollment.controller_job_id);if(controller?.status==='ready'){this.repos.jobs.start(controller.id);this.repos.jobs.transition(controller.id,'cancelled');}else if(controller?.status==='running')this.repos.jobs.transition(controller.id,'cancelled');this.repos.database.sqlite.prepare("UPDATE acg_paired_ibex_runs SET status='cancelled',cancel_requested=1,finished_at=? WHERE id=?").run(now,id);for(const b of this.branches(owner,id)){if(b.job_id){const job=this.repos.jobs.get(String(b.job_id));if(job&&['queued','running'].includes(job.status))this.repos.jobs.requestCancel(job.id);}if(['pending','preparing'].includes(String(b.status)))this.repos.database.sqlite.prepare("UPDATE acg_paired_ibex_branches SET status='cancelled',finished_at=? WHERE id=?").run(now,String(b.id));}});}
}
