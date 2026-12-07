import {validNfetVth0Scale} from './contracts.ts';
import {createHash,randomUUID} from 'node:crypto';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {experimentalIdentity,catalogCellIdentity,type AcgExperimentalCatalog} from './experimentalCatalog.ts';
import {AcgWorkflowRepository} from './workflowRepository.ts';
import {resolveCandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
import {experimentalOwnerAllowed} from './experimentalBootstrap.ts';
import {assembleOwnedResearchLibrary,type ResearchLibraryAssemblyOptions} from './researchLibraryAssembly.ts';
import {parseLibraryRequirements,matchLibraryRequirements,type LibraryRequirements} from './libraryRequirements.ts';
import {candidateLibertyProjection} from './candidateAssembly.ts';

type Ref={path:string;sha256:string};
export type LibraryPreparationSettings={assembly?:{expectedSite:string;outputParent:string;gds:ResearchLibraryAssemblyOptions['gds']};scale:number;pinAccessCount:1|2;pinOffsetPhase:0|1;arrangement:'fold'|'interdigit';nativeProfiles:Record<string,Ref>;referenceLiberty?:Ref};
type Item={master:string;function:string;selector:string;sourceOfficialMaster?:string};
type Manifest={schemaVersion:'acg.research-library-manifest.v1'|'acg.research-library-requirements.v2'|'acg.research-library-requirements.v3';height:7|9;items:Item[];requirements?:LibraryRequirements};
const digest=(s:string|Buffer)=>createHash('sha256').update(s).digest('hex');
/** Raised when a catalog cell is registered but no platform generation producer exists for it. */
export const RETAINED_SOURCE_ISSUE='No platform generation producer for retained source (generation-source-missing)';
/**
 * Only `native-mr` catalog cells are dispatchable from the library preparation worker.
 * Retained entries (`retained-derivative`/`retained-input`) are registered evidence, not
 * platform producers, so they are terminal-blocked instead of reserving a workflow.
 */
function generationSourceOf(catalog:AcgExperimentalCatalog,id:string):'native-mr'|'retained-derivative'|'retained-input'|'retained-layout' {
 const entry=catalog.cells?.get(id) as unknown as {generationSource?:unknown;charCategory?:unknown}|undefined;
 if(!entry)return 'native-mr';
 const source=typeof entry.generationSource==='string'?entry.generationSource:'native-mr';
 if(source==='retained-derivative'||source==='retained-input'||source==='retained-layout')return source;
 return 'native-mr';
}
export function parseLibraryManifest(bytes:Buffer):Manifest {
 const raw=JSON.parse(bytes.toString('utf8'));
 if(raw?.schemaVersion==='acg.research-library-requirements.v2' || raw?.schemaVersion==='acg.research-library-requirements.v3'){const r=parseLibraryRequirements(bytes);return {schemaVersion:r.schemaVersion,height:r.height,items:[...r.items.map(i=>({master:i.id,function:i.function,selector:i.catalogEntry,sourceOfficialMaster:i.sourceOfficialMaster})),...r.unsupported.map(i=>({master:i.id,function:i.function,selector:'unsupported'}))],requirements:r};}
 const x=raw as Manifest;
 if(!x || Object.keys(x).sort().join(',')!=='height,items,schemaVersion' || x.schemaVersion!=='acg.research-library-manifest.v1' || ![7,9].includes(x.height) || !Array.isArray(x.items) || !x.items.length || x.items.length>64)throw Error('Invalid library manifest');
 for(const i of x.items)if(!i || Object.keys(i).sort().join(',')!=='function,master,selector' || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(i.master) || !/^[A-Za-z_][A-Za-z0-9_-]{0,63}$/.test(i.function) || !/^([A-Za-z_][A-Za-z0-9_-]{0,63})$/.test(i.selector))throw Error('Invalid library requirement');
 if(x.items.some(i=>(i.selector==='inverter' && i.function!=='INV') || (i.selector==='nand2' && i.function!=='NAND2')))throw Error('Function and workflow do not match');
 if(new Set(x.items.map(i=>i.master)).size!==x.items.length)throw Error('Duplicate required master');
 return x;
}
export function preparationSettled(current: {preparation: Record<string,unknown>; items: Record<string,unknown>[]}): boolean {
  const {status, assembly_json} = current.preparation;
  if (status === 'blocked') {
    return Boolean(assembly_json) || !current.items.some(item => item.status === 'pending' || item.status === 'running');
  }
  return status === 'constructed' || status === 'failed' || status === 'cancelled';
}

export function preparationSummary(id:string,p:{preparation:Record<string,unknown>;items:Record<string,unknown>[]}) {
  const status=String(p.preparation.status);
  const terminalBlock=status==='blocked' && Boolean(p.preparation.assembly_json);
  const issue=terminalBlock?'Library preparation could not verify its configured inputs or artifacts.':null;
  const items=p.items.map(i=>{
   // Older terminal preparations did not persist cancellation on the item itself.
   const stopped=(terminalBlock || status==='cancelled') && ['pending','running'].includes(String(i.status));
   return {master:String(i.master),function:String(i.function_name),status:stopped?'cancelled':String(i.status),
    issue:typeof i.issue==='string'?i.issue:stopped?'Preparation stopped before item completion.':null,
    childWorkflowId:typeof i.workflow_id==='string'?i.workflow_id:null};
  });
  return {issue,schemaVersion:'acg.library-preparation-view.v1' as const,id,status,assembly:status==='constructed'?'constructed':status==='ready-for-assembly'?'ready':'pending',items};
}

export function canPrepareResearchLibrary(repos:Repositories,owner:string,ownerAllowed:(id:string)=>boolean=id=>experimentalOwnerAllowed(repos,id)):boolean {
 const user=repos.users.get(owner);
 return Boolean(user?.enabled && !user.deletedAt && user.allowedModules.includes('acg') && user.allowedModules.includes('dtco') && ownerAllowed(owner));
}

/** Internal API: manifest ref and catalog are resolved exclusively from administrator configuration. */
export class LibraryPreparation {
 readonly workflows:AcgWorkflowRepository;
 constructor(readonly repos:Repositories,readonly storage:StorageService,private readonly ownerAllowed:(owner:string)=>boolean=owner=>experimentalOwnerAllowed(repos,owner)){this.workflows=new AcgWorkflowRepository(repos);}
 private authorize(owner:string):void{
  if(!canPrepareResearchLibrary(this.repos,owner,this.ownerAllowed)) throw Error('ACG and DTCO authorization required');
 }
 async create(owner:string,key:string,ref:Ref,catalog:AcgExperimentalCatalog,settings:LibraryPreparationSettings):Promise<string>{
  this.authorize(owner);
  if(!validNfetVth0Scale(settings.scale) || ![1,2].includes(settings.pinAccessCount) || ![0,1].includes(settings.pinOffsetPhase) || !['fold','interdigit'].includes(settings.arrangement) || !settings.nativeProfiles || typeof settings.nativeProfiles!=='object')throw Error('Invalid library settings');
  const settingsJson=JSON.stringify(settings);
  if(!/^[A-Za-z0-9_-]{16,128}$/.test(key))throw Error('Invalid request key');
  const bytes=await verifiedFile(ref),manifest=parseLibraryManifest(bytes),text=bytes.toString('utf8');
  if(manifest.requirements){if(!settings.referenceLiberty)throw Error('Reference Liberty required');await verifiedFile(settings.referenceLiberty);}
  if(digest(await verifiedFile(ref))!==ref.sha256)throw Error('Manifest changed');
  return this.repos.database.transaction(()=>{
   this.authorize(owner);
   const old=this.repos.database.sqlite.prepare('SELECT * FROM acg_library_preparations WHERE owner_id=? AND request_key=?').get(owner,key) as Record<string,unknown>|undefined;
   if(old){if(old.manifest_sha256!==ref.sha256 || old.catalog_sha256!==catalog.catalogSha256 || old.settings_json!==settingsJson)throw Error('Library idempotency conflict');return String(old.id);}
   const id=randomUUID();this.repos.database.sqlite.prepare("INSERT INTO acg_library_preparations(id,owner_id,request_key,manifest_json,manifest_sha256,catalog_sha256,settings_json,status,created_at) VALUES(?,?,?,?,?,?,?,'queued',?)").run(id,owner,key,text,ref.sha256,catalog.catalogSha256,settingsJson,new Date().toISOString());
   const add=this.repos.database.sqlite.prepare("INSERT INTO acg_library_preparation_items(preparation_id,master,function_name,selector,status) VALUES(?,?,?,?,'pending')");
   for(const i of manifest.items)add.run(id,i.master,i.function,i.selector);return id;
  });
 }
 get(owner:string,id:string){const p=this.repos.database.sqlite.prepare('SELECT * FROM acg_library_preparations WHERE owner_id=? AND id=?').get(owner,id);if(!p)return null;return {preparation:p,items:this.repos.database.sqlite.prepare('SELECT * FROM acg_library_preparation_items WHERE preparation_id=? ORDER BY master').all(id)};}
 view(owner:string,id:string){
  const p=this.get(owner,id);if(!p)return null;
  return preparationSummary(id,p);
 }
 async tick(owner:string,id:string,catalog:AcgExperimentalCatalog,live:()=>boolean):Promise<void>{
  if(!live())throw Error('Worker ownership lost');
  if(this.get(owner,id)?.preparation.status==='cancelling'){this.finishCancel(owner,id,live);return;}
  const guard=()=>{if(!live())throw Error('Worker ownership lost');this.authorize(owner);};guard();
  const current=this.get(owner,id);if(!current || !['queued','running','blocked'].includes(String(current.preparation.status)))return;
  if(current.preparation.catalog_sha256!==catalog.catalogSha256)throw Error('Catalog changed');
  const settings=JSON.parse(String(current.preparation.settings_json)) as LibraryPreparationSettings;
  const manifest=parseLibraryManifest(Buffer.from(String(current.preparation.manifest_json)));if(digest(String(current.preparation.manifest_json))!==current.preparation.manifest_sha256)throw Error('Manifest snapshot changed');
  for(const i of manifest.items){
   guard();
   const row=this.get(owner,id)?.items.find(x=>x.master===i.master);if(!row || row.status!=='pending')continue;
   if(i.selector==='unsupported' || (i.selector==='nand2' && manifest.height!==9)){
    this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='unsupported',issue='No supported generation source for requirement' WHERE preparation_id=? AND master=? AND status='pending'").run(id,i.master);continue;
   }
   const retainedLayout=generationSourceOf(catalog,i.selector)==='retained-layout' && !!catalog.cells?.get(i.selector)?.retainedLayout;
   if(i.selector!=='inverter' && i.selector!=='nand2' && generationSourceOf(catalog,i.selector)!=='native-mr' && !retainedLayout){
    this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='unsupported',issue=? WHERE preparation_id=? AND master=? AND status='pending'").run(RETAINED_SOURCE_ISSUE,id,i.master);continue;
   }
   let identity;let entry;try{if(i.selector==='inverter' || i.selector==='nand2'){identity=experimentalIdentity(catalog,manifest.height,settings.scale,i.selector==='inverter'?'sky130_inverter':'sky130_fd_sc_hd__nand2_2',settings.arrangement,settings.pinAccessCount,settings.pinOffsetPhase);entry=i.selector==='inverter'?catalog.entries.get(manifest.height):catalog.arrangementEntry;}else{const selected=catalogCellIdentity(catalog,i.selector,manifest.height,settings.scale,settings.arrangement,settings.pinAccessCount,settings.pinOffsetPhase);if((!manifest.requirements && selected.entry.master!==i.master) || selected.entry.function!==i.function)throw Error('Catalog requirement differs');identity=selected.identity;entry=selected.entry;}}catch{this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='unsupported',issue='Catalog lacks required supported workflow' WHERE preparation_id=? AND master=? AND status='pending'").run(id,i.master);continue;}
   if(!entry)throw Error('Missing catalog entry');
   const key='library_'+digest(id+'\0'+i.master)+(current.preparation.retry_used===1?'_retry':'');
   const binding={
    guard:()=>{guard();const p=this.get(owner,id);if(!p || !['queued','running','blocked'].includes(String(p.preparation.status)) || !p.items.some(x=>x.master===i.master && x.status==='pending'))throw Error('Library preparation no longer active');},
    bind:(workflow:string)=>{const result=this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET workflow_id=?,status='running' WHERE preparation_id=? AND master=? AND status='pending'").run(workflow,id,i.master);if(Number(result.changes)!==1)throw Error('Library binding lost');this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='running' WHERE id=? AND owner_id=? AND status='queued'").run(id,owner);}
   };
   const published=this.workflows.findPublished(owner,identity,entry.ref.sha256,catalog.catalogSha256);
   if(published){
    let verified=false;
    try{
     const selected=await resolveCandidateWorkflowInputs(this.repos,this.storage,owner,[published],settings.nativeProfiles);
     verified=selected.cells.length===1;
    }catch{guard();}
    if(verified){
     this.repos.database.transaction(()=>{binding.guard();binding.bind(published);});
     continue;
    }
   }
   this.workflows.reserve(owner,key,identity,entry.ref.sha256,catalog.catalogSha256,binding);
  }
  const latest=this.get(owner,id);if(!latest || !['queued','running','blocked'].includes(String(latest.preparation.status)))return;
  for(const item of latest.items){guard();if(item.status!=='running' || typeof item.workflow_id!=='string')continue;const w=this.workflows.get(owner,item.workflow_id);if(!w || ['failed','cancelled','interrupted'].includes(String(w.status))){this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='failed',issue='Child workflow failed or unavailable' WHERE preparation_id=? AND master=? AND status='running'").run(id,String(item.master));continue;}
   if(w.status==='awaiting-qualification')try{const selected=await resolveCandidateWorkflowInputs(this.repos,this.storage,owner,[item.workflow_id],settings.nativeProfiles);guard();if(selected.cells.length!==1)throw Error('Produced master differs from requirement');
    let proof:null|Record<string,unknown>=null;
    if(manifest.requirements){const req=manifest.requirements.items.find(r=>r.id===item.master);if(!req||!settings.referenceLiberty)throw Error('Requirement binding unavailable');const official=await candidateLibertyProjection(settings.referenceLiberty);guard();const singleton={...manifest.requirements,items:[req],unsupported:[]};const matched=await matchLibraryRequirements(singleton,[{requirementId:req.id,catalogEntry:req.catalogEntry,cell:selected.cells[0]!}],official.cells);guard();proof=matched[0] as unknown as Record<string,unknown>;}
    else if(selected.cells[0]!.masterName!==item.master)throw Error('Produced master differs from requirement');
    this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='complete',actual_master=?,binding_json=? WHERE preparation_id=? AND master=? AND status='running' AND workflow_id=? AND EXISTS(SELECT 1 FROM acg_library_preparations WHERE id=? AND owner_id=? AND status IN ('queued','running','blocked'))").run(selected.cells[0]!.masterName,proof?JSON.stringify(proof):null,id,String(item.master),item.workflow_id,id,owner);}catch{guard();this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='failed',issue='Workflow artifacts unavailable or inconsistent' WHERE preparation_id=? AND master=? AND status='running' AND EXISTS(SELECT 1 FROM acg_library_preparations WHERE id=? AND owner_id=? AND status IN ('queued','running','blocked'))").run(id,String(item.master),id,owner);}
  }
  guard();const final=this.get(owner,id);if(!final || !['queued','running','blocked'].includes(String(final.preparation.status)))return;
  const status=final.items.some(x=>['failed','unsupported'].includes(String(x.status)))?'blocked':final.items.every(x=>x.status==='complete')?'ready-for-assembly':'running';
  this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status=? WHERE id=? AND owner_id=? AND status IN ('queued','running','blocked')").run(status,id,owner);
 }
 async assemble(owner:string,id:string,live:()=>boolean,signal?:AbortSignal){
  const active=()=>live()&&!signal?.aborted&&this.get(owner,id)?.preparation.status==='ready-for-assembly'&&(()=>{try{this.authorize(owner);return true;}catch{return false;}})();
  if(!active())throw Error('Library assembly unavailable');const p=this.get(owner,id)!;
  const manifest=parseLibraryManifest(Buffer.from(String(p.preparation.manifest_json)));
  const expected=manifest.items.map(i=>i.master).sort();
  const workflowIds=p.items.map(i=>String(i.workflow_id)),requiredMasters=p.items.map(i=>String(manifest.requirements?i.actual_master:i.master));
  if(JSON.stringify(p.items.map(i=>String(i.master)).sort())!==JSON.stringify(expected))throw Error('Library requirements changed');
  if(p.items.some(i=>i.status!=='complete'||typeof i.workflow_id!=='string')||new Set(workflowIds).size!==workflowIds.length)throw Error('Library outputs incomplete');
  const settings=JSON.parse(String(p.preparation.settings_json)) as LibraryPreparationSettings;
  if(!settings.assembly)throw Error('Library assembly configuration unavailable');
  if(manifest.requirements){if(!settings.referenceLiberty)throw Error('Reference Liberty required');const selected=await resolveCandidateWorkflowInputs(this.repos,this.storage,owner,workflowIds,settings.nativeProfiles,'research-library');if(!active())throw Error('Library assembly fence lost');const official=await candidateLibertyProjection(settings.referenceLiberty);const bindings=p.items.map(i=>{const req=manifest.requirements!.items.find(r=>r.id===i.master),cell=selected.cells.find(c=>c.workflowId===i.workflow_id);if(!req||!cell||!i.binding_json)throw Error('Requirement binding missing');return {requirementId:req.id,catalogEntry:req.catalogEntry,cell};});const proof=await matchLibraryRequirements(manifest.requirements,bindings,official.cells);if(!active())throw Error('Library assembly fence lost');for(const row of p.items){const found=proof.find(x=>x.requirementId===row.master);if(!found||JSON.stringify(found)!==row.binding_json||found.masterName!==row.actual_master)throw Error('Requirement binding changed');}}

  const result=await assembleOwnedResearchLibrary(this.repos,this.storage,{...settings.assembly,outputName:`research-${id}`,ownerId:owner,workflowIds,requiredMasters,nativeProfiles:settings.nativeProfiles,ownsFence:active},signal);
  if(!active())throw Error('Library assembly fence lost');
  const changed=this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='constructed',assembly_json=? WHERE id=? AND owner_id=? AND status='ready-for-assembly'").run(JSON.stringify(result),id,owner);
  if(Number(changed.changes)!==1)throw Error('Library assembly fence lost');return result;
 }
 retryAssembly(owner:string,id:string):void {
  this.repos.database.transaction(()=>{
   this.authorize(owner);
   const row=this.get(owner,id);
   if(row?.preparation.status!=='blocked' || !row.preparation.assembly_json ||
      JSON.parse(String(row.preparation.assembly_json)).issue!=='Library assembly failed; check the configured inputs and generated artifacts.' ||
      !row.items.length || row.items.some(item=>item.status!=='complete' || !item.binding_json ||
       typeof item.workflow_id!=='string' || this.workflows.get(owner,item.workflow_id)?.status!=='awaiting-qualification'))
    throw Error('Completed library inputs required for assembly retry');
   this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='ready-for-assembly',assembly_json=NULL WHERE id=? AND owner_id=? AND status='blocked'").run(id,owner);
  });
 }
 canRetryCharacterizationTimeout(owner:string,id:string):boolean {
  this.authorize(owner);
  const row=this.get(owner,id);
  if(row?.preparation.status!=='blocked' || row.preparation.retry_used!==0 || row.preparation.assembly_json)return false;
  const unfinished=row.items.filter(item=>item.status!=='complete');
  return unfinished.length>0 && unfinished.every(item=>{
   if(item.status!=='failed' || item.issue!=='Child workflow failed or unavailable' || typeof item.workflow_id!=='string' ||
      this.workflows.get(owner,item.workflow_id)?.status!=='failed')return false;
   const failed=this.workflows.stages(owner,item.workflow_id).filter(stage=>stage.status==='failed');
   if(failed.length!==1 || failed[0]?.kind!=='char-bridge' || typeof failed[0].job_id!=='string')return false;
   const job=this.repos.jobs.get(failed[0].job_id);
   if(job?.status!=='failed' || job.error?.code!=='TOOL_TIMEOUT' || !job.error.retryable)return false;
   return this.repos.jobs.steps(job.id).some(step=>step.id===job.error?.stepId &&
     step.stepKey==='char-bridge' && step.status==='failed');
  });
 }
 retryStoppedPreparation(owner:string,id:string):void {
  this.repos.database.transaction(()=>{
   this.authorize(owner);
   const row=this.get(owner,id);
   const rejected=row?.items.filter(item=>item.status!=='complete') ?? [];
   if(row?.preparation.status==='blocked' && row.preparation.retry_used===0 && !row.preparation.assembly_json &&
      rejected.length && rejected.every(item=>item.status==='failed' && item.issue==='Workflow artifacts unavailable or inconsistent' &&
       typeof item.workflow_id==='string' && this.workflows.get(owner,item.workflow_id)?.status==='awaiting-qualification')){
    // Keep the published workflows. The coordinator must resolve all artifacts and match the requirements again.
    this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='running',issue=NULL WHERE preparation_id=? AND status='failed'").run(id);
    this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='running',retry_used=1 WHERE id=? AND owner_id=?").run(id,owner);
    return;
   }
   if(this.canRetryCharacterizationTimeout(owner,id)){
    this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='pending',workflow_id=NULL,issue=NULL WHERE preparation_id=? AND status='failed'").run(id);
    this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='queued',retry_used=1 WHERE id=? AND owner_id=?").run(id,owner);
    return;
   }
   if(row?.preparation.status!=='blocked' || row.preparation.retry_used!==0 ||
      !row.preparation.assembly_json || JSON.parse(String(row.preparation.assembly_json)).issue!=='Library preparation unavailable')
    throw Error('Preparation is ineligible for retry');
   const unfinished=row.items.filter(item=>item.status!=='complete');
   if(!unfinished.length || unfinished.some(item=>!['pending','running','cancelled'].includes(String(item.status)) ||
      (item.workflow_id && this.workflows.get(owner,String(item.workflow_id))?.status!=='cancelled')))
    throw Error('Preparation contains unresolved or failed children');
   this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='pending',workflow_id=NULL,issue=NULL WHERE preparation_id=? AND status!='complete'").run(id);
   this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='queued',assembly_json=NULL,retry_used=1 WHERE id=? AND owner_id=?").run(id,owner);
  });
 }
 fail(owner:string,id:string):void {
  const current=this.get(owner,id);if(!current || !['queued','running','blocked','ready-for-assembly'].includes(String(current.preparation.status)))return;
  for(const item of current.items)if(typeof item.workflow_id==='string' && item.status==='running')this.workflows.cancel(owner,item.workflow_id);
  this.repos.database.transaction(()=>{
   this.stopUnfinishedItems(id);
  this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked',assembly_json=? WHERE id=? AND owner_id=? AND status IN ('queued','running','blocked','ready-for-assembly')").run(JSON.stringify({issue:'Library preparation unavailable'}),id,owner);
  });
 }
 failAssembly(owner:string,id:string):void {
  this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked',assembly_json=? WHERE id=? AND owner_id=? AND status='ready-for-assembly'").run(JSON.stringify({issue:'Library assembly failed; check the configured inputs and generated artifacts.'}),id,owner);
 }
 cancel(owner:string,id:string):void {const p=this.get(owner,id);if(!p || !['queued','running','blocked','ready-for-assembly','cancelling'].includes(String(p.preparation.status)))return;
  this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='cancelling' WHERE id=? AND owner_id=? AND status IN ('queued','running','blocked','ready-for-assembly')").run(id,owner);
  this.finishCancel(owner,id,()=>true);
 }
 private stopUnfinishedItems(id:string):void{
  this.repos.database.sqlite.prepare("UPDATE acg_library_preparation_items SET status='cancelled',issue='Preparation stopped before item completion.' WHERE preparation_id=? AND status IN ('pending','running')").run(id);
 }
 private finishCancel(owner:string,id:string,live:()=>boolean):void {
  for(const i of (this.get(owner,id)?.items??[])){if(!live())throw Error('Worker ownership lost');if(typeof i.workflow_id==='string')this.workflows.cancel(owner,i.workflow_id);}
  if(!live())throw Error('Worker ownership lost');
  this.repos.database.transaction(()=>{
   this.stopUnfinishedItems(id);
  this.repos.database.sqlite.prepare("UPDATE acg_library_preparations SET status='cancelled' WHERE id=? AND owner_id=? AND status='cancelling'").run(id,owner);
  });
 }
}
