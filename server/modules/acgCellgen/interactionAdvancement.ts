import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {InteractionSubmissionRepository,digest,canonical} from './interactionSubmissionRepository.ts';
import {CandidateRepository,candidateAuthorized,candidateRequest} from './candidateRepository.ts';
import {CandidateQualificationRepository} from './candidateQualificationRepository.ts';
import {CandidateRepeatService,candidateRepeatKeys} from './candidateRepeat.ts';
import {AcgPairedIbexRepository} from './pairedRepository.ts';
import {AcgWorkflowRepository} from './workflowRepository.ts';
import {loadCandidateConfiguration} from './candidateConfig.ts';
import {resolveCandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {buildResearchLibraryBootstrap} from './researchLibraryBootstrap.ts';
import {LibraryPreparation,parseLibraryManifest} from './libraryPreparation.ts';
import {loadResearchLibraryRecipe} from './researchLibraryRecipe.ts';
import {experimentalCatalogRef} from './experimentalBootstrap.ts';
import {loadAcgExperimentalCatalog} from './experimentalCatalog.ts';
import {summarizeInteraction} from './interactionSummary.ts';
export const interactionLibraryKey=(id:string,ordinal:number)=>'il_'+digest(canonical({id,ordinal}));
export const interactionChildKeys=(id:string,ordinal:number)=>({candidate:'ic_'+digest(canonical({id,ordinal})),repeat:'ir_'+digest(canonical({id,ordinal}))});
type Slot={ordinal:number;request_key:string;workflow_id:string|null;candidate_id:string|null;qualification_id:string|null;repeat_first_run_id:string|null;repeat_second_run_id:string|null;phase:string;issues_json:string;result_json:string|null;research_bootstrap_json:string|null};
/** Stable keys also find children reserved immediately before a crash or parent cancellation. */
export function cancelInteractionChildren(repos:Repositories,storage:StorageService,owner:string,id:string):void {
 const parents=new InteractionSubmissionRepository(repos);if(!parents.get(owner,id))return;parents.recover(owner,id);
 const candidates=new CandidateRepository(repos),qualifications=new CandidateQualificationRepository(repos),paired=new AcgPairedIbexRepository(repos,storage),workflows=new AcgWorkflowRepository(repos);
 for(const slot of parents.slots(owner,id)){
  if(slot.workflow_id)workflows.cancel(owner,slot.workflow_id);
  const library=repos.database.sqlite.prepare('SELECT id FROM acg_library_preparations WHERE owner_id=? AND request_key=?').get(owner,interactionLibraryKey(id,slot.ordinal)) as {id:string}|undefined;
  if(library)new LibraryPreparation(repos,storage).cancel(owner,library.id);
  const keys=interactionChildKeys(id,slot.ordinal);
  const candidate=repos.database.sqlite.prepare('SELECT id FROM acg_candidate_preparations WHERE owner_id=? AND request_key=?').get(owner,keys.candidate) as {id:string}|undefined;
  if(candidate){candidates.cancel(owner,candidate.id);for(const q of qualifications.list(owner,candidate.id))qualifications.cancel(owner,q.id);}
  for(const key of candidateRepeatKeys(keys.repeat)){const run=paired.findRequest(owner,key);if(run)paired.cancel(owner,String(run.id));}
 }
}
export class InteractionAdvancement {
 constructor(private repos:Repositories,private storage:StorageService,private live:()=>boolean,private log:(e:unknown)=>void=()=>{}){}
 private slots(id:string):Slot[]{return this.repos.database.sqlite.prepare('SELECT * FROM acg_interaction_workflows WHERE submission_id=? ORDER BY ordinal').all(id) as Slot[];}
 async tick():Promise<void>{
  const parents=new InteractionSubmissionRepository(this.repos);
  const rows=this.repos.database.sqlite.prepare('SELECT id,owner_id FROM acg_interaction_submissions ORDER BY created_at,id').all() as {id:string;owner_id:string}[];
  for(const row of rows){
   if(!this.live())return;
   const parent=parents.get(row.owner_id,row.id)!,snapshot=parents.snapshot(parent);if(!snapshot.automation)continue;
   const active=()=>this.live()&&candidateAuthorized(this.repos,row.owner_id)&&!parents.get(row.owner_id,row.id)?.cancel_requested;
   if(!active()){cancelInteractionChildren(this.repos,this.storage,row.owner_id,row.id);continue;}
   for(const slot of this.slots(row.id)){
    if(!this.live())return;if(!active()){cancelInteractionChildren(this.repos,this.storage,row.owner_id,row.id);break;}
    // Older workers may have projected a partially blocked library as terminal.
    // Resume observation of its existing children only; do not retry terminal failures.
    const observingLibrary=slot.phase==='blocked' && 'kind' in snapshot.automation && !slot.candidate_id &&
     Boolean(this.repos.database.sqlite.prepare("SELECT 1 FROM acg_library_preparations p WHERE p.owner_id=? AND p.request_key=? AND p.status='blocked' AND p.assembly_json IS NULL AND EXISTS (SELECT 1 FROM acg_library_preparation_items i WHERE i.preparation_id=p.id AND i.status IN ('pending','running'))").get(row.owner_id,interactionLibraryKey(row.id,slot.ordinal)));
    if(['complete','blocked','failed','cancelled'].includes(slot.phase) && !observingLibrary)continue;
    try{await this.advance(row.owner_id,row.id,slot,active);}
    catch(error){if(!this.live())return;if(!active())cancelInteractionChildren(this.repos,this.storage,row.owner_id,row.id);else {this.log(error);this.save(row.id,slot.ordinal,{phase:'failed',issues_json:JSON.stringify([{code:'INTERACTION_ADVANCEMENT_FAILED',message:'Automatic handoff could not verify its frozen inputs. Ask an administrator to inspect this request.'}])},active);}}
   }
   if(!this.live())return;if(active()){const summary=summarizeInteraction(parent.snapshot_sha256,this.slots(row.id));if(summary)this.repos.database.sqlite.prepare('UPDATE acg_interaction_submissions SET summary_json=? WHERE id=? AND owner_id=? AND cancel_requested=0').run(canonical(summary),row.id,row.owner_id);}
  }
 }
 private save(id:string,ordinal:number,changes:Partial<Slot>,active:()=>boolean):void{
  if(!active())throw Error('Interaction cancelled or worker fence lost');
  const keys=Object.keys(changes);if(!keys.length)return;
  if(keys.some(k=>!['candidate_id','qualification_id','repeat_first_run_id','repeat_second_run_id','phase','issues_json','result_json','research_bootstrap_json'].includes(k)))throw Error('Invalid interaction update');
  this.repos.database.sqlite.prepare('UPDATE acg_interaction_workflows SET '+keys.map(k=>k+'=?').join(',')+' WHERE submission_id=? AND ordinal=?').run(...keys.map(k=>changes[k as keyof Slot]??null),id,ordinal);
 }
 private async advance(owner:string,id:string,slot:Slot,active:()=>boolean):Promise<void>{
  const check=()=>{if(!active())throw Error('Interaction cancelled or worker fence lost');};
  const parents=new InteractionSubmissionRepository(this.repos),snapshot=parents.snapshot(parents.get(owner,id)!),automation=snapshot.automation!;
  let configRef:{path:string;sha256:string},templateId:string,workflowIds:string[];
  if('kind' in automation){
   const recipe=await loadResearchLibraryRecipe(automation.recipeRef);check();
   if(recipe.stagedConfig.path!==automation.stagedConfigRef.path||recipe.stagedConfig.sha256!==automation.stagedConfigRef.sha256)throw Error('Research worker configuration changed');
   const point=snapshot.points[slot.ordinal],group=recipe.groups.find(g=>g.id===automation.groupId);if(!group)throw Error('Research recipe group missing');
   const definition=group.points[point.coordinate],catalogRef=experimentalCatalogRef();if(!catalogRef)throw Error('Experimental catalog unavailable');
   const catalog=await loadAcgExperimentalCatalog(catalogRef,'/usr/bin/podman');check();if(catalog.catalogSha256!==snapshot.catalogSha256)throw Error('Experimental catalog changed');
   const library=new LibraryPreparation(this.repos,this.storage),key=interactionLibraryKey(id,slot.ordinal);
   const manifestBytes=await verifiedFile(definition.manifest);check();
   const manifest=parseLibraryManifest(manifestBytes);
   let referenceLiberty:undefined|{path:string;sha256:string};
   if(manifest.requirements){const prototype=JSON.parse((await verifiedFile(recipe.prototype)).toString('utf8'));check();referenceLiberty=prototype.qualification.reference.liberty;await verifiedFile(referenceLiberty!);check();}
   const preparationId=await library.create(owner,key,definition.manifest,catalog,{...definition.settings,...(referenceLiberty?{referenceLiberty}:{}),scale:point.scale,pinAccessCount:snapshot.fixed.pinAccessCount,pinOffsetPhase:snapshot.fixed.pinOffsetPhase,arrangement:snapshot.fixed.txArrangement});
   if(!active()){library.cancel(owner,preparationId);check();}
   this.save(id,slot.ordinal,{phase:'library-preparation'},active);
   const state=library.get(owner,preparationId);if(!state)throw Error('Research preparation missing');
   // A missing requirement can block assembly while other cell workflows still run.
   // Keep the parent observable and cancellable until those children settle.
   if(state.preparation.status==='blocked' && !state.preparation.assembly_json && state.items.some(item=>['pending','running'].includes(String(item.status))))return;
   if(['failed','cancelled','blocked'].includes(String(state.preparation.status))){this.save(id,slot.ordinal,{phase:state.preparation.status==='cancelled'?'cancelled':'blocked'},active);return;}
   if(state.preparation.status!=='constructed')return;
   workflowIds=state.items.map(item=>String(item.workflow_id));
   if(state.items.some(item=>item.status!=='complete'||typeof item.workflow_id!=='string')||new Set(workflowIds).size!==workflowIds.length)throw Error('Research workflows incomplete');
   templateId='research-'+point.coordinate;
   let current=this.slots(id).find(s=>s.ordinal===slot.ordinal)!;
   let bootstrap=current.research_bootstrap_json?JSON.parse(current.research_bootstrap_json):null;
   if(!bootstrap){
    const settings=definition.settings.assembly;if(!settings)throw Error('Research assembly configuration missing');
    bootstrap=await buildResearchLibraryBootstrap({prototype:recipe.prototype,qualification:definition.qualification,referenceGds:recipe.referenceGds,
     assembly:JSON.parse(String(state.preparation.assembly_json)),expectedVariables:point.identity.variables,expectedSite:settings.expectedSite,nativeProfiles:definition.settings.nativeProfiles,
     templateId,label:group.label,gds:settings.gds,outputParent:settings.outputParent,outputName:'bootstrap-'+preparationId,ownsFence:active});check();
    this.save(id,slot.ordinal,{research_bootstrap_json:JSON.stringify(bootstrap)},active);
   }
   if(bootstrap.status!=='constructed'||bootstrap.eligible!==false||!bootstrap.candidateConfig||!bootstrap.manifest)throw Error('Research bootstrap unavailable');
   const bound=JSON.parse((await verifiedFile(bootstrap.manifest)).toString('utf8'));check();
   if(bound.schemaVersion!=='acg.research-library-bootstrap.v1'||bound.status!=='constructed'||bound.eligible!==false||
    canonical(bound.candidateConfig)!==canonical(bootstrap.candidateConfig)||canonical(bound.sources?.prototype)!==canonical(recipe.prototype)||
    canonical(bound.sources?.qualification)!==canonical(definition.qualification)||canonical(bound.sources?.referenceGds)!==canonical(recipe.referenceGds)||
    canonical(bound.sources?.expectedVariables)!==canonical(point.identity.variables)||canonical(bound.sources?.assembly)!==canonical(JSON.parse(String(state.preparation.assembly_json)).manifest))throw Error('Research bootstrap binding changed');
   configRef=bootstrap.candidateConfig;
  } else {
   parents.recover(owner,id);check();let current=this.slots(id).find(s=>s.ordinal===slot.ordinal)!;
   const workflows=new AcgWorkflowRepository(this.repos);
   if(!current.workflow_id){const point=snapshot.points[slot.ordinal];check();workflows.reserve(owner,current.request_key,point.identity,point.configSha256,snapshot.catalogSha256);check();parents.recover(owner,id);check();current=this.slots(id).find(s=>s.ordinal===slot.ordinal)!;}
   const workflow=current.workflow_id?workflows.get(owner,current.workflow_id):null;
   if(!workflow)return;
   if(['failed','interrupted','cancelled'].includes(String(workflow.status))){this.save(id,slot.ordinal,{phase:workflow.status==='cancelled'?'cancelled':'failed'},active);return;}
   if(workflow.status!=='awaiting-qualification')return;
   workflowIds=[String(workflow.id)];templateId=automation.templates[snapshot.points[slot.ordinal].coordinate];configRef=automation.candidateConfigRef;
  }
  const current=this.slots(id).find(s=>s.ordinal===slot.ordinal)!;
  const keys=interactionChildKeys(id,slot.ordinal),candidates=new CandidateRepository(this.repos),qualifications=new CandidateQualificationRepository(this.repos);
  const request=candidateRequest({templateId,workflowIds,idempotencyKey:keys.candidate});
  let candidate=candidates.existing(owner,request,null);check();
  if(!candidate){
   const config=await loadCandidateConfiguration(configRef);check();
   const template=config.templates.find(t=>t.id===request.templateId);if(!template)throw Error('Frozen interaction template missing');
   const selection=await resolveCandidateWorkflowInputs(this.repos,this.storage,owner,request.workflowIds,template.nativeProfiles);check();
   if(selection.profile!==template.profile)throw Error('Interaction candidate profile mismatch');
   candidate=candidates.reserve(owner,request,{config:configRef,selection,retryOf:null});check();
  }
  if(current.candidate_id&&current.candidate_id!==candidate.id)throw Error('Interaction candidate changed');
  this.save(id,slot.ordinal,{candidate_id:candidate.id,phase:'candidate'},active);
  if(['pending','failed','cancelled'].includes(candidate.status)){this.save(id,slot.ordinal,{phase:candidate.status==='cancelled'?'cancelled':'blocked',issues_json:candidate.issues_json},active);return;}
  if(candidate.status!=='constructed')return;
  check();const qualification=qualifications.reserve(owner,candidate.id,'automatic');check();
  if(current.qualification_id&&current.qualification_id!==qualification.id)throw Error('Interaction qualification changed');
  this.save(id,slot.ordinal,{qualification_id:qualification.id,phase:'qualification'},active);
  if(['failed','cancelled'].includes(qualification.status)||qualification.status==='checked'&&!qualifications.view(qualification).available){this.save(id,slot.ordinal,{phase:qualification.status==='cancelled'?'cancelled':'blocked',issues_json:JSON.stringify([{code:'CANDIDATE_QUALIFICATION_REQUIRED',message:'Candidate qualification has missing or unsupported checks. Review its saved checks before submitting a new request.'}])},active);return;}
  if(!qualifications.view(qualification).available)return;
  const repeat=new CandidateRepeatService(this.repos,this.storage);check();
  const journal=new AcgPairedIbexRepository(this.repos,this.storage),repeatKeys=candidateRepeatKeys(keys.repeat),first=journal.findRequest(owner,repeatKeys[0]),second=journal.findRequest(owner,repeatKeys[1]);
  const result=first&&second?await repeat.read(owner,candidate.id,String(first.id),active):await repeat.reserve(owner,keys.repeat,candidate.id,automation.stagedConfigRef,active);check();if(!result)throw Error('Interaction repeat missing');
  if(current.repeat_first_run_id&&current.repeat_first_run_id!==result.runIds[0]||current.repeat_second_run_id&&current.repeat_second_run_id!==result.runIds[1])throw Error('Interaction repeat changed');
  this.save(id,slot.ordinal,{repeat_first_run_id:result.runIds[0],repeat_second_run_id:result.runIds[1],phase:result.status==='completed'?'complete':['failed','cancelled'].includes(result.status)?result.status:'repeat',result_json:JSON.stringify(result)},active);
 }
}
