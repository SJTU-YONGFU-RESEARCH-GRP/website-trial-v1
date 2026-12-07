import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import {afterEach,describe,expect,it,vi} from 'vitest';
import Fastify from 'fastify';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {StorageService} from '../../server/app/storage/storage.ts';
import {ModuleRegistry} from '../../server/app/modules/registry.ts';
import {AcgPairedIbexRepository} from '../../server/modules/acgCellgen/pairedRepository.ts';
import {PairedIbexCoordinator} from '../../server/modules/acgCellgen/pairedCoordinator.ts';
import {registerAcgCellgenRoutes} from '../../server/modules/acgCellgen/routes.ts';
import type {ModuleAdapterV1} from '../../shared/contracts/v1.ts';
const f=vi.hoisted(()=>({availability:vi.fn(),runtime:vi.fn(),candidate:vi.fn(),stagedFactory:vi.fn(async()=>({runtime:()=>({}),finalizer:()=>({})}))}));
vi.mock('../../server/modules/acgCellgen/candidateQualification.ts',()=>({resolveQualifiedCandidate:f.candidate}));
vi.mock('../../server/modules/acgCellgen/stagedProductionFactory.ts',()=>({prepareStagedWorkerDependencies:f.stagedFactory}));
vi.mock('../../server/modules/acgCellgen/pairedPlan.ts',async original=>({...await original<typeof import('../../server/modules/acgCellgen/pairedPlan.ts')>(),pairedIbexAvailability:f.availability}));
vi.mock('../../server/modules/acgCellgen/pairedRuntimeConfig.ts',()=>({loadPairedRuntimeConfig:f.runtime}));
const actual=await vi.importActual<typeof import('../../server/modules/acgCellgen/pairedPlan.ts')>('../../server/modules/acgCellgen/pairedPlan.ts');
afterEach(()=>{vi.unstubAllEnvs();vi.restoreAllMocks();});
async function fixture(ready=false){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'paired-submit-')),db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db),storage=new StorageService(path.join(root,'storage'));await storage.initialize();
 const owner=repos.users.create({username:'paired-owner',password:'test password',allowedModules:['acg','dtco']}),other=repos.users.create({username:'paired-other',password:'test password',allowedModules:['acg','dtco']}),restricted=repos.users.create({username:'paired-restricted',password:'test password',allowedModules:['acg']});
 const session=repos.sessions.create(owner.id,1),foreign=repos.sessions.create(other.id,1),denied=repos.sessions.create(restricted.id,1);
 const write=async(name:string,value:unknown)=>{const filename=path.join(root,name),bytes=JSON.stringify(value);await fs.writeFile(filename,bytes);return{path:filename,sha256:createHash('sha256').update(bytes).digest('hex')};};
 const asset=await write('asset.json',{fixture:'synthetic, not qualified'}),plan=await write('plan.json',{schemaVersion:'acg.paired-ibex-plan.v1',common:Object.fromEntries(['rtl','sdc','toolchain','flow','technology','gds','masterList','activity'].map(k=>[k,asset])),branches:{reference:{liberty:asset,lef:asset},treatment:{liberty:asset,lef:asset}}});
 const config=await write('config.json',{schemaVersion:'acg.paired-runtime-config.v1',plan});
 vi.stubEnv('EDA_ACG_PAIRED_CONFIG_PATH',config.path);vi.stubEnv('EDA_ACG_PAIRED_CONFIG_SHA256',config.sha256);
 f.availability.mockReset();f.runtime.mockReset();f.availability.mockImplementation(actual.pairedIbexAvailability);
 // Ready is a test-only dependency fixture. No production qualifier or native adapter is enabled.
 if(ready)f.availability.mockResolvedValue({available:true,reasons:[],planSha256:plan.sha256});
 f.runtime.mockResolvedValue({planSha256:plan.sha256,python:{path:'/test-only/python'}});
 const tool=repos.tools.save({toolId:'acg-paired-python',moduleId:'acg-paired-ibex',adapterId:'test-only',adapterVersion:'1',enabled:true,rootPath:null,executablePath:'/test-only/python',interpreterPath:null,entryPoint:null,workingDirectory:null,timeoutSeconds:1,maxConcurrency:1,environment:{},environmentNames:[],versionProbeArgv:[]});repos.tools.addHealth({id:randomUUID(),toolConfigurationId:tool.id,status:'healthy',version:null,checkedAt:new Date().toISOString(),durationMs:0,message:'test only',missingDependencies:[],selfTestPassed:true});
 const app=Fastify();app.decorateRequest('edaUser',null);app.decorateRequest('edaCsrfHash',null);app.addHook('onRequest',async req=>{const s=repos.sessions.resolve(String(req.headers['x-session']??''));req.edaUser=s?.user??null;req.edaCsrfHash=s?.csrfTokenHash??null;});registerAcgCellgenRoutes(app,repos,storage);
 const headers=(s=session)=>({'x-session':s.sessionId,'x-csrf-token':s.csrfToken}),payload={planSha256:plan.sha256,idempotencyKey:'paired-request-key-0001'};
 const submit=(p:object=payload,s=session)=>app.inject({method:'POST',url:'/api/acg-cellgen/paired-runs',headers:headers(s),payload:p});
 return {root,db,repos,storage,owner,other,session,foreign,denied,plan,config,tool,app,headers,payload,submit,close:async()=>{await app.close();db.close();const unlock=async(p:string):Promise<void>=>{const st=await fs.lstat(p);if(st.isDirectory()){await fs.chmod(p,0o700);for(const entry of await fs.readdir(p))await unlock(path.join(p,entry));}};await unlock(root);await fs.rm(root,{recursive:true,force:true});}};
}
describe('authenticated paired submission via the existing journal',()=>{
 it('reports real unavailable qualification and creates no run, child or queue entry',async()=>{
  const x=await fixture();try{
   const r=await x.app.inject({method:'GET',url:'/api/acg-cellgen/paired-options',headers:x.headers()});expect(r.json().data).toMatchObject({available:false,planSha256:x.plan.sha256});expect(r.body).toContain('Qualified support');expect(r.body).not.toContain(x.root);
   expect((await x.submit()).statusCode).toBe(409);expect(f.runtime).not.toHaveBeenCalled();
   for(const table of ['acg_paired_ibex_runs','acg_paired_ibex_branches','jobs'])expect(x.db.sqlite.prepare(`SELECT COUNT(*) AS n FROM ${table}`).get()).toEqual({n:0});
   vi.stubEnv('EDA_ACG_PAIRED_CONFIG_PATH','');vi.stubEnv('EDA_ACG_PAIRED_CONFIG_SHA256','');expect((await x.app.inject({method:'GET',url:'/api/acg-cellgen/paired-options',headers:x.headers()})).json().data.reasons[0]).toContain('No administrator-pinned');
  }finally{await x.close();}
 });
 it('enforces auth, both module permissions, CSRF and strict plan-only payloads',async()=>{
  const x=await fixture(true);try{
   expect((await x.app.inject({method:'POST',url:'/api/acg-cellgen/paired-runs',payload:x.payload})).statusCode).toBe(401);
   expect((await x.submit(x.payload,x.denied)).statusCode).toBe(403);
   expect((await x.app.inject({method:'POST',url:'/api/acg-cellgen/paired-runs',headers:{...x.headers(),'x-csrf-token':'wrong'},payload:x.payload})).statusCode).toBe(403);
   for(const p of [{...x.payload,qualified:true},{...x.payload,path:'/tmp/evil'},{...x.payload,idempotencyKey:'short'}])expect((await x.submit(p)).statusCode).toBe(400);
   expect((await x.submit({...x.payload,planSha256:'0'.repeat(64)})).statusCode).toBe(409);
   expect(x.db.sqlite.prepare('SELECT COUNT(*) n FROM jobs').get()).toEqual({n:0});
  }finally{await x.close();}
 });
 it('keeps retries owner-scoped and cancels the journal and its queued children',async()=>{
  const x=await fixture(true);try{
   expect((await x.app.inject({method:'GET',url:'/api/acg-cellgen/paired-options',headers:x.headers()})).json().data.available).toBe(true);
   const first=await x.submit();expect(first.statusCode).toBe(200);const id=first.json().data.id;
   const [a,b]=await Promise.all([x.submit(),x.submit()]);expect([a.json().data.id,b.json().data.id]).toEqual([id,id]);
   expect((await x.submit({...x.payload,planSha256:'0'.repeat(64)})).statusCode).toBe(409);
   const other=await x.submit(x.payload,x.foreign);expect(other.json().data.id).not.toBe(id);
   expect((await x.app.inject({method:'POST',url:`/api/acg-cellgen/paired-runs/${id}/cancel`,headers:x.headers(x.foreign)})).statusCode).toBe(404);
   expect((await x.app.inject({method:'GET',url:`/api/acg-cellgen/paired-runs/${id}`,headers:x.headers(x.foreign)})).statusCode).toBe(404);
   const journal=new AcgPairedIbexRepository(x.repos,x.storage),child=journal.claim(x.owner.id,id,'reference')!;
   x.db.sqlite.prepare("UPDATE jobs SET status='queued' WHERE id=?").run(child.jobId);
   expect((await x.app.inject({method:'POST',url:`/api/acg-cellgen/paired-runs/${id}/cancel`,headers:x.headers()})).json().data.status).toBe('cancelled');
   expect(x.repos.jobs.get(child.jobId)?.status).toBe('cancelled');expect(journal.claim(x.owner.id,id,'treatment')).toBeNull();
   f.availability.mockResolvedValue({available:false,reasons:['now unavailable'],planSha256:x.plan.sha256});expect((await x.submit()).json().data).toMatchObject({id,status:'cancelled'});
  }finally{await x.close();}
 });
 it('dispatches an admitted test fixture through the real coordinator/prepare/enqueue lifecycle',async()=>{
  const x=await fixture(true);try{
   const id=(await x.submit()).json().data.id,journal=new AcgPairedIbexRepository(x.repos,x.storage),registry=new ModuleRegistry();
   const validate=vi.fn(async()=>({valid:true,errors:[],warnings:[]}));
   registry.register({moduleId:'acg-paired-ibex',validateDraft:validate,buildPlan:async()=>({schemaVersion:'eda.job-plan.v1',capabilityVersion:'test-only',sweep:null,warnings:[],steps:[{id:'test-only',name:'No native execution',description:'test',required:true,weight:1,inputRoles:[],outputRoles:[],process:null}]})} as unknown as ModuleAdapterV1);
   const prepare=vi.fn(async()=>({inputs:[{relativePath:'test.json',role:'test-only',content:'{}'}],parameters:{}}));
   const coordinator=new PairedIbexCoordinator(journal,x.storage,registry,{prepare,artifacts:async()=>[]},()=>true);
   await coordinator.tick(x.owner.id,id);
   expect(prepare).toHaveBeenCalledTimes(2);expect(validate).toHaveBeenCalledTimes(2);
   for(const branch of journal.branches(x.owner.id,id)){expect(branch.status).toBe('preparing');expect(x.repos.jobs.get(String(branch.job_id))?.status).toBe('queued');}
   expect(journal.get(x.owner.id,id)?.status).toBe('running');
  }finally{await x.close();}
 });
 it('fails closed if tool health or owner authorization changes during verification',async()=>{
  const x=await fixture(true);try{
   x.repos.tools.addHealth({id:randomUUID(),toolConfigurationId:x.tool.id,status:'unhealthy',version:null,checkedAt:'9999',durationMs:0,message:'test failure',missingDependencies:[],selfTestPassed:false});
   expect((await x.submit()).statusCode).toBe(409);
   f.availability.mockImplementation(async()=>{x.repos.users.patch(x.owner.id,{allowedModules:['acg']});return{available:true,reasons:[],planSha256:x.plan.sha256};});
   expect((await x.submit()).statusCode).toBe(403);
   expect(x.db.sqlite.prepare('SELECT COUNT(*) n FROM acg_paired_ibex_runs').get()).toEqual({n:0});
  }finally{await x.close();}
 });
 it('takes versioned admission context only from the pinned administrator config',async()=>{
  const x=await fixture(true);try{
   const file={path:'/test-only/pinned-python',sha256:'a'.repeat(64)},context={admission:{path:'/test-only/admission.json',sha256:'b'.repeat(64)},python:file,verifier:{path:'/test-only/research_admission.py',sha256:'c'.repeat(64)}};
   const configure=async(value:unknown)=>{const bytes=JSON.stringify(value);await fs.writeFile(x.config.path,bytes);vi.stubEnv('EDA_ACG_PAIRED_CONFIG_SHA256',createHash('sha256').update(bytes).digest('hex'));};
   const config={schemaVersion:'acg.paired-runtime-config.v2',plan:x.plan,python:file,closureRoot:'/test-only/immutable-closure',researchAdmission:context};await configure(config);
   const options=await x.app.inject({method:'GET',url:'/api/acg-cellgen/paired-options',headers:x.headers()});expect(options.json().data.available).toBe(true);expect(f.availability).toHaveBeenLastCalledWith(x.plan,context);
   expect((await x.submit({...x.payload,researchAdmission:context})).statusCode).toBe(400);expect((await x.submit()).statusCode).toBe(200);expect(f.availability).toHaveBeenLastCalledWith(x.plan,context);
   const physicalContext={...context,physicalRegistry:{path:'/test-only/platform-owned-registry.json',sha256:'d'.repeat(64)}};await configure({...config,researchAdmission:physicalContext});
   expect((await x.app.inject({method:'GET',url:'/api/acg-cellgen/paired-options',headers:x.headers()})).json().data.available).toBe(true);expect(f.availability).toHaveBeenLastCalledWith(x.plan,physicalContext);
   await configure({...config,researchAdmission:{...context,python:{...file,path:'/wrong/python'}}});expect((await x.app.inject({method:'GET',url:'/api/acg-cellgen/paired-options',headers:x.headers()})).json().data.available).toBe(false);
   await configure({...config,researchAdmission:undefined});expect((await x.submit({...x.payload,idempotencyKey:'new-request-key-0002'})).statusCode).toBe(409);
  }finally{await x.close();}
 });
});

