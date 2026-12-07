import {afterEach,describe,expect,it,vi} from 'vitest';
import Fastify from 'fastify';
import {createHash,randomUUID} from 'node:crypto';
import {mkdtemp,rm,writeFile,mkdir} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {StorageService} from '../../server/app/storage/storage.ts';
const mocks=vi.hoisted(()=>({recipe:vi.fn(),catalog:vi.fn()}));
vi.mock('../../server/modules/acgCellgen/researchLibraryRecipe.ts',async(original)=>({...await original<typeof import('../../server/modules/acgCellgen/researchLibraryRecipe.ts')>(),loadResearchLibraryRecipe:mocks.recipe}));
vi.mock('../../server/modules/acgCellgen/experimentalCatalog.ts',async(original)=>({...await original<typeof import('../../server/modules/acgCellgen/experimentalCatalog.ts')>(),loadAcgExperimentalCatalog:mocks.catalog}));
import {registerAcgCellgenRoutes} from '../../server/modules/acgCellgen/routes.ts';
import {parseLibraryManifest} from '../../server/modules/acgCellgen/libraryPreparation.ts';

const sha=(value:Buffer|string)=>createHash('sha256').update(value).digest('hex');
const hex=(letter:string)=>letter.repeat(64);
const COORDINATES=['h7-v095','h7-v105','h9-v095','h9-v105'] as const;
const dirs:string[]=[];
afterEach(async()=>{for(const dir of dirs.splice(0))await rm(dir,{recursive:true,force:true});});
async function tempDir(){const dir=await mkdtemp(path.join(tmpdir(),'acg-library-api-'));dirs.push(dir);return dir;}
async function file(root:string,name:string,content:Buffer|string){const target=path.join(root,name);await mkdir(path.dirname(target),{recursive:true});await writeFile(target,content);const bytes=typeof content==='string'?Buffer.from(content):content;return {path:target,sha256:sha(bytes)};}

