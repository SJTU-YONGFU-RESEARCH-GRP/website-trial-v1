import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import {createHash,randomUUID} from 'node:crypto';
import {mkdir,open,link,unlink} from 'node:fs/promises';
import path from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import type {Repositories} from '../../app/db/repositories.ts';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import type {AcgCandidateQualificationCheck} from '../../../shared/contracts/acgCandidates.ts';
import {CandidateRepository,candidateAuthorized,type CandidateSnapshot} from './candidateRepository.ts';
import {CandidateQualificationRepository,type QualificationRow} from './candidateQualificationRepository.ts';
import {loadCandidateConfiguration} from './candidateConfig.ts';
import {loadCandidatePlan,buildCandidatePlan} from './candidatePlanBuilder.ts';
import {loadPairedIbexPlan} from './pairedPlan.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {canonical} from './pairedReports.ts';
import {verifyResearchAdmission,type ResearchVerificationContext,type ResearchVerification} from './researchAdmission.ts';
import {candidateLibertyProjection} from './candidateAssembly.ts';
import {dffInternalPowerGroupCount} from './cellClassSemantics.ts';
import {qualificationPublicCheck} from './candidateQualificationMessages.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {resolveCandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
import {buildCandidateCharacterizationRegistry,hasUnmeasuredLatchHighPulse,type CharacterizationCondition} from './candidateCharacterizationRegistry.ts';
import {buildCandidateGeometryRegistry} from './candidateGeometryRegistry.ts';
import type {ModuleRegistry} from '../../app/modules/registry.ts';
import {referenceSiteMasters} from './referenceSitePolicy.ts';
import {prepareCandidateSitePdn} from './candidateSitePdn.ts';
const exec=promisify(execFile);
const capabilities=['selectedInterface','geometryPhysical','measuredCharacterization','sitePdn'] as const;
const branches=['reference','treatment'] as const;
const sha=(b:Buffer|string)=>createHash('sha256').update(b).digest('hex');
export function missingQualification(code='QUALIFICATION_CONFIGURATION_REQUIRED'):AcgCandidateQualificationCheck[]{return branches.flatMap(branch=>capabilities.map(capability=>({branch,capability,status:'missing' as const,code,action:'Ask an administrator to configure candidate-bound policy and evidence; construction does not grant qualification.'})));}
export async function candidatePublicChecks(v:ResearchVerification, selection:CandidateSnapshot['selection'], selectedLiberty:AcgPairFile):Promise<AcgCandidateQualificationCheck[]>{
 const pendingLatchPulse=new Set<string>();
 const masters=new Set(selection.cells.map(cell=>cell.masterName));
 const pairedDffPower=new Set(selection.cells.filter(cell=>cell.pairedEventPower).map(cell=>cell.masterName));
 const quiet=new Set<string>(), unpaired=new Set<string>();
 const powerGroups=new Map<string,{selected:number;direct:number}>();
 let selectedCells:Record<string,string>|undefined;
 const coverage=v.checks.find(check=>check.branch==='treatment' && check.capability==='measuredCharacterization'
  && check.status==='missing' && check.reason?.startsWith('selected Liberty measurements absent:'));
 if(coverage?.reason){
  const missing=new Set(coverage.reason.slice(coverage.reason.indexOf(':')+1).trim().split(','));
  for(const cell of selection.cells){
   if(!missing.has(cell.masterName))continue;
   const result=JSON.parse((await verifiedFile(cell.evidence.characterization)).toString('utf8'));
   if(result.schemaVersion==='acg.latch-char-result.v1' && result.pairedViews===true && cell.evidence.pathComparison && cell.evidence.independentLiberty){
    const comparison=JSON.parse((await verifiedFile(cell.evidence.pathComparison)).toString('utf8'));
    if(hasUnmeasuredLatchHighPulse(comparison))pendingLatchPulse.add(cell.masterName);
   }
   if(result.schemaVersion!=='acg.dff-char-result.v1')continue;
   if(!cell.pairedEventPower)unpaired.add(cell.masterName);
   else {
    if(result.measurement?.selectedQuiet)quiet.add(cell.masterName);
    if(cell.evidence.directLiberty){
     selectedCells??=(await candidateLibertyProjection(selectedLiberty)).cells;
     const measured=(await candidateLibertyProjection(cell.evidence.directLiberty)).cells;
     const direct=dffInternalPowerGroupCount(cell.masterName,measured[cell.masterName]!);
     const selected=dffInternalPowerGroupCount(cell.masterName,selectedCells[cell.masterName]!);
     if(selected<direct)powerGroups.set(cell.masterName,{selected,direct});
    }
   }
  }
 }
 return v.checks.map(check=>qualificationPublicCheck(check,masters,pendingLatchPulse,pairedDffPower,{quiet,unpaired,powerGroups}));
}
/** Immutable complete-file publication; incomplete loose files are never accepted as a package. */
async function publish(root:string,name:string,value:unknown,active:()=>boolean):Promise<AcgPairFile>{
 const bytes=Buffer.from(canonical(value)+'\n'),ref={path:path.join(root,name+'-'+sha(bytes)+'.json'),sha256:sha(bytes)},temporary=path.join(root,'.'+randomUUID());
 try {const f=await open(temporary,'wx',0o600);try{await f.writeFile(bytes);await f.sync();}finally{await f.close();}if(!active())throw Error('Qualification fence lost');try{await link(temporary,ref.path);}catch(e){if((e as NodeJS.ErrnoException).code!=='EEXIST')throw e;}const d=await open(root,'r');try{await d.sync();}finally{await d.close();}if(!(await verifiedFile(ref)).equals(bytes))throw Error('Qualification package differs');return ref;}finally{await unlink(temporary).catch(()=>{});}
}
export async function prepareCandidateQualification(repos:Repositories,row:QualificationRow,outputRoot:string,active:()=>boolean,signal?:AbortSignal,storage?:StorageService,managedSite?:{registry:ModuleRegistry;token:string;fence:string;cancelJob:(id:string)=>void}):Promise<{checks:AcgCandidateQualificationCheck[];result:unknown}>{
 const c=new CandidateRepository(repos).get(row.owner_id,row.candidate_id);if(!c||c.status!=='constructed'||!candidateAuthorized(repos,row.owner_id))throw Error('Constructed owner candidate required');
 if(sha(c.snapshot_json)!==c.snapshot_sha256)throw Error('Candidate snapshot differs');
 const snapshot=JSON.parse(c.snapshot_json) as CandidateSnapshot,configuration=await loadCandidateConfiguration(snapshot.config);
 const request=JSON.parse(c.request_json),template=configuration.templates.find(t=>t.id===request.templateId),q=template?.qualification;
 if(!q)return {checks:missingQualification(),result:null};
 const original=JSON.parse(c.result_json!),base=await loadCandidatePlan(original.manifest),plan=await loadPairedIbexPlan(base.qualificationPlan);
 await mkdir(outputRoot,{recursive:true,mode:0o700});
 const scriptNames=['candidate_support_catalog.py','research_admission.py','support_role_materializer_v2.py','support_role_resolver.py','research_physical_registry.py'];
 for(let i=0;i<scriptNames.length;i++){const ref=q.sources[i]!;if(ref?.path!==path.join('/home/duhaochen/website-trial-v1/scripts/acg_cellgen',scriptNames[i]!))throw Error('Fixed qualification source differs');await verifiedFile(ref);}
 const input=await publish(outputRoot,'support-request',{schemaVersion:'acg.candidate-support-request.v1',branches:plan.branches,commonGds:plan.common.gds,policies:q.policies,sources:q.sources},active);
 const {stdout}=await exec(q.python.path,['-I','-B',q.sources[0]!.path,'--request',input.path,'--request-sha256',input.sha256],{timeout:15000,maxBuffer:1024*1024,killSignal:'SIGKILL',signal,env:{PATH:'/usr/bin:/bin',LANG:'C.UTF-8',LC_ALL:'C.UTF-8',PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1'}});
 if(!active())throw Error('Qualification cancelled');
 const generated=JSON.parse(stdout),catalog=await publish(outputRoot,'support-catalog',generated.catalog,active);
 const plans=path.join(outputRoot,'plans');await mkdir(plans,{recursive:true,mode:0o700});
 const initialStaged=await loadStagedSubmissionPlan(base.stagedPlan);
 const candidate=await buildCandidatePlan({template:template!.template,treatment:plan.branches.treatment,commonGds:plan.common.gds,masterList:catalog,...(initialStaged.inputs.common.nativeAccessPolicies?{nativeAccessPolicies:initialStaged.inputs.common.nativeAccessPolicies as Record<string,unknown>}:{})},plans,active);
 const p=await loadPairedIbexPlan(candidate.qualificationPlan),v=snapshot.selection.variables;
 const vector=await publish(outputRoot,'vector',{schemaVersion:'acg.research-architecture-vector.v1',planSha256:candidate.qualificationPlan.sha256,parameters:{heightTracks:v.cell_height_tracks,accessCount:v.pin_access_count,accessPhase:v.pin_offset_phase,arrangement:v.tx_arrangement,nfetVth0Scale:v.vth0Scale}},active);
 const scope=JSON.parse((await verifiedFile(q.scope)).toString('utf8'));
 if(Object.keys(scope).sort().join(',')!=='condition,placement')throw Error('Invalid administrator qualification scope');
 const evidence=q.evidence?JSON.parse((await verifiedFile(q.evidence)).toString('utf8')):{reference:{},treatment:{}};
 if(Object.keys(evidence).sort().join(',')!=='reference,treatment')throw Error('Invalid administrator evidence');
 let treatmentMeasurementFailure:string|undefined;
 let characterizationRegistry=q.characterizationRegistry,geometryRegistry=q.geometryRegistry;
 const automaticSelection=q.workflowCharacterization||q.workflowGeometry?await (async()=>{if(!storage)throw Error('Workflow evidence storage is required');const selection=await resolveCandidateWorkflowInputs(repos,storage,row.owner_id,request.workflowIds,template!.nativeProfiles);if(canonical(selection)!==canonical(snapshot.selection))throw Error('Workflow evidence selection changed');return selection;})():null;
 if(q.workflowCharacterization){
  const selection=automaticSelection!;
  const automatic=await buildCandidateCharacterizationRegistry({selection,selectedLiberty:p.branches.treatment.liberty,baselineLiberty:template!.baseline.liberty,condition:scope.condition as CharacterizationCondition,authority:q.workflowCharacterization,outputRoot,active,...(characterizationRegistry?{existingRegistry:characterizationRegistry}:{})}).catch((error:unknown)=>{
    if(!(error instanceof Error)||!['Workflow characterization producer differs','Workflow characterization domain differs','Selected DFF event-power view differs','Selected latch publication differs'].includes(error.message))throw error;
    treatmentMeasurementFailure=error.message;
    return null;
  });
  if(automatic){
   characterizationRegistry=automatic.registry;
   if(automatic.capability)evidence.treatment={...evidence.treatment,measuredCharacterization:automatic.capability};
  }else{
   // The verifier must receive an absent treatment claim when its source could not be authenticated.
   delete evidence.treatment.measuredCharacterization;
  }
  if(characterizationRegistry&&q.workflowCharacterization.parserSources.officialLibrary){
   const registry=JSON.parse((await verifiedFile(characterizationRegistry)).toString('utf8'));
   const official=(registry.officialBaselines??[]).filter((r:{branch?:string;selectedLiberty?:unknown;expected?:{condition?:unknown}})=>r.branch==='reference'&&canonical(r.selectedLiberty)===canonical(p.branches.reference.liberty)&&canonical(r.expected?.condition)===canonical(scope.condition));
   if(official.length>1)throw Error('Official reference source is ambiguous');
   if(official.length===1)evidence.reference={...evidence.reference,measuredCharacterization:{kind:'official-library-provenance.v1',record:official[0].id}};
  }
 }
 if(q.workflowGeometry){
  const automatic=await buildCandidateGeometryRegistry({selection:automaticSelection!,selectedGds:p.common.gds,selectedLef:p.branches.treatment.lef,selectedLiberty:p.branches.treatment.liberty,authority:q.workflowGeometry,outputRoot,active,...(geometryRegistry?{existingRegistry:geometryRegistry}:{})});
  geometryRegistry=automatic.registry;
  if(automatic.capability)evidence.treatment={...evidence.treatment,geometryPhysical:automatic.capability};
  if(automatic.referenceCapability)evidence.reference={...evidence.reference,geometryPhysical:automatic.referenceCapability};
 }
 let sitePdnRegistries:Record<'reference'|'treatment',AcgPairFile>|undefined;
 if(q.sitePdnRuntime){
  if(!storage||!signal||!managedSite)throw Error('SITE/PG managed worker is not configured');
  if(canonical(scope.placement?.orientations)!==canonical(['R0']))throw Error('SITE/PG managed measurement supports R0 only');
  const fixturePolicy={orientations:['R0'],rowPitchHeights:2,railPolicy:'continuous-followpin-bridges-gaps-v1'};
  const geometryCatalog={} as Record<'reference'|'treatment',AcgPairFile>;
  const siteMasters={...generated.masters};
  if(q.referenceSiteUsePolicy){
   siteMasters.reference=await referenceSiteMasters(q.referenceSiteUsePolicy,p.branches.reference.liberty,generated.masters.reference,generated.catalog.branches.reference.roles);
   await publish(outputRoot,'reference-site-policy',{config:q.referenceSiteUsePolicy,selectedLiberty:p.branches.reference.liberty,fullMasters:generated.masters.reference,selectedMasters:siteMasters.reference},active);
  }
  for(const branch of branches)geometryCatalog[branch]=await publish(outputRoot,'geometry-catalog-'+branch,{schemaVersion:'acg.geometry-catalog.v1',candidateMasters:siteMasters[branch]},active);
  const outputs=await prepareCandidateSitePdn({repos,storage,registry:managedSite.registry,owner:row.owner_id,qualification:row.id,token:managedSite.token,fence:managedSite.fence,config:q.sitePdnRuntime,technologyLef:q.policies.technologyLef,commonGds:p.common.gds,catalog:geometryCatalog,branches:p.branches,masters:siteMasters,placement:fixturePolicy,active,signal,cancelJob:managedSite.cancelJob});
  sitePdnRegistries={} as Record<'reference'|'treatment',AcgPairFile>;
  for(const branch of branches){
   const outcome=outputs[branch];
   if('failedStage' in outcome){
    delete evidence[branch].sitePdn;
    sitePdnRegistries[branch]=await publish(outputRoot,'site-pdn-empty-'+branch,{schemaVersion:'acg.site-pdn-producer-registry.v1',records:[]},active);
   }else{
    sitePdnRegistries[branch]=outcome.registryRef;
    evidence[branch]={...evidence[branch],sitePdn:{kind:'workflow-site-pdn.v1',request:outcome.request,...(branch==='reference'&&q.referenceSiteUsePolicy?{usePolicy:q.referenceSiteUsePolicy}:{})}};
   }
  }
 }
 const admission=await publish(outputRoot,'admission',{schemaVersion:'acg.paired-research-admission.v1',plan:candidate.qualificationPlan,scope:{kind:'fixed-research-vector',vector,...scope},policies:q.policies,verifierSources:q.sources.slice(1),branches:Object.fromEntries(branches.map(branch=>[branch,{...p.branches[branch],capabilities:{...evidence[branch],selectedInterface:{kind:'selected-interface.v1',masters:generated.masters[branch]}}}]))},active);
 const context:ResearchVerificationContext={admission,python:q.python,verifier:q.sources[1]!,...(q.physicalRegistry?{physicalRegistry:q.physicalRegistry}:{}),...(characterizationRegistry?{characterizationRegistry}:{}),...(geometryRegistry?{geometryRegistry}:{}),...(sitePdnRegistries?{sitePdnRegistries,sitePdnSources:q.sitePdnSources!}:{})};
 const verification=await verifyResearchAdmission(candidate.qualificationPlan,context);
 await loadCandidateConfiguration(snapshot.config);await loadCandidatePlan(candidate.manifest);
 if((q.workflowCharacterization||q.workflowGeometry)&&canonical(await resolveCandidateWorkflowInputs(repos,storage!,row.owner_id,request.workflowIds,template!.nativeProfiles))!==canonical(snapshot.selection))throw Error('Workflow characterization authority changed');
 if(!active()||new CandidateRepository(repos).get(row.owner_id,row.candidate_id)?.snapshot_sha256!==c.snapshot_sha256)throw Error('Qualification authority changed');
 const verificationRef=await publish(outputRoot,'verification',verification,active);
 const manifestRef=await publish(outputRoot,'qualification-package',{schemaVersion:'acg.candidate-qualification-package.v1',candidateId:c.id,snapshotSha256:c.snapshot_sha256,config:snapshot.config,candidateManifest:candidate.manifest,supportRequest:input,catalog,vector,admission,verification:verificationRef,eligibleForFlow:false},active);
 const checks=await candidatePublicChecks(verification,snapshot.selection,p.branches.treatment.liberty);
 if(treatmentMeasurementFailure){
  const i=checks.findIndex(check=>check.branch==='treatment'&&check.capability==='measuredCharacterization');
  if(verification.available||checks[i]?.status!=='missing')throw Error('Rejected measurement unexpectedly verified');
  checks[i]=qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',status:'mismatch',reason:treatmentMeasurementFailure});
 }
 return {checks,result:{manifestRef,candidateManifest:candidate.manifest,planRef:candidate.stagedPlan,qualificationPlanRef:candidate.qualificationPlan,verificationRef,context,snapshotSha256:c.snapshot_sha256}};
}
export type QualifiedCandidateResolution={available:false;candidateId:string;checks:AcgCandidateQualificationCheck[]}|{available:true;candidateId:string;qualificationId:string;manifestRef:AcgPairFile;planRef:AcgPairFile;qualificationPlanRef:AcgPairFile;verificationRef:AcgPairFile};
export async function resolveQualifiedCandidate(repos:Repositories,ownerId:string,candidateId:string):Promise<QualifiedCandidateResolution>{
 const candidates=new CandidateRepository(repos),c=candidates.get(ownerId,candidateId);if(!c||!candidateAuthorized(repos,ownerId))throw Error('Candidate unavailable');
 const qr=new CandidateQualificationRepository(repos),row=qr.latest(ownerId,candidateId);
 const current=row?qr.view(row):null;
 if(!row||!current?.available||c.status!=='constructed')return {available:false,candidateId,checks:current?.checks??missingQualification()};
 const original=JSON.stringify(row),r=JSON.parse(row.result_json!);
 if(r.snapshotSha256!==c.snapshot_sha256)throw Error('Candidate qualification changed');
 const snapshot=JSON.parse(c.snapshot_json) as CandidateSnapshot;await loadCandidateConfiguration(snapshot.config);
 const packageValue=JSON.parse((await verifiedFile(r.manifestRef)).toString('utf8')),candidate=await loadCandidatePlan(r.candidateManifest);
 if(packageValue.candidateId!==candidateId||packageValue.snapshotSha256!==c.snapshot_sha256||canonical(packageValue.candidateManifest)!==canonical(r.candidateManifest)||canonical(packageValue.verification)!==canonical(r.verificationRef)||canonical(candidate.stagedPlan)!==canonical(r.planRef)||canonical(candidate.qualificationPlan)!==canonical(r.qualificationPlanRef))throw Error('Candidate qualification binding differs');
 const verification=JSON.parse((await verifiedFile(r.verificationRef)).toString('utf8')) as ResearchVerification;
 const replay=await verifyResearchAdmission(candidate.qualificationPlan,r.context);
 if(!replay.available||canonical(replay)!==canonical(verification)||JSON.stringify(qr.latest(ownerId,candidateId))!==original||!candidateAuthorized(repos,ownerId))return {available:false,candidateId,checks:await candidatePublicChecks(replay,snapshot.selection,(await loadPairedIbexPlan(candidate.qualificationPlan)).branches.treatment.liberty)};
 return {available:true,candidateId,qualificationId:row.id,manifestRef:r.candidateManifest,planRef:r.planRef,qualificationPlanRef:r.qualificationPlanRef,verificationRef:r.verificationRef};
}