it('atomically enrolls a staged submission and keeps retries isolated from legacy dispatch',async()=>{
 const x=await fixture(true);try{
  const put=async(name:string,value:string)=>{const p=path.join(x.root,name);await fs.writeFile(p,value);return {path:p,sha256:createHash('sha256').update(value).digest('hex')}};
  const a=await put('staged.dat','a'),rtl=await put('rtl.v','module top; endmodule'),sdc=await put('constraints.sdc','sdc'),rc=await put('rc.tcl','rc');
  const reference={liberty:await put('r.lib','r'),lef:await put('r.lef','r')},treatment={liberty:await put('t.lib','t'),lef:await put('t.lef','t')};
  const qual=await put('qual-stage.json',JSON.stringify({schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:a,sdc,toolchain:a,flow:a,technology:a,gds:a,masterList:a,activity:a},branches:{reference,treatment}}));
  const common={rtl:[rtl],top:'top',sdc,rc,activity:a,case:a,technologyLef:a,commonGds:a,toolchain:a,tracks:a,floorplanFixture:a,physicalSupport:a};
  const inputs={common,branches:{reference,treatment}},plan=await put('staged-plan.json',JSON.stringify({schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:qual,inputs}));
  const cfg=await put('staged-worker.json',JSON.stringify({schemaVersion:'acg.staged-worker-config.v2',submissionPlan:plan,inputs}));
  f.availability.mockResolvedValue({available:true,reasons:[],planSha256:qual.sha256});
  const ctx={admission:await put('research-admission','admission'),python:await put('research-python','python'),verifier:await put('research-verifier','verifier'),physicalRegistry:await put('research-registry','registry')};
  const journal=new AcgPairedIbexRepository(x.repos,x.storage),key='staged-request-key-001';
  const id=await journal.reserveStaged(x.owner.id,key,plan,cfg,ctx);
  expect(x.db.sqlite.prepare('SELECT submission_plan_sha256,dispatch_mode FROM acg_paired_staged_bindings WHERE run_id=?').get(id)).toEqual({submission_plan_sha256:plan.sha256,dispatch_mode:'staged-v1'});
  expect(x.db.sqlite.prepare('SELECT count(*) n FROM acg_paired_staged_enrollments WHERE run_id=?').get(id)).toEqual({n:1});
  expect(journal.claim(x.owner.id,id,'reference')).toBeNull();
  f.availability.mockResolvedValue({available:false,reasons:['revoked'],planSha256:qual.sha256});
  expect(await journal.reserveStaged(x.owner.id,key,plan,cfg,ctx)).toBe(id);
  await expect(journal.reserveStaged(x.owner.id,key,{...plan,sha256:'0'.repeat(64)},cfg,ctx)).rejects.toThrow(/conflict/);
  f.availability.mockImplementationOnce(async()=>{await fs.writeFile(qual.path,'mutated during admission');return {available:true,reasons:[],planSha256:qual.sha256};});
  await expect(journal.reserveStaged(x.owner.id,'staged-request-key-mutated',plan,cfg,ctx)).rejects.toThrow();
  expect(journal.findRequest(x.owner.id,'staged-request-key-mutated')).toBeNull();
  await fs.writeFile(qual.path,JSON.stringify({schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:a,sdc,toolchain:a,flow:a,technology:a,gds:a,masterList:a,activity:a},branches:{reference,treatment}}));
  for(const [name,ref] of Object.entries(ctx)){
   const original=await fs.readFile(ref.path);
   f.availability.mockImplementationOnce(async()=>{await fs.writeFile(ref.path,'changed after availability');return {available:true,reasons:[],planSha256:qual.sha256};});
   const requestKey='staged-mutated-'+name+'-0001';
   await expect(journal.reserveStaged(x.owner.id,requestKey,plan,cfg,ctx)).rejects.toThrow();
   expect(journal.findRequest(x.owner.id,requestKey)).toBeNull();
   await fs.writeFile(ref.path,original);
  }
  f.availability.mockResolvedValue({available:true,reasons:[],planSha256:qual.sha256});
  x.db.sqlite.exec("CREATE TRIGGER reject_binding BEFORE INSERT ON acg_paired_staged_bindings BEGIN SELECT RAISE(ABORT,'forced rollback'); END");
  await expect(journal.reserveStaged(x.owner.id,'staged-request-key-002',plan,cfg,ctx)).rejects.toThrow(/rollback/);
  expect(journal.findRequest(x.owner.id,'staged-request-key-002')).toBeNull();
  await fs.writeFile(cfg.path,'changed');
  await expect(journal.reserveStaged(x.owner.id,'staged-request-key-003',plan,cfg,ctx)).rejects.toThrow();
 }finally{await x.close()}
});

