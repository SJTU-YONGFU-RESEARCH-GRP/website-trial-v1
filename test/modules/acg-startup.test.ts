import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {afterEach,expect,it,vi} from 'vitest';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {loadStartupProfile,startupEnvironment,startupPhase,validateStartupEnvironment,type StartupProfile} from '../../server/worker/startupProfile.ts';
import {assertNoScheduledStartupWork,scheduledStartupWork} from '../../server/worker/startupGuard.ts';
import {WorkerSupervisor} from '../../server/worker/index.ts';
import {WorkerFence} from '../../server/worker/fence.ts';
import {StorageService} from '../../server/app/storage/storage.ts';
import {ModuleRegistry} from '../../server/app/modules/registry.ts';
import {loadConfig} from '../../server/app/config.ts';
const roots:string[]=[];
afterEach(async()=>{await Promise.all(roots.splice(0).map(r=>fs.rm(r,{recursive:true,force:true})));});
const hash=(b:string|Buffer)=>createHash('sha256').update(b).digest('hex');
async function fixture(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'acg-startup-'));roots.push(root);
 const storage=path.join(root,'storage');await fs.mkdir(storage);
 const db=new EdaDatabase(path.join(root,'database.sqlite'));db.migrate();
 const configs={} as StartupProfile['configs'];
 for(const [key,schema] of Object.entries({experimental:'acg.experimental-catalog.v1',candidate:'acg.candidate-config.v1',staged:'acg.staged-worker-config.v3',sitePdn:'acg.site-pdn-runtime.v1'})){
  const file=path.join(root,key+'.json'),bytes=JSON.stringify({schemaVersion:schema});await fs.writeFile(file,bytes);configs[key as keyof typeof configs]={path:file,sha256:hash(bytes)};
 }
 const profile:StartupProfile={schemaVersion:'acg.stack-startup.v1',environment:'development',storageRoot:storage,databasePath:path.join(root,'database.sqlite'),publicOrigin:'http://localhost:3000',experimentalOwners:['owner'],configs};
 const save=async(value:unknown=profile)=>{const file=path.join(root,'profile.json'),bytes=JSON.stringify(value);await fs.writeFile(file,bytes);return {path:file,sha256:hash(bytes)};};
 return {root,storage,db,profile,save};
}
it('uses one pinned API/worker environment while preserving unrelated site settings',async()=>{
 const f=await fixture();try{
  const p=await loadStartupProfile(await f.save()),env=startupEnvironment(p,{EDA_DTCO_SCAN_LOCK:'keep',EDA_ACG_CONCURRENCY:'3',EDA_ACG_DIAGNOSTIC_CONFIG:'old',EDA_ACG_PAIRED_CONFIG_PATH:'old',EDA_EMBED_WORKER:'1',VITE_SUPERVISE_BACKEND:'1'});
  expect(env).toMatchObject({EDA_DTCO_SCAN_LOCK:'keep',EDA_ACG_CONCURRENCY:'3',EDA_EMBED_WORKER:'0',VITE_SUPERVISE_BACKEND:'0',EDA_WORKER_REQUIRE_IDLE:'1',EDA_DATABASE_PATH:f.profile.databasePath,EDA_ACG_EXPERIMENTAL_OWNER_IDS:'owner'});
  expect(env.EDA_ACG_DIAGNOSTIC_CONFIG).toBeUndefined();expect(env.EDA_ACG_PAIRED_CONFIG_PATH).toBeUndefined();
  expect(env.EDA_ACG_STAGED_CONFIG_SHA256).toBe(p.configs.staged.sha256);expect(env.EDA_ACG_SITE_PDN_CONFIG).toBe(p.configs.sitePdn.path);validateStartupEnvironment(p);
 }finally{f.db.close();}
});
it('rejects modified refs, fragments, unknown keys, relative paths and symlink aliases',async()=>{
 const f=await fixture();try{
  const ref=await f.save();await expect(loadStartupProfile({...ref,sha256:'0'.repeat(64)})).rejects.toThrow(/hash/);
  await expect(loadStartupProfile(await f.save({...f.profile,extra:true}))).rejects.toThrow(/schema/);
  await expect(loadStartupProfile(await f.save({...f.profile,databasePath:'relative'}))).rejects.toThrow(/canonical/);
  const alias=path.join(f.root,'alias');await fs.symlink(f.profile.databasePath,alias);
  await expect(loadStartupProfile(await f.save({...f.profile,databasePath:alias}))).rejects.toThrow(/canonical/);
  const bytes=JSON.stringify({schemaVersion:'component.fragment'});await fs.writeFile(f.profile.configs.candidate.path,bytes);
  await expect(loadStartupProfile(await f.save({...f.profile,configs:{...f.profile.configs,candidate:{path:f.profile.configs.candidate.path,sha256:hash(bytes)}}}))).rejects.toThrow(/candidate schema/);
 }finally{f.db.close();}
});
function addOwner(db:EdaDatabase){return makeRepositories(db).users.create({username:'startup-owner',password:'test-password-only',allowedModules:['acg','dtco']}).id;}
function job(db:EdaDatabase,owner:string,id:string,status:string){
 db.sqlite.prepare("INSERT INTO jobs(id,owner_id,module_id,operation,workflow,status,input_manifest_json,parameters_json,capability_version,tool_configurations_json,tool_versions_json,plan_json,workspace_relative_path,progress,created_at,updated_at) VALUES(?,?,'dtco','test','test',?,'{}','{}','test','[]','{}','{}',?,0,'now','now')").run(id,owner,status,id);
}
it('allows draft, ready and terminal history but rejects actual queued/running work without mutation',async()=>{
 const f=await fixture();try{
  const owner=addOwner(f.db);for(const s of ['draft','ready','completed','failed','cancelled'])job(f.db,owner,s,s);
  expect(scheduledStartupWork(f.db.sqlite)).toEqual({});
  job(f.db,owner,'pending','queued');expect(()=>assertNoScheduledStartupWork(f.db.sqlite)).toThrow(/jobs=1/);
  expect(f.db.sqlite.prepare("SELECT status FROM jobs WHERE id='pending'").get()?.status).toBe('queued');
  f.db.sqlite.prepare("UPDATE jobs SET status='running' WHERE id='pending'").run();expect(scheduledStartupWork(f.db.sqlite)).toEqual({jobs:1});
 }finally{f.db.close();}
});
it('distinguishes paused staged history from ready automatically dispatched runs',async()=>{
 const f=await fixture();try{
  const owner=addOwner(f.db);
  f.db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES('r',?,'r','hash','{}','queued','now')").run(owner);
  job(f.db,owner,'controller','ready');
  f.db.sqlite.prepare("INSERT INTO acg_paired_staged_enrollments(run_id,controller_job_id,created_at) VALUES('r','controller','now')").run();
  f.db.sqlite.prepare("INSERT INTO acg_paired_staged_runs VALUES('r','{}','lock','{}','rtl-map','blocked','now','now')").run();
  expect(scheduledStartupWork(f.db.sqlite)).toEqual({});
  f.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='ready'").run();expect(scheduledStartupWork(f.db.sqlite)).toEqual({staged:1});
 }finally{f.db.close();}
});
it('blocks automatic interaction recovery but allows cell-only and cancelled parents',async()=>{
 const f=await fixture();try{
  const owner=addOwner(f.db);
  f.db.sqlite.prepare("INSERT INTO acg_interaction_submissions(id,owner_id,request_key,snapshot_json,snapshot_sha256,created_at) VALUES('p',?,'p','{}','hash','now')").run(owner);
  f.db.sqlite.prepare("INSERT INTO acg_interaction_workflows(submission_id,ordinal,request_key) VALUES('p',0,'child')").run();
  expect(scheduledStartupWork(f.db.sqlite)).toEqual({});
  f.db.sqlite.prepare('UPDATE acg_interaction_submissions SET snapshot_json=?').run(JSON.stringify({automation:{}}));expect(scheduledStartupWork(f.db.sqlite)).toEqual({interaction:1});
  f.db.sqlite.prepare("UPDATE acg_interaction_submissions SET cancel_requested=1").run();expect(scheduledStartupWork(f.db.sqlite)).toEqual({});
 }finally{f.db.close();}
});
it('blocks only schedulable library preparation states including recoverable blocked work',async()=>{
 const f=await fixture();try{
  const owner=addOwner(f.db);
  f.db.sqlite.prepare("INSERT INTO acg_library_preparations(id,owner_id,request_key,manifest_json,manifest_sha256,catalog_sha256,settings_json,status,created_at) VALUES('l',?,'l','{}','hash','hash','{}','ready-for-assembly','now')").run(owner);
  expect(scheduledStartupWork(f.db.sqlite)).toEqual({});
  f.db.sqlite.prepare('UPDATE acg_library_preparations SET settings_json=?').run(JSON.stringify({assembly:{}}));expect(scheduledStartupWork(f.db.sqlite)).toEqual({libraryPreparation:1});
  f.db.sqlite.prepare("UPDATE acg_library_preparations SET settings_json='{}'").run();
  for(const status of ['queued','running','cancelling']){f.db.sqlite.prepare('UPDATE acg_library_preparations SET status=?').run(status);expect(scheduledStartupWork(f.db.sqlite)).toEqual({libraryPreparation:1});}
  f.db.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked'").run();expect(scheduledStartupWork(f.db.sqlite)).toEqual({});
  f.db.sqlite.prepare("INSERT INTO acg_library_preparation_items(preparation_id,master,function_name,selector,status) VALUES('l','m','INV','selector','pending')").run();
  for(const status of ['pending','running']){f.db.sqlite.prepare('UPDATE acg_library_preparation_items SET status=?').run(status);expect(scheduledStartupWork(f.db.sqlite)).toEqual({libraryPreparation:1});}
  f.db.sqlite.prepare("UPDATE acg_library_preparations SET assembly_json='{}'").run();expect(scheduledStartupWork(f.db.sqlite)).toEqual({});
  f.db.sqlite.prepare("UPDATE acg_library_preparations SET assembly_json=NULL").run();
  for(const status of ['complete','unsupported','failed','cancelled']){f.db.sqlite.prepare('UPDATE acg_library_preparation_items SET status=?').run(status);expect(scheduledStartupWork(f.db.sqlite)).toEqual({});}
 }finally{f.db.close();}
});
it('runs idle guard under exclusive fence before recovery/token mutation and releases on refusal',async()=>{
 const f=await fixture(),repos=makeRepositories(f.db),storage=new StorageService(f.storage);await storage.initialize();
 const supervisor=new WorkerSupervisor(repos,new ModuleRegistry(),storage,loadConfig().queueConcurrency);
 const other=new WorkerFence(f.root,()=>{},'database.sqlite.worker.lock');let checked=false;
 try{
  const owner=addOwner(f.db);job(f.db,owner,'historical','running');
  await expect(supervisor.start(async()=>{checked=true;await expect(other.acquire()).rejects.toThrow(/fence/);assertNoScheduledStartupWork(f.db.sqlite);})).rejects.toThrow(/jobs=1/);
  expect(checked).toBe(true);expect(f.db.sqlite.prepare("SELECT status FROM jobs WHERE id='historical'").get()?.status).toBe('running');
  expect(f.db.sqlite.prepare("SELECT token FROM worker_fence_generation WHERE id=1").get()?.token).toBe('');
  await other.acquire();expect(other.isHeld()).toBe(true);
 }finally{await other.release();await supervisor.stop();f.db.close();}
});
it('check is a read-only subprocess and explicitly does not certify runtime admission',async()=>{
 const f=await fixture();try{
  const ref=await f.save(),before=await fs.readFile(f.profile.databasePath);
  const out=await promisify(execFile)(process.execPath,['--import','tsx','server/cli/acg-stack.ts','check',ref.path,ref.sha256],{cwd:path.resolve(import.meta.dirname,'../..'),env:{...process.env,EDA_EMBED_WORKER:'1'},timeout:10000});
  expect(JSON.parse(out.stdout)).toMatchObject({schemaVersion:'acg.stack-startup-check.v1',scheduledWork:{},deepRuntimeAdmission:'not-executed',activation:false,embeddedWorker:false});
  expect(await fs.readFile(f.profile.databasePath)).toEqual(before);
 }finally{f.db.close();}
});

