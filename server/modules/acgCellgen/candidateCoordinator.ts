import {createHash,randomUUID} from 'node:crypto';
import type {ModuleRegistry} from '../../app/modules/registry.ts';
import {mkdir,open,realpath,link,unlink} from 'node:fs/promises';
import path from 'node:path';
import type {StorageService} from '../../app/storage/storage.ts';
import type {AcgCandidateRequest} from '../../../shared/contracts/acgCandidates.ts';
import {CandidateRepository,candidateAuthorized,type CandidateSnapshot} from './candidateRepository.ts';
import {loadCandidateConfiguration} from './candidateConfig.ts';
import {resolveCandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
import {recoverAssemblyLock} from './candidateAssemblyLock.ts';
import {assembleCandidate,candidateBaselineMasters} from './candidateAssembly.ts';
import {assembleCandidateGds} from './candidateGdsAssembly.ts';
import type {CandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
import {buildCandidatePlan,loadCandidatePlan} from './candidatePlanBuilder.ts';
import {canonical} from './pairedReports.ts';
import {CandidateQualificationRepository} from './candidateQualificationRepository.ts';
import {prepareCandidateQualification,missingQualification} from './candidateQualification.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import {loadPairedIbexPlan} from './pairedPlan.ts';
import {InteractionAdvancement} from './interactionAdvancement.ts';
// A prepared support view is valid only for the exact logical and physical cell inputs from which it was built.
function supportSelection(selection:CandidateWorkflowInputs){
 const cells=selection.cells.map(c=>({master:c.masterName,snapshot:c.snapshotSha256,gds:c.gds.sha256,lef:c.lef.sha256,liberty:c.liberty.sha256})).sort((a,b)=>a.master.localeCompare(b.master));
 return canonical({profile:selection.profile,variables:selection.variables,imageDigest:selection.imageDigest,nativeProfileSha256:selection.nativeProfileSha256,cells});
}
/** Host-only package preparation, fenced by the existing exclusive worker generation. */
export class CandidateCoordinator {
 private timer:NodeJS.Timeout|null=null;private running:Promise<void>|null=null;private stopped=false;
 private aborters=new Map<string,AbortController>();
 constructor(private repository:CandidateRepository,private storage:StorageService,private currentFence:()=>string|null,private log:(error:unknown)=>void=error=>console.error('candidate preparation failed',error),private registry?:ModuleRegistry,private cancelJob:(id:string)=>void=()=>{}){}
 start():void {if(this.timer)return;this.stopped=false;this.timer=setInterval(()=>void this.tickAll().catch(this.log),250);void this.tickAll().catch(this.log);}
 requestStop():void {this.stopped=true;if(this.timer)clearInterval(this.timer);this.timer=null;for(const a of this.aborters.values())a.abort();}
 async stop():Promise<void>{this.requestStop();await this.running;}
 async recoverExclusive():Promise<void> {
  const fence=this.currentFence();if(!fence)throw Error('Candidate worker fence missing');
  const rows=this.repository.repos.database.sqlite.prepare("SELECT id FROM acg_candidate_preparations WHERE status='preparing' AND (claim_fence IS NULL OR claim_fence<>?)").all(fence) as Array<{id:string}>;
  for(const row of rows){for(const name of ['gds','libraries']){if(this.currentFence()!==fence)throw Error('Candidate worker fence lost');try{await recoverAssemblyLock(path.join(this.storage.root,'candidate-preparations',row.id),name,{exclusiveWorkerFence:true,ownsFence:()=>this.currentFence()===fence});}catch(error){if((error as NodeJS.ErrnoException).code!=='ENOENT')throw error;}}}
  if(this.currentFence()!==fence)throw Error('Candidate worker fence lost');
  const children=this.repository.repos.database.sqlite.prepare("SELECT c.job_id FROM acg_qualification_site_pdn_children c JOIN acg_candidate_qualification q ON q.id=c.qualification_id WHERE q.status='checking' AND (q.claim_fence IS NULL OR q.claim_fence<>?)").all(fence) as {job_id:string}[];
  for(const child of children){if(this.currentFence()!==fence)throw Error('Candidate worker fence lost');const job=this.repository.repos.jobs.get(child.job_id);if(job&&['queued','running'].includes(job.status)){this.repository.repos.jobs.requestCancel(job.id);this.cancelJob(job.id);}}
  this.repository.recover(fence);new CandidateQualificationRepository(this.repository.repos).recover(fence);
 }
 async tickAll():Promise<void> {
  if(this.stopped)return;if(this.running)return this.running;
  const fence=this.currentFence();if(!fence)return;
  this.running=(async()=>{const advance=new InteractionAdvancement(this.repository.repos,this.storage,()=>!this.stopped&&this.currentFence()===fence,this.log);await advance.tick();if(this.stopped||this.currentFence()!==fence)return;const rows=this.repository.repos.database.sqlite.prepare("SELECT id,owner_id FROM acg_candidate_preparations WHERE status='queued' ORDER BY created_at,id").all() as Array<{id:string;owner_id:string}>;
   for(const r of rows){if(this.stopped||this.currentFence()!==fence)break;await this.tick(r.owner_id,r.id);}
   if(!this.stopped&&this.currentFence()===fence)await this.tickQualifications(fence);
   if(!this.stopped&&this.currentFence()===fence)await advance.tick();
  })();try{await this.running;}finally{this.running=null;}
 }
 private async tickQualifications(fence:string):Promise<void>{
  const q=new CandidateQualificationRepository(this.repository.repos);
  const candidates=this.repository.repos.database.sqlite.prepare("SELECT id,owner_id FROM acg_candidate_preparations WHERE status='constructed' AND NOT EXISTS (SELECT 1 FROM acg_candidate_qualification q WHERE q.candidate_id=acg_candidate_preparations.id AND q.request_key='automatic')").all() as Array<{id:string;owner_id:string}>;
  for(const c of candidates){if(this.stopped||this.currentFence()!==fence)return;if(!candidateAuthorized(this.repository.repos,c.owner_id))continue;try{q.reserve(c.owner_id,c.id,'automatic');}catch(error){this.log(error);}}
  const jobs=this.repository.repos.database.sqlite.prepare("SELECT * FROM acg_candidate_qualification WHERE status='queued' ORDER BY created_at,id").all() as import('./candidateQualificationRepository.ts').QualificationRow[];
  for(const row of jobs){
   if(this.stopped||this.currentFence()!==fence)return;
   const token=q.claim(row,fence);if(!token)continue;
   const abort=new AbortController(),key='qualification:'+row.id;this.aborters.set(key,abort);
   const active=()=>!abort.signal.aborted&&this.currentFence()===fence&&q.active(row.owner_id,row.id,token,fence);
   const watch=setInterval(()=>{if(!active())abort.abort();},50);
   try{const output=await prepareCandidateQualification(this.repository.repos,row,path.join(this.storage.root,'candidate-preparations',row.candidate_id,'qualification',row.id),active,abort.signal,this.storage,this.registry?{registry:this.registry,token,fence,cancelJob:this.cancelJob}:undefined);if(active())q.finish(row.owner_id,row.id,token,fence,'checked',output.checks,output.result);}
   catch(error){this.log(error);if(active())q.finish(row.owner_id,row.id,token,fence,'failed',missingQualification('QUALIFICATION_PACKAGE_INVALID'),null);}
   finally{clearInterval(watch);this.aborters.delete(key);}
  }
 }
 async tick(owner:string,id:string):Promise<void>{
  const fence=this.currentFence();if(!fence||this.aborters.has(id))return;
  const token=this.repository.claim(owner,id,fence);if(!token)return;
  const abort=new AbortController();this.aborters.set(id,abort);
  const active=()=>!abort.signal.aborted&&this.currentFence()===fence&&this.repository.active(owner,id,token,fence);
  const check=()=>{if(!active()){abort.abort();throw Error('Candidate preparation cancelled or fence lost');}};
  const watch=setInterval(()=>{if(!active())abort.abort();},50);
  const stage=(name:string)=>{check();this.repository.phase(owner,id,token,fence,name);};
  try {
   const row=this.repository.get(owner,id)!,request=JSON.parse(row.request_json) as AcgCandidateRequest;
   if(createHash('sha256').update(row.snapshot_json).digest('hex')!==row.snapshot_sha256)throw Error('Candidate snapshot differs');
   const snapshot=JSON.parse(row.snapshot_json) as CandidateSnapshot,c=await loadCandidateConfiguration(snapshot.config);check();
   const template=c.templates.find(t=>t.id===request.templateId);if(!template)throw Error('Frozen candidate template missing');
   const validateSelection=async()=>{const selection=await resolveCandidateWorkflowInputs(this.repository.repos,this.storage,owner,request.workflowIds,template.nativeProfiles);check();if(canonical(selection)!==canonical(snapshot.selection)||selection.profile!==template.profile)throw Error('Candidate workflow selection changed');return selection;};
   const selection=await validateSelection();
   if(!template.gds){this.repository.finish(owner,id,token,fence,'pending',[{code:'COMMON_GDS_CONFIGURATION_REQUIRED',message:'Ask an administrator to configure checked common GDS assembly for this template, then retry preparation.'}]);return;}
   const root=path.join(this.storage.root,'candidate-preparations',id);await mkdir(root,{recursive:true,mode:0o700});if(await realpath(root)!==root)throw Error('Candidate output root is not canonical');check();
   stage('assembling-common-gds');
   const sourceTemplate=await loadStagedSubmissionPlan(template.template),sourcePlan=await loadPairedIbexPlan(sourceTemplate.qualificationPlan),masters=await candidateBaselineMasters(template.baseline),referenceMasters=await candidateBaselineMasters(sourcePlan.branches.reference);check();
   const gds=await assembleCandidateGds({...template.gds,replacementPolicy:{referenceGds:[sourcePlan.common.gds],treatmentBaselineGds:template.gds.baselineGds,referenceRequiredMasters:referenceMasters,operations:Object.fromEntries(selection.cells.map(x=>[x.masterName,masters.includes(x.masterName)?'replace':'add']))},candidates:selection.cells.map(x=>({master:x.masterName,gds:x.gds})),requiredMasters:template.requiredMasters,outputParent:root,outputName:'gds',ownsFence:active},abort.signal);check();
   stage('assembling-libraries');
   const baselineMasters=template.requiredMasters.filter(m=>!selection.cells.some(x=>x.masterName===m));
   // Operation is inferred from the parsed baseline, never selected by the HTTP client.
   check();
   if(baselineMasters.some(m=>!masters.includes(m)))throw Error('Missing baseline master');
   const merged=await assembleCandidate({baseline:{...template.baseline,profile:template.profile},candidates:selection.cells.map(x=>({liberty:x.liberty,lef:x.lef,profile:template.profile,master:x.masterName,operation:masters.includes(x.masterName)?'replace':'add'})),requiredMasters:template.requiredMasters,expectedSite:template.expectedSite,commonGds:gds.commonGds,outputParent:root,outputName:'libraries',ownsFence:active});check();

   stage('constructing-plans');const plans=path.join(root,'plans');await mkdir(plans,{recursive:true,mode:0o700});check();
   const nativeAccessPolicies=Object.fromEntries(selection.cells.filter(x=>x.nativeAccess).map(x=>[x.masterName,{...x.nativeAccess!,gds:x.gds,lef:x.lef}]));
   let sources={template:template.template,treatment:{liberty:merged.liberty,lef:merged.lef},commonGds:gds.commonGds,masterList:merged.masterList};
   if(template.supportPackage){
    const assembly=JSON.parse((await verifiedFile(template.supportPackage.assembly)).toString('utf8'));
    if(supportSelection(assembly.selection)!==supportSelection(selection)||
       ['liberty','lef','masterList'].some(key=>assembly.outputs[key].sha256!==merged[key as 'liberty'|'lef'|'masterList'].sha256)||
       canonical(template.gds.baselineGds)!==canonical([assembly.outputs.commonGds]))throw Error('Support package differs from selected candidate');
    await loadCandidatePlan(template.supportPackage.plan);
    const supported=JSON.parse((await verifiedFile(template.supportPackage.plan)).toString('utf8')).sources;
    if(canonical(supported.template)!==canonical(template.template)||supported.nativeAccessPolicies)throw Error('Support package template differs');
    sources=supported;
   }
   const result=await buildCandidatePlan({...sources,...(Object.keys(nativeAccessPolicies).length?{nativeAccessPolicies}:{})},plans,active);check();
   await loadCandidatePlan(result.manifest);await validateSelection();await loadCandidateConfiguration(snapshot.config);check();
   const payload=Buffer.from(canonical({schemaVersion:'acg.candidate-preparation.v1',eligibleForFlow:false,qualification:'NOT_EVALUATED',snapshotSha256:row.snapshot_sha256,gds:gds.manifest,assembly:merged.manifest,...(template.supportPackage?{supportPackage:template.supportPackage}:{}),plans:result.manifest})+'\n');
   const provenance={path:path.join(root,'preparation-manifest.json'),sha256:createHash('sha256').update(payload).digest('hex')};
   const temporary=path.join(root,'.provenance-'+randomUUID());
   try{const fd=await open(temporary,'wx',0o600);try{await fd.writeFile(payload);await fd.sync();}finally{await fd.close();}check();try{await link(temporary,provenance.path);}catch(error){if((error as NodeJS.ErrnoException).code!=='EEXIST')throw error;}const dir=await open(root,'r');try{await dir.sync();}finally{await dir.close();}}finally{await unlink(temporary).catch(()=>{});}
   if(!(await verifiedFile(provenance)).equals(payload))throw Error('Candidate provenance differs');check();
   this.repository.finish(owner,id,token,fence,'constructed',[],{...result,provenance});
  }catch(error){this.log(error);const message=error instanceof Error?error.message:'';const issue=/same.name|duplicate.*structure|conflict.*structure/i.test(message)?{code:'COMMON_GDS_REPLACEMENT_UNSUPPORTED',message:'Common GDS contains conflicting master structures. Ask an administrator to provide a compatible baseline, then retry.'}:/Missing baseline master/.test(message)?{code:'BASELINE_MASTER_MISSING',message:'The template baseline is missing a required master. Ask an administrator to correct the template, then retry.'}:{code:'CANDIDATE_PREPARATION_FAILED',message:'Candidate assets could not be verified or assembled. Ask an administrator to inspect this preparation, then retry.'};if(active())this.repository.finish(owner,id,token,fence,'failed',[issue]);}
  finally{clearInterval(watch);this.aborters.delete(id);}
 }
}