const adminSession=()=>null as never;
type Fixture=Awaited<ReturnType<typeof fixture>>;
async function fixture(){
 const root=await tempDir();
 const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db);
 const storage=new StorageService(path.join(root,'storage'));await storage.initialize();
 const admin=repos.users.create({username:'library-admin',password:'valid admin password',role:'admin',allowedModules:['acg','dtco']});
 const owner=repos.users.create({username:'library-owner',password:'valid owner password',allowedModules:['acg','dtco']});
 const outsider=repos.users.create({username:'library-outsider',password:'valid outsider password',allowedModules:['acg']});
 const adminSession=repos.sessions.create(admin.id,1),ownerSession=repos.sessions.create(owner.id,1),outsiderSession=repos.sessions.create(outsider.id,1);
 const liberty=await file(root,'reference.lib','library("reference") {}\n');
 const manifest=await file(root,'required-masters-7t.json',JSON.stringify({schemaVersion:'acg.research-library-requirements.v3',height:7,items:[{id:'tiehi_7t',function:'TIEHI',sourceOfficialMaster:'sky130_fd_sc_hd__conb_1',catalogEntry:'cell7'}],unsupported:[]}));
 const qualification=await file(root,'qualification.json','{}');
 const python=await file(root,'python','/usr/bin/python3');
 const source=await file(root,'source.json','{}');
 const prototype=await file(root,'prototype.json',JSON.stringify({schemaVersion:'acg.research-library-prototype.v1',qualification:{common:{rtl:{path:'/rtl',sha256:hex('a')},sdc:{path:'/sdc',sha256:hex('b')},toolchain:{path:'/tc',sha256:hex('c')},flow:{path:'/flow',sha256:hex('d')},technology:{path:'/tech',sha256:hex('e')},activity:{path:'/act',sha256:hex('f')}},reference:{liberty,lef:{path:'/lef',sha256:hex('1')}}},execution:{common:{rtl:[{path:'/rtl',sha256:hex('a')}],top:'top',sdc:{path:'/sdc',sha256:hex('b')},rc:{path:'/rc',sha256:hex('2')},activity:{path:'/act',sha256:hex('f')},case:{path:'/case',sha256:hex('3')},technologyLef:{path:'/techlef',sha256:hex('4')},toolchain:{path:'/tc',sha256:hex('c')},tracks:{path:'/tracks',sha256:hex('5')},floorplanFixture:{path:'/fp',sha256:hex('6')},physicalSupport:{path:'/ps',sha256:hex('7')}},reference:{liberty,lef:{path:'/lef',sha256:hex('1')}}}}));
 const recipeRef={path:path.join(root,'recipe.json'),sha256:hex('8')},catalogRef={path:path.join(root,'catalog.json'),sha256:hex('9')};
 const settings={assembly:{expectedSite:'acg_sky130_research_w30_h2700',outputParent:path.join(root,'assemblies'),gds:{python,sources:[source],timeoutMs:10000}},nativeProfiles:{}};
 const point=(coordinate:string)=>({manifest,qualification,settings:{...settings,scale:coordinate.endsWith('v095')?0.95:1.05,pinAccessCount:1,pinOffsetPhase:0,arrangement:'fold'}});
 const recipe={schemaVersion:'acg.research-library-recipe.v1',groups:[{id:'ibex-core-required',label:'Ibex core required',points:Object.fromEntries(COORDINATES.map((coordinate)=>[coordinate,point(coordinate)]))}],prototype,referenceGds:[{path:'/ref.gds',sha256:hex('a')}],stagedConfig:{path:'/staged.json',sha256:hex('b')}};
 mocks.recipe.mockResolvedValue(recipe);
 mocks.catalog.mockResolvedValue({catalogSha256:hex('c')});
 const app=Fastify();app.decorateRequest('edaUser',null);app.decorateRequest('edaCsrfHash',null);app.addHook('onRequest',async(request)=>{const session=repos.sessions.resolve(String(request.headers['x-session']??''));request.edaUser=session?.user??null;request.edaCsrfHash=session?.csrfTokenHash??null;});
 registerAcgCellgenRoutes(app,repos,storage);
 const headers=(session:{sessionId:string;csrfToken:string})=>({'x-session':session.sessionId,'x-csrf-token':session.csrfToken});
 return {root,db,repos,storage,app,admin,owner,outsider,adminSession,ownerSession,outsiderSession,headers,manifest,prototype,liberty,recipeRef,catalogRef,recipe,point};
}
async function withEnv(env:Record<string,string|undefined>):Promise<()=>void>{
 const previous={...process.env};
 for(const key of ['EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH','EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256','EDA_ACG_EXPERIMENTAL_CATALOG_PATH','EDA_ACG_EXPERIMENTAL_CATALOG_SHA256','EDA_ACG_EXPERIMENTAL_OWNER_IDS'])delete process.env[key];
 for(const [key,value] of Object.entries(env))if(value!==undefined)process.env[key]=value;
 return ()=>{process.env=previous;};
}
const configure=(f:Fixture,extra:Record<string,string|undefined>={})=>withEnv({EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH:f.recipeRef.path,EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256:f.recipeRef.sha256,EDA_ACG_EXPERIMENTAL_CATALOG_PATH:f.catalogRef.path,EDA_ACG_EXPERIMENTAL_CATALOG_SHA256:f.catalogRef.sha256,EDA_ACG_EXPERIMENTAL_OWNER_IDS:f.owner.id,...extra});