it('submits a bound staged plan through the real route and cancels before initialization',async()=>{
 const x=await fixture(true);try{
  const put=async(name:string,value:string|Buffer)=>{const p=path.join(x.root,name),b=Buffer.from(value);await fs.writeFile(p,b);return {path:p,sha256:createHash('sha256').update(b).digest('hex')}};
  const a=await put('x.dat','a'),rtl=await put('x.v','module top; endmodule'),sdc=await put('x.sdc','sdc'),rc=await put('x.tcl','rc');
  const reference={liberty:await put('sref.lib','r'),lef:await put('sref.lef','r')},treatment={liberty:await put('streat.lib','t'),lef:await put('streat.lef','t')};
  const qual=await put('stage-qual.json',JSON.stringify({schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:a,sdc,toolchain:a,flow:a,technology:a,gds:a,masterList:a,activity:a},branches:{reference,treatment}}));
  const inputs={common:{rtl:[rtl],top:'top',sdc,rc,activity:a,case:a,technologyLef:a,commonGds:a,toolchain:a,tracks:a,floorplanFixture:a,physicalSupport:a},branches:{reference,treatment}};
  const plan=await put('stage-plan.json',JSON.stringify({schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:qual,inputs}));
  const python=await put('stage-python','python'),cli=await put('stage-cli','cli'),controller=await put('stage-controller','controller'),supervisor=await put('stage-supervisor','supervisor'),launcher=await put('stage-launcher','launcher'),pool=await put('stage-pool','pool');
  const taskset=await fs.readFile('/usr/bin/taskset'),taskRef={path:'/usr/bin/taskset',sha256:createHash('sha256').update(taskset).digest('hex')};
  const worker=await put('stage-config.json',JSON.stringify({schemaVersion:'acg.staged-worker-config.v2',submissionPlan:plan,inputs,metadata:{python:python.path,pythonSha256:python.sha256,cli:cli.path,cliSha256:cli.sha256,commandRoot:x.root,closure:[controller]},dispatch:{python,supervisor,controller,launcher,closure:[taskRef],root:x.root},runRoot:x.root,resourcePool:pool}));
  const context={admission:a,python,verifier:a};const admin=await put('stage-admin.json',JSON.stringify({schemaVersion:'acg.paired-runtime-config.v2',plan:qual,python,closureRoot:x.root,researchAdmission:context}));
  vi.stubEnv('EDA_ACG_STAGED_CONFIG_PATH',worker.path);vi.stubEnv('EDA_ACG_STAGED_CONFIG_SHA256',worker.sha256);vi.stubEnv('EDA_ACG_PAIRED_CONFIG_PATH',admin.path);vi.stubEnv('EDA_ACG_PAIRED_CONFIG_SHA256',admin.sha256);
  f.availability.mockResolvedValue({available:true,reasons:[],planSha256:qual.sha256});
  const tool=x.repos.tools.save({...x.tool,id:undefined,toolId:'acg-paired-python',executablePath:python.path});x.repos.tools.addHealth({id:randomUUID(),toolConfigurationId:tool.id,status:'healthy',version:null,checkedAt:'9999',durationMs:0,message:'fixture',missingDependencies:[],selfTestPassed:true});
  const payload={planSha256:plan.sha256,idempotencyKey:'staged-route-request-01'},response=await x.submit(payload);expect(response.statusCode).toBe(200);const id=response.json().data.id;
  expect(x.db.sqlite.prepare('SELECT submission_plan_sha256 FROM acg_paired_staged_bindings WHERE run_id=?').get(id)).toEqual({submission_plan_sha256:plan.sha256});
  expect(f.stagedFactory).toHaveBeenCalled();
  const cancelled=await x.app.inject({method:'POST',url:`/api/acg-cellgen/paired-runs/${id}/cancel`,headers:x.headers()});expect(cancelled.json().data.status).toBe('cancelled');
  expect(x.db.sqlite.prepare('SELECT count(*) n FROM acg_paired_staged_runs WHERE run_id=?').get(id)).toEqual({n:0});
  vi.stubEnv('EDA_ACG_STAGED_CONFIG_PATH','');expect((await x.submit(payload)).json().data.id).toBe(id);
  vi.stubEnv('EDA_ACG_STAGED_CONFIG_PATH',worker.path);
  const submitted=await x.submit({...payload,idempotencyKey:'staged-route-request-02'});expect(submitted.statusCode).toBe(200);const second=submitted.json().data.id;
  const {StagedPlatformInitializer}=await import('../../server/modules/acgCellgen/stagedPlatformClient.ts');
  const bridge={command:async(operation:string,args:any,live:()=>boolean)=>{if(!live())throw Error('binding lost');const output=operation==='create_recipe'?args.output:path.join(args.output_root,'run.json');await fs.mkdir(path.dirname(output),{recursive:true});const bytes=Buffer.from(JSON.stringify(operation==='create_recipe'?{common:args.common,branches:args.branches,commonLockSha256:'a'.repeat(64)}:{recipe:args.recipe_ref}));await fs.writeFile(output,bytes);return {path:output,sha256:createHash('sha256').update(bytes).digest('hex')};}};
  const live=(owner:string,run:string)=>owner===x.owner.id&&run===second&&!!x.db.sqlite.prepare('SELECT 1 FROM acg_paired_staged_bindings WHERE run_id=? AND submission_plan_sha256=?').get(run,plan.sha256);
  const result=await new StagedPlatformInitializer(bridge as never,x.root,inputs,live,undefined,true).initialize(x.owner.id,second);
  expect(JSON.parse(await fs.readFile(result.recipe.path,'utf8'))).toMatchObject(inputs);expect(result.commonLockSha256).toBe('a'.repeat(64));
 }finally{await x.close()}
});

