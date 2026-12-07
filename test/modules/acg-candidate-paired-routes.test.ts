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
  vi.stubEnv('EDA_ACG_STAGED_CONFIG_PATH',cfg.path);vi.stubEnv('EDA_ACG_STAGED_CONFIG_SHA256',cfg.sha256);
  const url='/api/acg-cellgen/candidates/one/paired-runs',payload={idempotencyKey:'candidate-http-request-one'};
  const send=(body:unknown=payload,headers=x.headers())=>x.app.inject({method:'POST',url,headers,payload:body as any});
  const hint=await x.app.inject({method:'GET',url:'/api/acg-cellgen/candidates/one/paired-options',headers:x.headers()});expect(hint.json().data).toEqual({candidateId:'one',available:true,reasons:[]});
  expect(f.candidate).not.toHaveBeenCalled(); // GET never replays expensive qualification.
  expect((await x.app.inject({method:'POST',url,payload})).statusCode).toBe(401);
  expect((await send(payload,x.headers(x.foreign))).statusCode).toBe(404);
  expect((await send(payload,x.headers(x.denied))).statusCode).toBe(403);
  expect((await send(payload,{...x.headers(),'x-csrf-token':'wrong'})).statusCode).toBe(403);
  for(const extra of [{path:'/evil'},{context:{}},{pass:true},{candidateId:'two'}])expect((await send({...payload,...extra})).statusCode).toBe(400);
  const response=await send();expect(response.statusCode).toBe(200);const result=response.json().data;
  expect(result).toMatchObject({status:'queued',planSha256:cases.one.planRef.sha256});
  expect((await send()).json().data.id).toBe(result.id);
  expect(x.db.sqlite.prepare('SELECT count(*) n FROM acg_paired_ibex_branches WHERE run_id=?').get(result.id)).toEqual({n:2});
  expect((await x.app.inject({method:'POST',url:'/api/acg-cellgen/candidates/two/paired-runs',headers:x.headers(),payload})).statusCode).toBe(409);
  f.candidate.mockResolvedValue({available:false,candidateId:'one',checks:[]});
  expect((await send({idempotencyKey:'candidate-http-request-two'})).statusCode).toBe(409);
  expect((await send()).json().data.id).toBe(result.id);
  f.candidate.mockResolvedValue(cases.one);
  f.availability.mockImplementationOnce(async()=>{
   x.db.sqlite.prepare("INSERT INTO acg_candidate_qualification(id,candidate_id,owner_id,request_key,status,created_at,updated_at) VALUES('recheck','one',?,'recheck','queued','2999','2999')").run(x.owner.id);
   return {available:true,reasons:[]};
  });
  expect((await send({idempotencyKey:'candidate-racing-recheck'})).statusCode).toBe(409);
  const pending=await x.app.inject({method:'GET',url:'/api/acg-cellgen/candidates/one/paired-options',headers:x.headers()});
  expect(pending.json().data.available).toBe(false);
  const resolver=await vi.importActual<typeof import('../../server/modules/acgCellgen/candidateQualification.ts')>('../../server/modules/acgCellgen/candidateQualification.ts');
  expect(await resolver.resolveQualifiedCandidate(x.repos,x.owner.id,'one')).toMatchObject({available:false});
  expect((await send()).json().data.id).toBe(result.id);
  x.db.sqlite.prepare("DELETE FROM acg_candidate_qualification WHERE id='recheck'").run();
  f.candidate.mockResolvedValue(cases.one);f.availability.mockImplementationOnce(async()=>{x.db.sqlite.prepare("UPDATE acg_candidate_qualification SET status='cancelled' WHERE id='qone'").run();return {available:true,reasons:[]};});
  expect((await send({idempotencyKey:'candidate-http-request-three'})).statusCode).toBe(409);
  const options=await x.app.inject({method:'GET',url:'/api/acg-cellgen/candidates/one/paired-options',headers:x.headers()});expect(options.json().data.available).toBe(false);expect(options.body).not.toContain(x.root);
  // Real resolver rejection, without the positive scientific fixture: cancelled checks cannot grant admission.
  const realQualification=await vi.importActual<typeof import('../../server/modules/acgCellgen/candidateQualification.ts')>('../../server/modules/acgCellgen/candidateQualification.ts');
  f.candidate.mockImplementation(realQualification.resolveQualifiedCandidate);
  expect((await send({idempotencyKey:'candidate-http-real-rejection'})).statusCode).toBe(409);
  vi.stubEnv('EDA_ACG_STAGED_CONFIG_SHA256','0'.repeat(64));expect((await send({idempotencyKey:'candidate-http-request-four'})).statusCode).toBe(409);
  expect(x.db.sqlite.prepare('SELECT count(*) n FROM acg_paired_ibex_runs').get()).toEqual({n:1});
 }finally{await x.close();}
});