describe('research library preparation API',()=>{
 it('reports unavailable when the recipe/catalog environment is not configured and fails POST closed',async()=>{
  const f=await fixture();const restore=await withEnv({});
  try{
   const options=await f.app.inject({method:'GET',url:'/api/acg-cellgen/research-library-options',headers:f.headers(f.adminSession)});
   expect(options.statusCode).toBe(200);
   expect(options.json().data).toMatchObject({available:false,groups:[],recipe:null,catalog:null});
   expect(options.json().data.reason).toMatch(/not configured|unavailable/i);
   const submit=await f.app.inject({method:'POST',url:'/api/acg-cellgen/research-library-preparations',headers:f.headers(f.adminSession),payload:{groupId:'ibex-core-required',coordinate:'h7-v095'}});
   expect(submit.statusCode).toBe(503);
   expect(submit.json().code).toBe('LIBRARY_CONFIG_UNAVAILABLE');
  }finally{restore();await f.app.close();f.db.close();}
 });
 it('reports unavailable when the configured recipe/catalog cannot be loaded',async()=>{
  const f=await fixture();const restore=await configure(f);
  try{
   mocks.recipe.mockRejectedValueOnce(new Error('Invalid research library recipe'));
   const options=await f.app.inject({method:'GET',url:'/api/acg-cellgen/research-library-options',headers:f.headers(f.adminSession)});
   expect(options.json().data.available).toBe(false);
   mocks.recipe.mockRejectedValueOnce(new Error('Invalid research library recipe'));
   const submit=await f.app.inject({method:'POST',url:'/api/acg-cellgen/research-library-preparations',headers:f.headers(f.adminSession),payload:{groupId:'ibex-core-required',coordinate:'h7-v095'}});
   expect(submit.statusCode).toBe(503);
   expect(submit.json().code).toBe('LIBRARY_CONFIG_UNAVAILABLE');
  }finally{restore();await f.app.close();f.db.close();}
 });
 it('fences authentication, administrator/experimental-owner permission and CSRF',async()=>{
  const f=await fixture();const restore=await configure(f);
  try{
   const url='/api/acg-cellgen/research-library-options';
   expect((await f.app.inject({method:'GET',url})).statusCode).toBe(401);
   expect((await f.app.inject({method:'GET',url,headers:f.headers(f.outsiderSession)})).statusCode).toBe(403);
   expect((await f.app.inject({method:'GET',url,headers:f.headers(f.ownerSession)})).json().data).toMatchObject({available:true,canSubmit:true});
   expect((await f.app.inject({method:'GET',url,headers:f.headers(f.adminSession)})).json().data).toMatchObject({available:true,canSubmit:false});
   const post='/api/acg-cellgen/research-library-preparations',payload={groupId:'ibex-core-required',coordinate:'h7-v095'};
   expect((await f.app.inject({method:'POST',url:post,headers:f.headers(f.outsiderSession),payload})).statusCode).toBe(403);
   expect((await f.app.inject({method:'POST',url:post,headers:{'x-session':f.ownerSession.sessionId},payload})).statusCode).toBe(403);
   expect((await f.app.inject({method:'POST',url:post,headers:{'x-session':f.ownerSession.sessionId,'x-csrf-token':'invalid'},payload})).statusCode).toBe(403);
   const adminSubmit=await f.app.inject({method:'POST',url:post,headers:f.headers(f.adminSession),payload});
   expect(adminSubmit.statusCode).toBe(403);
   expect(f.db.sqlite.prepare('SELECT COUNT(*) n FROM acg_library_preparations').get()?.n).toBe(0);
   const ok=await f.app.inject({method:'POST',url:post,headers:f.headers(f.ownerSession),payload});
   expect(ok.statusCode).toBe(200);
   const foreign=await f.app.inject({method:'GET',url:`/api/acg-cellgen/research-library-preparations/${ok.json().data.id}`,headers:f.headers(f.adminSession)});
   expect(foreign.statusCode).toBe(404);
  }finally{restore();await f.app.close();f.db.close();}
 });
 it('rejects forged or incomplete bodies with precise 4xx statuses',async()=>{
  const f=await fixture();const restore=await configure(f);
  try{
   const submit=async(payload:unknown)=>f.app.inject({method:'POST',url:'/api/acg-cellgen/research-library-preparations',headers:f.headers(f.ownerSession),payload:payload as object});
   expect((await submit({groupId:'ibex-core-required',coordinate:'h7-v095',extra:'x'})).statusCode).toBe(400);
   expect((await submit({groupId:'ibex-core-required'})).statusCode).toBe(400);
   expect((await submit({groupId:'ibex-core-required',coordinate:'h8-v100'})).statusCode).toBe(400);
   expect((await submit({groupId:'bad group id!',coordinate:'h7-v095'})).statusCode).toBe(400);
   expect((await submit({groupId:'missing-group',coordinate:'h7-v095'})).statusCode).toBe(404);
   expect((await f.app.inject({method:'POST',url:'/api/acg-cellgen/research-library-preparations',headers:f.headers(f.ownerSession)})).statusCode).toBe(400);
  }finally{restore();await f.app.close();f.db.close();}
 });
 it('creates a real preparation row from the configured recipe point and exposes its status',async()=>{
  const f=await fixture();const restore=await configure(f);
  try{
   const options=await f.app.inject({method:'GET',url:'/api/acg-cellgen/research-library-options',headers:f.headers(f.ownerSession)});
   expect(options.statusCode).toBe(200);
   expect(options.json().data).toMatchObject({available:true,groups:[{id:'ibex-core-required',coordinates:[...COORDINATES]}]});
   expect(options.json().data.recipe).toMatchObject({path:f.recipeRef.path,sha256:f.recipeRef.sha256});
   expect(options.json().data.catalog).toMatchObject({path:f.catalogRef.path,sha256:f.catalogRef.sha256});
   const payload={groupId:'ibex-core-required',coordinate:'h7-v095'};
   const created=await f.app.inject({method:'POST',url:'/api/acg-cellgen/research-library-preparations',headers:f.headers(f.ownerSession),payload});
   expect(created.statusCode).toBe(200);
   const data=created.json().data;
   expect(data).toMatchObject({status:'queued',groupId:'ibex-core-required',coordinate:'h7-v095',manifest:f.manifest});
   expect(typeof data.id).toBe('string');
   const row=f.db.sqlite.prepare('SELECT owner_id,manifest_sha256,catalog_sha256,status FROM acg_library_preparations WHERE id=?').get(data.id) as Record<string,unknown>;
   expect(row).toMatchObject({owner_id:f.owner.id,manifest_sha256:f.manifest.sha256,catalog_sha256:hex('c'),status:'queued'});
   const items=f.db.sqlite.prepare('SELECT master,function_name,selector,status FROM acg_library_preparation_items WHERE preparation_id=?').all(data.id) as Array<Record<string,unknown>>;
   expect(items).toEqual([{master:'tiehi_7t',function_name:'TIEHI',selector:'cell7',status:'pending'}]);
   const repeated=await f.app.inject({method:'POST',url:'/api/acg-cellgen/research-library-preparations',headers:f.headers(f.ownerSession),payload});
   expect(repeated.json().data.id).toBe(data.id);
   const status=await f.app.inject({method:'GET',url:`/api/acg-cellgen/research-library-preparations/${data.id}`,headers:f.headers(f.ownerSession)});
   expect(status.statusCode).toBe(200);
   expect(status.json().data).toMatchObject({id:data.id,status:'queued',assembly:{status:'pending',eligible:false,outputs:null,manifest:null},items:[{master:'tiehi_7t',status:'pending',workflowId:null,issue:null}],issues:[]});
   const expectedKey='acg-lib-'+sha([payload.groupId,payload.coordinate,f.recipeRef.sha256,f.catalogRef.sha256].join('\0')).slice(0,56);
   expect(status.json().data).toMatchObject({submissionKey:expectedKey,manifestSha256:f.manifest.sha256});
   expect(status.json().data.assembly.dffTimingIssues).toBeNull();
   const failure = 'Library assembly failed; check the configured inputs and generated artifacts.';
   f.db.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked',assembly_json=? WHERE id=?").run(JSON.stringify({issue:failure}),data.id);
   const blocked=await f.app.inject({method:'GET',url:`/api/acg-cellgen/research-library-preparations/${data.id}`,headers:f.headers(f.ownerSession)});
   expect(blocked.json().data).toMatchObject({settled:true,issue:failure,assembly:{status:'blocked'},items:[{status:'cancelled',issue:'Preparation stopped before item completion.'}]});
   const dffTimingIssues=[{master:'test_ff',message:'Timing group declared outside a pin.'}];
   f.db.sqlite.prepare('UPDATE acg_library_preparations SET assembly_json=? WHERE id=?').run(JSON.stringify({dffTimingIssues}),data.id);
   const audited=await f.app.inject({method:'GET',url:`/api/acg-cellgen/research-library-preparations/${data.id}`,headers:f.headers(f.ownerSession)});
   expect(audited.json().data.assembly.dffTimingIssues).toEqual(dffTimingIssues);
   const outputs={liberty:f.liberty,lef:await file(f.root,'placed.lef','lef'),masterList:f.manifest,commonGds:await file(f.root,'placed.gds','gds')};
   f.db.sqlite.prepare("UPDATE acg_library_preparations SET status='constructed',assembly_json=? WHERE id=?").run(JSON.stringify({status:'constructed',eligible:false,...outputs}),data.id);
   const completed=await f.app.inject({method:'GET',url:`/api/acg-cellgen/research-library-preparations/${data.id}`,headers:f.headers(f.ownerSession)});
   const reopened=await f.app.inject({method:'POST',url:'/api/acg-cellgen/research-library-preparations',headers:f.headers(f.ownerSession),payload});
   for(const response of [completed,reopened])expect(response.json().data).toMatchObject({id:data.id,settled:true,status:'constructed',assembly:{outputs}});
   expect((await f.app.inject({method:'GET',url:'/api/acg-cellgen/research-library-preparations/does-not-exist',headers:f.headers(f.ownerSession)})).statusCode).toBe(404);
  }finally{restore();await f.app.close();f.db.close();}
 });
 it('rejects a manifest whose height differs from the coordinate',async()=>{
  const f=await fixture();const restore=await configure(f);
  try{
   const response=await f.app.inject({method:'POST',url:'/api/acg-cellgen/research-library-preparations',headers:f.headers(f.ownerSession),payload:{groupId:'ibex-core-required',coordinate:'h9-v095'}});
   expect(response.statusCode).toBe(503);
   expect(response.json().code).toBe('LIBRARY_CONFIG_UNAVAILABLE');
  }finally{restore();await f.app.close();f.db.close();}
 });
});
