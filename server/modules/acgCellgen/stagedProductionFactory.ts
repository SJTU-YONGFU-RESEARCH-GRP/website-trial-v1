import {createHash} from 'node:crypto';
import {readFile,realpath} from 'node:fs/promises';
import {readFileSync,realpathSync,lstatSync} from 'node:fs';
import path from 'node:path';
import {StagedPlatformClient,StagedPlatformInitializer,type StagedPlatformPin,type StagedRecipeInputs} from './stagedPlatformClient.ts';
import {StagedPlatformRuntime} from './stagedPlatformRuntime.ts';
import {StagedFinalizer} from './stagedFinalizer.ts';
import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {canonical} from './pairedReports.ts';
import {StagedScientificVerifier} from './stagedScientificVerifier.ts';
import {StagedProductionDispatch} from './stagedProductionDispatch.ts';
import type {StagedJournal,HashedRef} from './stagedJournal.ts';

type DispatchPin=ConstructorParameters<typeof StagedProductionDispatch>[1];
/** Internal operator-owned configuration. Never populate this from an HTTP request. */
export type StagedProductionConfig=Readonly<{metadata:StagedPlatformPin;dispatch:DispatchPin;runRoot:string;inputs?:StagedRecipeInputs;resourcePool:HashedRef;submissionBinding?:Readonly<{plan:HashedRef;config:HashedRef}>;candidateBinding?:Readonly<{config:HashedRef}>}>;
const sha=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
function unchanged(ref:HashedRef):boolean {
 try{return path.isAbsolute(ref.path)&&path.normalize(ref.path)===ref.path&&realpathSync(ref.path)===ref.path&&!lstatSync(ref.path).isSymbolicLink()&&sha(readFileSync(ref.path))===ref.sha256;}catch{return false;}
}
export function bindingMatches(journal:StagedJournal,config:StagedProductionConfig,owner:string,id:string,checkFiles=true):boolean {
 const db=journal.pair.repos.database.sqlite,p=journal.pair.get(owner,id),b=db.prepare('SELECT * FROM acg_paired_staged_bindings WHERE run_id=?').get(id) as Record<string,unknown>|undefined,e=config.submissionBinding;
 if(config.candidateBinding){
  const c=db.prepare('SELECT * FROM acg_paired_staged_candidate_bindings WHERE run_id=?').get(id) as Record<string,unknown>|undefined;
  if(!p||!b||!c||b.dispatch_mode!=='staged-v1'||b.worker_config_path!==config.candidateBinding.config.path||b.worker_config_sha256!==config.candidateBinding.config.sha256||b.submission_plan_sha256!==p.plan_sha256||c.plan_sha256!==p.plan_sha256)return false;
  if(!checkFiles)return true;
  const candidate=db.prepare('SELECT status FROM acg_candidate_preparations WHERE id=? AND owner_id=?').get(String(c.candidate_id),owner) as {status:string}|undefined;
  return candidate?.status==='constructed'&&unchanged(config.candidateBinding.config)&&unchanged({path:String(c.manifest_path),sha256:String(c.manifest_sha256)})&&unchanged({path:String(c.plan_path),sha256:String(c.plan_sha256)})&&unchanged({path:String(c.verification_path),sha256:String(c.verification_sha256)});
 }
 return e?!!b&&b.dispatch_mode==='staged-v1'&&b.submission_plan_sha256===e.plan.sha256&&b.worker_config_path===e.config.path&&b.worker_config_sha256===e.config.sha256&&p?.plan_sha256===e.plan.sha256:!b;
}
/** Capacity one: the verified pool must admit CPU 11 alone. Activation remains an explicit worker decision. */
export async function prepareStagedProductionFactory(config:StagedProductionConfig):Promise<(journal:StagedJournal)=>StagedPlatformRuntime>{
 const pool=config.resourcePool;
 if(!pool||!path.isAbsolute(pool.path)||path.normalize(pool.path)!==pool.path||await realpath(pool.path)!==pool.path||!/^[a-f0-9]{64}$/.test(pool.sha256))throw Error('Invalid private resource pool');
 const bytes=await readFile(pool.path);if(sha(bytes)!==pool.sha256)throw Error('Private resource pool changed');
 const value=JSON.parse(bytes.toString('utf8')) as Record<string,unknown>;
 if(value.schemaVersion!=='acg.fresh-stage-resource-pool.v1'||value.threadsPerNative!==1||!Array.isArray(value.allowedCPUs)||!value.allowedCPUs.includes(11)||!Array.isArray(value.externalOwners))throw Error('Invalid CPU 11 resource policy');
 const excluded=new Set((value.externalOwners as Array<{cpu?:unknown}>).map(x=>x.cpu));
 if(value.allowedCPUs.filter(x=>!excluded.has(x)).length!==1||!value.allowedCPUs.includes(11)||excluded.has(11))throw Error('Resource pool must expose CPU 11 alone');
 if(!path.isAbsolute(config.runRoot)||path.normalize(config.runRoot)!==config.runRoot||await realpath(config.runRoot)!==config.runRoot)throw Error('Invalid private run root');
 return (journal:StagedJournal)=>{
 const client=new StagedPlatformClient(config.metadata);
 const live=(owner:string,id:string)=>{const p=journal.pair.get(owner,id);return bindingMatches(journal,config,owner,id)&&journal.ownsFence()&&journal.pair.authorized(owner)&&!!p&&!p.cancel_requested&&['queued','running'].includes(String(p.status));};

 const checkedInit={initialize:async(owner:string,id:string)=>{
  let selected=config.inputs;
  if(config.candidateBinding){
   if(!live(owner,id))throw Error('Staged candidate binding changed');
   const c=journal.pair.repos.database.sqlite.prepare('SELECT plan_path,plan_sha256 FROM acg_paired_staged_candidate_bindings WHERE run_id=?').get(id) as {plan_path:string;plan_sha256:string};
   const plan=await loadStagedSubmissionPlan({path:c.plan_path,sha256:c.plan_sha256});
   const pair=journal.pair.get(owner,id);
   if(!pair||canonical(JSON.parse(String(pair.plan_json)))!==canonical(plan)||!live(owner,id))throw Error('Staged candidate plan differs');
   selected=plan.inputs;
  }
  if(config.submissionBinding){
   if(!live(owner,id))throw Error('Staged submission binding changed');
   await verifiedFile(config.submissionBinding.config);
   const plan=await loadStagedSubmissionPlan(config.submissionBinding.plan);
   const pair=journal.pair.get(owner,id);
   if(!pair||canonical(JSON.parse(String(pair.plan_json)))!==canonical(plan)||canonical(plan.inputs)!==canonical(config.inputs)||!live(owner,id))throw Error('Staged plan or recipe differs');
  }
  if(!selected)throw Error('Staged inputs unavailable');
  return new StagedPlatformInitializer(client,config.runRoot,selected,live,pool,!!(config.submissionBinding||config.candidateBinding)).initialize(owner,id);
 }};
 return new StagedPlatformRuntime(journal,checkedInit,new StagedProductionDispatch(client,config.dispatch),(owner,id)=>bindingMatches(journal,config,owner,id),(owner,id)=>bindingMatches(journal,config,owner,id,false));
 };
}
export async function createStagedProductionRuntime(journal:StagedJournal,config:StagedProductionConfig):Promise<StagedPlatformRuntime>{
 return (await prepareStagedProductionFactory(config))(journal);
}

/** Private opt-in for a future fully qualified run; the registry may still report unavailable. */
export async function prepareStagedWorkerDependencies(config:StagedProductionConfig,repositories:import('../../app/db/repositories.ts').Repositories,storage:import('../../app/storage/storage.ts').StorageService):Promise<import('../../worker/index.ts').StagedWorkerDependencies>{
 const runtime=await prepareStagedProductionFactory(config);
 return {runtime,finalizer:(journal)=>new StagedFinalizer(repositories,storage,new StagedScientificVerifier(new StagedPlatformClient(config.metadata)),()=>journal.ownsFence(),(owner,id)=>bindingMatches(journal,config,owner,id))};
}
