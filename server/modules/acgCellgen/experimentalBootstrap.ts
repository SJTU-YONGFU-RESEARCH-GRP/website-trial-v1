import {validNfetVth0Scale} from './contracts.ts';
import type {ModuleAdapterV1} from '../../../shared/contracts/v1.ts';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {experimentalIdentity, catalogCellIdentity, catalogCellGenerationSource, loadAcgExperimentalCatalog} from './experimentalCatalog.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {createConfiguredAcgDiagnostic} from './diagnosticBootstrap.ts';
import {createConfiguredRetainedLayoutDiagnostic} from './retainedLayoutBootstrap.ts';
import type {AcgCoordinatorRuntime} from './coordinator.ts';

const canonical=(v:unknown):string=>Array.isArray(v)?`[${v.map(canonical).join(',')}]`:v && typeof v==='object'?`{${Object.keys(v).sort().map(k=>`${JSON.stringify(k)}:${canonical((v as Record<string,unknown>)[k])}`).join(',')}}`:JSON.stringify(v);

/** Explicitly configured, per-owner authorization. ACG access alone never grants this permission. */
export function experimentalOwnerAllowed(repos:Repositories,ownerId:string):boolean {
 const user=repos.users.get(ownerId);
 const ids=(process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS??'').split(',').filter(Boolean);
 return !!user?.enabled && !user.deletedAt && user.allowedModules.includes('acg') && ids.includes(ownerId);
}
export function experimentalCatalogRef():{path:string;sha256:string}|null {
 const p=process.env.EDA_ACG_EXPERIMENTAL_CATALOG_PATH,s=process.env.EDA_ACG_EXPERIMENTAL_CATALOG_SHA256;
 if(!p && !s)return null;
 if(!p || !s)throw new Error('Both experimental catalog path and hash are required');
 return {path:p,sha256:s};
}
/** Recompute the entire identity from the selected frozen profile on every dispatch. */
/** Retained sources have no container image or MR generation triplet and are never dispatchable. */
const isRetainedSource=(source:string):boolean=>source==='retained-derivative' || source==='retained-input' || source==='retained-layout';
export function experimentalSnapshotMatches(catalog:Awaited<ReturnType<typeof loadAcgExperimentalCatalog>>,raw:unknown):boolean {
 try {
  const snap=raw as {catalogSha256:string;configSha256:string;identity:ReturnType<typeof experimentalIdentity>};
  if(!snap || typeof snap!=='object' || Object.keys(snap).sort().join(',')!=='catalogSha256,configSha256,identity')return false;
  const scale=snap.identity.variables.vth0Scale;if(!validNfetVth0Scale(scale))return false;
  const cell=snap.identity.cellName;
  // Retained (non-native-MR) catalog cells have no container image or MR generation triplet and are
  // never dispatchable this round; a retained identity must never authorize an experimental stage.
  // Declared retained-layout cells with a bound diagnostic runtime configuration authorize by their catalog identity.
  const retainedRuntimeId=[...(catalog.cells?.values()??[])].find(entry=>entry.generationSource==='retained-layout' && !!entry.retainedLayout && entry.ref.sha256===snap.configSha256)?.id;
  if(retainedRuntimeId){try{const expected=catalogCellIdentity(catalog,retainedRuntimeId,snap.identity.variables.cell_height_tracks,scale,snap.identity.variables.tx_arrangement,snap.identity.variables.pin_access_count,snap.identity.variables.pin_offset_phase).identity;return snap.catalogSha256===catalog.catalogSha256 && canonical(snap.identity)===canonical(expected);}catch{return false;}}
  if([...(catalog.cells?.keys()??[])].some(id=>isRetainedSource(catalogCellGenerationSource(catalog,id)) && catalog.cells?.get(id)?.ref.sha256===snap.configSha256))return false;
  if([...(catalog.cells?.entries()??[])].some(([id,e])=>{try{return !isRetainedSource(catalogCellGenerationSource(catalog,id)) && e.ref.sha256===snap.configSha256 && snap.catalogSha256===catalog.catalogSha256 && canonical(snap.identity)===canonical(catalogCellIdentity(catalog,e.id,snap.identity.variables.cell_height_tracks,scale,snap.identity.variables.tx_arrangement,snap.identity.variables.pin_access_count,snap.identity.variables.pin_offset_phase).identity);}catch{return false;}}))return true;
  if(cell!=="sky130_inverter" && cell!=="sky130_fd_sc_hd__nand2_2")return false;
  const entry=cell==="sky130_inverter"?catalog.entries.get(snap.identity.variables.cell_height_tracks):catalog.arrangementEntry;
  return !!entry && snap.catalogSha256===catalog.catalogSha256 && snap.configSha256===entry.ref.sha256 && canonical(snap.identity)===canonical(experimentalIdentity(catalog,snap.identity.variables.cell_height_tracks,scale,cell,snap.identity.variables.tx_arrangement,snap.identity.variables.pin_access_count,snap.identity.variables.pin_offset_phase));
 }catch{return false;}
}
export async function createExperimentalAcgBootstrap(repos:Repositories,storage:StorageService):Promise<{adapters:ModuleAdapterV1[];runtime:AcgCoordinatorRuntime}|null>{
 const catalogRef=experimentalCatalogRef();if(!catalogRef)return null;
 const catalog=await loadAcgExperimentalCatalog(catalogRef,'/usr/bin/podman');
 const authorize=(ownerId:string,jobId:string):boolean=>{
  if(!experimentalOwnerAllowed(repos,ownerId))return false;
  const row=repos.database.sqlite.prepare("SELECT w.owner_id,w.status,w.cancel_requested,w.identity_json,s.status stage_status FROM acg_cellgen_stages s JOIN acg_cellgen_workflows w ON w.id=s.workflow_id WHERE s.job_id=?").get(jobId) as {owner_id:string;status:string;cancel_requested:number;identity_json:string;stage_status:string}|undefined;
  if(!row || row.owner_id!==ownerId || row.status!=='running' || row.cancel_requested || row.stage_status!=='preparing')return false;
  try {return experimentalSnapshotMatches(catalog,JSON.parse(row.identity_json));}catch{return false;}
 };
 const instances=new Map<string,NonNullable<Awaited<ReturnType<typeof createConfiguredAcgDiagnostic>>>>();
 // Only native-MR cell entries bind an acg.diagnostic-config.v1 snapshot. Retained cells carry an
 // acg.retained-cell-config.v1 (or no bound config) and are never dispatched, so they must not be
 // instantiated here; instantiating them would fail the whole bootstrap and take down the worker.
 const nativeCells=[...(catalog.cells?.entries()??[])].filter(([id])=>!isRetainedSource(catalogCellGenerationSource(catalog,id))).map(([,entry])=>entry);
 for(const entry of [...catalog.entries.values(),...(catalog.arrangementEntry?[catalog.arrangementEntry]:[]),...nativeCells]){
  const instance=await createConfiguredAcgDiagnostic(repos,storage,{ref:entry.ref,authorize});if(!instance)throw new Error('Experimental diagnostic unavailable');instances.set(entry.ref.sha256,instance);
 }
 for(const [,entry] of (catalog.cells?.entries()??[])){
  if(entry.generationSource!=='retained-layout' || !entry.retainedLayout)continue;
  const instance=await createConfiguredRetainedLayoutDiagnostic(repos,storage,{ref:entry.ref,authorize});instances.set(entry.ref.sha256,instance);
 }
 const select=async(ownerId:string,jobId:string)=>{
  await verifiedFile(catalogRef);
  if(!authorize(ownerId,jobId))throw new Error('Experimental workflow authorization denied');
  const row=repos.database.sqlite.prepare('SELECT w.identity_json FROM acg_cellgen_stages s JOIN acg_cellgen_workflows w ON w.id=s.workflow_id WHERE s.job_id=?').get(jobId) as {identity_json:string};
  const snapshot=JSON.parse(row.identity_json),instance=instances.get(snapshot.configSha256);if(!instance)throw new Error('Experimental snapshot unavailable');return instance;
 };
 const ids=instances.values().next().value!.adapters.map(a=>a.moduleId);
 const adapters:ModuleAdapterV1[]=ids.map(moduleId=>{
  const resolve=async(ownerId:string,jobId:string)=>{const instance=await select(ownerId,jobId);const adapter=instance.adapters.find(a=>a.moduleId===moduleId);if(!adapter)throw new Error('Experimental adapter unavailable');return adapter;};
  return {moduleId,async capabilities(){return [];},
   async validateDraft(c){return (await resolve(c.job.ownerId,c.job.id)).validateDraft(c);},
   async validate(c){return (await resolve(c.job.ownerId,c.job.id)).validateDraft(c);},
   async buildPlan(c){return (await resolve(c.job.ownerId,c.job.id)).buildPlan(c);},
   async executeStep(c){return (await resolve(c.job.ownerId,c.job.id)).executeStep(c);},
   async parseResult(c){return (await resolve(c.job.ownerId,c.job.id)).parseResult(c);},
   async publishResult(c,result){return (await resolve(c.job.ownerId,c.job.id)).publishResult(c,result);},
   async collectArtifacts(c){return (await resolve(c.job.ownerId,c.job.id)).collectArtifacts(c);}};
 });
 const runtime:AcgCoordinatorRuntime={
  async prepare(owner,id,stage){const row=repos.database.sqlite.prepare('SELECT job_id FROM acg_cellgen_stages WHERE id=? AND workflow_id=?').get(stage,id) as {job_id:string}|undefined;if(!row?.job_id)throw new Error('Experimental stage unavailable');return (await select(owner,row.job_id)).runtime.prepare(owner,id,stage);},
  async artifacts(owner,id,stage){const row=repos.database.sqlite.prepare('SELECT job_id FROM acg_cellgen_stages WHERE id=? AND workflow_id=?').get(stage,id) as {job_id:string}|undefined;if(!row?.job_id)throw new Error('Experimental stage unavailable');return (await select(owner,row.job_id)).runtime.artifacts(owner,id,stage);}
 };
 return {adapters,runtime};
}