// The qualification resolver is injected only to exercise reservation mechanics; this is not scientific admission.
it('binds two server-resolved candidates to one operator and rejects substitution or changed proof',async()=>{
 const x=await fixture(true);try{
  const put=async(name:string,value:string)=>{const p=path.join(x.root,name);await fs.writeFile(p,value);return {path:p,sha256:createHash('sha256').update(value).digest('hex')}};
  const a=await put('c.dat','a'),rtl=await put('c.v','module top; endmodule'),sdc=await put('c.sdc','sdc'),rc=await put('c.tcl','rc'),ctx={admission:a,python:a,verifier:a};
  const cfg=await put('operator.json',JSON.stringify({schemaVersion:'acg.staged-worker-config.v3',metadata:{},dispatch:{},runRoot:x.root,resourcePool:a}));
  const checks=['reference','treatment'].flatMap(branch=>['selectedInterface','geometryPhysical','measuredCharacterization','sitePdn'].map(capability=>({branch,capability,status:'pass'})));
  const cases:any={};
  for(const n of ['one','two']){
   const ref={liberty:await put(n+'r.lib','r'),lef:await put(n+'r.lef','r')},treat={liberty:await put(n+'t.lib',n),lef:await put(n+'t.lef',n)};
   const qual=await put(n+'qual',JSON.stringify({schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:a,sdc,toolchain:a,flow:a,technology:a,gds:a,masterList:a,activity:a},branches:{reference:ref,treatment:treat}}));
   const inputs={common:{rtl:[rtl],top:'top',sdc,rc,activity:a,case:a,technologyLef:a,commonGds:a,toolchain:a,tracks:a,floorplanFixture:a,physicalSupport:a},branches:{reference:ref,treatment:treat}};
   const plan=await put(n+'plan',JSON.stringify({schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:qual,inputs})),manifest=await put(n+'manifest','manifest'),verification=await put(n+'verification','verification'),now=new Date().toISOString();
   x.db.sqlite.prepare("INSERT INTO acg_candidate_preparations(id,owner_id,request_key,request_json,snapshot_json,snapshot_sha256,status,created_at,updated_at) VALUES(?,?,?,?,?,?,'constructed',?,?)").run(n,x.owner.id,n,'{}','{}','a'.repeat(64),now,now);
   const result={candidateManifest:manifest,planRef:plan,qualificationPlanRef:qual,verificationRef:verification,context:ctx};
   x.db.sqlite.prepare("INSERT INTO acg_candidate_qualification(id,candidate_id,owner_id,request_key,status,checks_json,result_json,created_at,updated_at) VALUES(?,?,?,?,'checked',?,?,?,?)").run('q'+n,n,x.owner.id,n,JSON.stringify(checks),JSON.stringify(result),now,now);
   cases[n]={available:true,candidateId:n,qualificationId:'q'+n,manifestRef:manifest,planRef:plan,qualificationPlanRef:qual,verificationRef:verification};
  }
  f.candidate.mockImplementation(async(_repos:unknown,owner:string,id:string)=>owner===x.owner.id?cases[id]:{available:false});
  f.availability.mockResolvedValue({available:true,reasons:[]});
  const j=new AcgPairedIbexRepository(x.repos,x.storage),one=await j.reserveCandidateStaged(x.owner.id,'candidate-request-one','one',cfg),two=await j.reserveCandidateStaged(x.owner.id,'candidate-request-two','two',cfg);
  expect(one).not.toBe(two);expect(j.get(x.owner.id,one)?.plan_sha256).toBe(cases.one.planRef.sha256);expect(j.get(x.owner.id,two)?.plan_sha256).toBe(cases.two.planRef.sha256);
  expect(j.claim(x.owner.id,one,'reference')).toBeNull();
  await expect(j.reserveCandidateStaged(x.owner.id,'candidate-request-one','two',cfg)).rejects.toThrow(/conflict/);
  f.candidate.mockResolvedValue({available:false,candidateId:'one',checks:[]});expect(await j.reserveCandidateStaged(x.owner.id,'candidate-request-one','one',cfg)).toBe(one);
  f.candidate.mockResolvedValue(cases.one);f.availability.mockImplementationOnce(async()=>{await fs.writeFile(cases.one.verificationRef.path,'changed');return {available:true,reasons:[]};});
  await expect(j.reserveCandidateStaged(x.owner.id,'candidate-request-three','one',cfg)).rejects.toThrow();expect(j.findRequest(x.owner.id,'candidate-request-three')).toBeNull();
 }finally{await x.close();}
});