it('uses the existing DTCO tick and passes the actual worker fence to preparation',async()=>{
 const f=await fixture(),repos=makeRepositories(f.db),storage=new StorageService(f.storage);await storage.initialize();
 const supervisor=new WorkerSupervisor(repos,new ModuleRegistry(),storage,loadConfig().queueConcurrency),events:string[]=[];
 let owns:()=>boolean=()=>false;
 await supervisor.configureLibraryPreparation(async live=>{owns=live;return {async tickAll(){expect(live()).toBe(true);events.push('library');}};});
 const spy=vi.spyOn(supervisor.acgCellgen,'tickAll').mockImplementation(async()=>{events.push('workflow');});
 try{
  expect(owns()).toBe(false);await supervisor.start(()=>assertNoScheduledStartupWork(f.db.sqlite));
  await vi.waitFor(()=>expect(events).toContain('workflow'),{timeout:1500,interval:10});
  expect(events.indexOf('library')).toBeLessThan(events.indexOf('workflow'));
  await expect(supervisor.configureLibraryPreparation(async()=>null)).rejects.toThrow(/before worker startup/);
  await supervisor.stop();expect(owns()).toBe(false);
 }finally{spy.mockRestore();await supervisor.stop();f.db.close();}
});

it('loads a real source-bound preparation recipe without a treatment baseline or inherited candidate fallback',async()=>{
 const f=await fixture();try{
  let n=0;const file=async(value:unknown)=>{const p=path.join(f.root,'recipe-'+n++),b=JSON.stringify(value);await fs.writeFile(p,b);return {path:p,sha256:hash(b)};};
  const data=await file({fixture:true}),reference={liberty:data,lef:data};
  const common={rtl:data,sdc:data,toolchain:data,flow:data,technology:data,activity:data};
  const execution={rtl:[data],top:'top',sdc:data,rc:data,activity:data,case:data,technologyLef:data,toolchain:data,tracks:data,floorplanFixture:data,physicalSupport:data};
  const prototype=await file({schemaVersion:'acg.research-library-prototype.v1',qualification:{common,reference},execution:{common:execution,reference}});
  const manifest=async(height:number)=>file({schemaVersion:'acg.research-library-manifest.v1',height,items:[{master:'inv',function:'INV',selector:'inverter'}]});
  const m7=await manifest(7),m9=await manifest(9);
  const point=(m:typeof data)=>({manifest:m,qualification:data,settings:{assembly:{expectedSite:'research',outputParent:f.root,gds:{python:data,sources:[data],timeoutMs:1000}},nativeProfiles:{}}});
  const recipe={schemaVersion:'acg.research-library-recipe.v1',groups:[{id:'research',label:'Research',points:{'h7-v095':point(m7),'h7-v105':point(m7),'h9-v095':point(m9),'h9-v105':point(m9)}}],prototype,referenceGds:[data],stagedConfig:f.profile.configs.staged};
  const recipeRef=await file(recipe),{candidate,...base}=f.profile.configs;
  const value={...f.profile,configs:{...base,researchLibraryRecipe:recipeRef}},saved=await f.save(value),p=await loadStartupProfile(saved);
  expect(candidate).toBeDefined();expect(startupPhase(p)).toBe('library-preparation');
  expect(startupEnvironment(f.profile,{EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH:'/stale'}).EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH).toBeUndefined();
  const env=startupEnvironment(p,{EDA_ACG_CANDIDATE_CONFIG_PATH:'/stale',EDA_ACG_CANDIDATE_CONFIG_SHA256:'old',EDA_DTCO_SCAN_LOCK:'keep'});
  expect(env.EDA_ACG_CANDIDATE_CONFIG_PATH).toBeUndefined();expect(env.EDA_ACG_CANDIDATE_CONFIG_SHA256).toBeUndefined();expect(env.EDA_DTCO_SCAN_LOCK).toBe('keep');expect(env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256).toBe(recipeRef.sha256);
  const out=await promisify(execFile)(process.execPath,['--import','tsx','server/cli/acg-stack.ts','check',saved.path,saved.sha256],{cwd:path.resolve(import.meta.dirname,'../..'),timeout:10000});expect(JSON.parse(out.stdout)).toMatchObject({startupPhase:'library-preparation',activation:false,deepRuntimeAdmission:'not-executed'});
  await expect(loadStartupProfile(await f.save({...value,configs:{...value.configs,candidate}}))).rejects.toThrow(/schema/);
  await expect(loadStartupProfile(await f.save({...value,configs:base}))).rejects.toThrow(/schema/);
  const mismatch=await file({...recipe,stagedConfig:data});await expect(loadStartupProfile(await f.save({...value,configs:{...base,researchLibraryRecipe:mismatch}}))).rejects.toThrow(/staged configuration differs/);
  const restored=await f.save(value);await fs.writeFile(m7.path,'changed');await expect(loadStartupProfile(restored)).rejects.toThrow(/hash|digest|mismatch/i);
 }finally{f.db.close();}
});

it('validates v2 experimental semantics through the actual catalog loader',async()=>{
 const f=await fixture();try{
  const file=f.profile.configs.experimental.path;
  const bytes=JSON.stringify({schemaVersion:'acg.experimental-catalog.v2',scope:'research-diagnostic-only',entries:[],cells:[]});
  await fs.writeFile(file,bytes);f.profile.configs.experimental={path:file,sha256:hash(bytes)};
  await expect(loadStartupProfile(await f.save())).rejects.toThrow('Invalid experimental catalog');
  const catalog=await import('../../server/modules/acgCellgen/experimentalCatalog.ts');
  const validate=vi.spyOn(catalog,'loadAcgExperimentalCatalog').mockResolvedValue({catalogSha256:hash(bytes),entries:new Map()});
  try{expect((await loadStartupProfile(await f.save())).configs.experimental).toEqual(f.profile.configs.experimental);expect(validate).toHaveBeenCalledWith(f.profile.configs.experimental,'/usr/bin/podman');}finally{validate.mockRestore();}
 }finally{f.db.close();}
});
