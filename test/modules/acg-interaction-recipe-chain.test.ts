import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import {mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
const f=vi.hoisted(()=>({catalog:vi.fn(),recipe:vi.fn(),config:vi.fn(),selection:vi.fn(),builder:vi.fn(),assembly:vi.fn()}));
vi.mock('../../server/modules/acgCellgen/experimentalCatalog.ts',async original=>({...await original<typeof import('../../server/modules/acgCellgen/experimentalCatalog.ts')>(),loadAcgExperimentalCatalog:f.catalog}));
vi.mock('../../server/modules/acgCellgen/researchLibraryRecipe.ts',async original=>({...await original<typeof import('../../server/modules/acgCellgen/researchLibraryRecipe.ts')>(),loadResearchLibraryRecipe:f.recipe}));
vi.mock('../../server/modules/acgCellgen/candidateConfig.ts',async original=>({...await original<typeof import('../../server/modules/acgCellgen/candidateConfig.ts')>(),loadCandidateConfiguration:f.config}));
vi.mock('../../server/modules/acgCellgen/candidateWorkflowInputs.ts',()=>({resolveCandidateWorkflowInputs:f.selection}));
vi.mock('../../server/modules/acgCellgen/researchLibraryBootstrap.ts',()=>({buildResearchLibraryBootstrap:f.builder}));
vi.mock('../../server/modules/acgCellgen/researchLibraryAssembly.ts',()=>({assembleOwnedResearchLibrary:f.assembly}));
import {InteractionSubmissionService} from '../../server/modules/acgCellgen/interactionSubmission.ts';
import {InteractionAdvancement} from '../../server/modules/acgCellgen/interactionAdvancement.ts';
import {LibraryPreparation} from '../../server/modules/acgCellgen/libraryPreparation.ts';
import type {AcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import type {StorageService} from '../../server/app/storage/storage.ts';
const ref={path:'/private/fixed-recipe',sha256:'a'.repeat(64)};
const cfg={imageDigest:'b'.repeat(64),nativeProfile:ref,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(k=>[k,ref]))};
const catalog={catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]])} as unknown as AcgExperimentalCatalog;
const coordinates=['h7-v095','h7-v105','h9-v095','h9-v105'] as const;
const request={idempotencyKey:'research-chain-request-001',groupId:'research',cellName:'sky130_inverter' as const,txArrangement:'fold' as const,pinAccessCount:1 as const,pinOffsetPhase:0 as const};
// The EDA artifact producers are fixtures; all submission, preparation and candidate queues are real SQLite.
describe('initial-library automated handoff',()=>{
 let db:EdaDatabase,repos:ReturnType<typeof makeRepositories>,owner:string,dir:string,previous:NodeJS.ProcessEnv,service:InteractionSubmissionService;
 const storage={} as StorageService;
 const file=(name:string,value:unknown)=>{const path=join(dir,name),text=JSON.stringify(value);writeFileSync(path,text);return {path,sha256:createHash('sha256').update(text).digest('hex')};};
 beforeEach(()=>{
  vi.resetAllMocks();previous={...process.env};dir=mkdtempSync(join(tmpdir(),'recipe-chain-'));
  db=new EdaDatabase(':memory:');db.migrate();repos=makeRepositories(db);owner=repos.users.create({username:'chain-owner',password:'test password',allowedModules:['acg','dtco']}).id;
  Object.assign(process.env,{EDA_ACG_EXPERIMENTAL_OWNER_IDS:owner,EDA_ACG_EXPERIMENTAL_CATALOG_PATH:ref.path,EDA_ACG_EXPERIMENTAL_CATALOG_SHA256:ref.sha256,EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH:ref.path,EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256:ref.sha256,EDA_ACG_STAGED_CONFIG_PATH:ref.path,EDA_ACG_STAGED_CONFIG_SHA256:ref.sha256});
  const manifest=(height:7|9)=>file(`manifest-${height}.json`,{schemaVersion:'acg.research-library-manifest.v1',height,items:[{master:'inv',function:'INV',selector:'inverter'}]});
  const m7=manifest(7),m9=manifest(9);
  const points=Object.fromEntries(coordinates.map((c,i)=>[c,{manifest:i<2?m7:m9,qualification:ref,settings:{assembly:{expectedSite:`research-${i<2?7:9}`,outputParent:dir,gds:{python:ref,sources:[ref],timeoutMs:1000}},nativeProfiles:{[ref.sha256]:ref}}}]));
  f.catalog.mockResolvedValue(catalog);f.recipe.mockResolvedValue({schemaVersion:'acg.research-library-recipe.v1',prototype:ref,referenceGds:[ref],stagedConfig:ref,groups:[{id:'research',label:'Research',points}]});
  f.config.mockResolvedValue({templates:coordinates.map(c=>({id:'research-'+c,profile:'sky130-legacy',nativeProfiles:{[ref.sha256]:ref}}))});
  f.selection.mockImplementation(async(_repos,_storage,_owner,ids:string[])=>({schemaVersion:'acg.candidate-workflow-inputs.v1',ownerId:owner,profile:'sky130-legacy',cells:ids.map(id=>({workflowId:id,masterName:'inv'})),variables:{},unappliedControls:[]}));
  f.assembly.mockImplementation(async(_repos,_storage,input)=>({status:'constructed',eligible:false,manifest:file(input.outputName+'.json',{fixture:true})}));
  for(const [moduleId,toolId] of [['acg-cellgen','acg-cellgen-podman'],['acg-model-variant','acg-model-python'],['acg-lef-writer','acg-lef-podman'],['acg-pv','acg-pv-podman'],['acg-char-bridge','acg-pex-python'],['acg-char-bridge','acg-char-python']] as const){
   const t=repos.tools.save({toolId,moduleId,adapterId:toolId,adapterVersion:'1',enabled:true,rootPath:null,executablePath:'/bin/true',interpreterPath:null,entryPoint:null,workingDirectory:null,timeoutSeconds:1,maxConcurrency:1,environment:{},environmentNames:[],versionProbeArgv:[]});
   repos.tools.addHealth({id:randomUUID(),toolConfigurationId:t.id,status:'healthy',version:null,checkedAt:new Date().toISOString(),durationMs:0,message:'fixture',missingDependencies:[],selfTestPassed:true});
  }
  service=new InteractionSubmissionService(repos,storage);
 });
 afterEach(()=>{db.close();rmSync(dir,{recursive:true,force:true});process.env=previous;});
 const tick=()=>new InteractionAdvancement(repos,storage,()=>true).tick();
 const rows=(table:string)=>db.sqlite.prepare('SELECT * FROM '+table).all() as Record<string,unknown>[];
 function bootstrap(input:any){
  const candidateConfig=file(input.outputName+'-config.json',{fixture:true,coordinate:input.templateId});
  const manifest=file(input.outputName+'-manifest.json',{schemaVersion:'acg.research-library-bootstrap.v1',status:'constructed',eligible:false,candidateConfig,sources:{prototype:input.prototype,qualification:input.qualification,referenceGds:input.referenceGds,expectedVariables:input.expectedVariables,assembly:input.assembly.manifest}});
  return {status:'constructed',eligible:false,candidateConfig,manifest};
 }
 async function completeLibraries(){
  const library=new LibraryPreparation(repos,storage);
  for(const row of rows('acg_library_preparations'))await library.tick(owner,String(row.id),catalog,()=>true);
  expect(rows('acg_cellgen_workflows')).toHaveLength(4);
  // Fixture completion represents the EDA worker boundary, not native scientific acceptance.
  db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='awaiting-qualification'").run();
  for(const row of rows('acg_library_preparations')){
   await library.tick(owner,String(row.id),catalog,()=>true);
   expect(library.view(owner,String(row.id))?.status).toBe('ready-for-assembly');
   await library.assemble(owner,String(row.id),()=>true);
  }
 }
 it('rejects unsupported recipe requirements before creating any work',async()=>{
  const recipe=await f.recipe();
  for(const [coordinate,point] of Object.entries(recipe.groups[0].points) as Array<[string,any]>){
   point.manifest=file('unsupported-'+coordinate+'.json',{schemaVersion:'acg.research-library-manifest.v1',height:coordinate.startsWith('h7')?7:9,items:[{master:'missing_ff',function:'DFF',selector:'unsupported'}]});
  }
  await expect(service.reserve(owner,request)).rejects.toMatchObject({code:'RESEARCH_RECIPE_UNAVAILABLE'});
  expect(rows('acg_interaction_submissions')).toHaveLength(0);
  expect(rows('acg_library_preparations')).toHaveLength(0);
  expect(rows('acg_cellgen_workflows')).toHaveLength(0);
 });
 it('submits four libraries directly and automatically reserves each derived candidate once across reentry',async()=>{
  f.builder.mockImplementation(bootstrap);
  const submitted=await service.reserve(owner,request);
  expect(rows('acg_cellgen_workflows')).toHaveLength(0);
  await tick();expect(rows('acg_library_preparations')).toHaveLength(4);
  await completeLibraries();await tick();
  const candidates=rows('acg_candidate_preparations');expect(candidates).toHaveLength(4);
  expect(f.builder).toHaveBeenCalledTimes(4);
  expect(f.builder.mock.calls.map(([input])=>[input.expectedVariables.cell_height_tracks,input.expectedVariables.vth0Scale])).toEqual([[7,.95],[7,1.05],[9,.95],[9,1.05]]);
  const candidateIds=candidates.map(row=>row.id).sort();
  expect((await service.reserve(owner,request)).id).toBe(submitted.id);await tick();
  expect(rows('acg_candidate_preparations').map(row=>row.id).sort()).toEqual(candidateIds);expect(f.builder).toHaveBeenCalledTimes(4);
  expect(service.read(owner,submitted.id)?.children.every(child=>child.automation.candidateId&&child.automation.phase==='candidate')).toBe(true);
  for(const row of candidates){
   const snapshot=JSON.parse(String(row.snapshot_json)),payload=JSON.parse(String(row.request_json));
   expect(snapshot.config.path).toContain('-config.json');expect(payload.workflowIds).toHaveLength(1);
   expect(rows('acg_cellgen_workflows').some(w=>w.id===payload.workflowIds[0])).toBe(true);
  }
 });
 it('keeps blocked libraries observable and cancellable while child cells are running',async()=>{
  const submitted=await service.reserve(owner,request);await tick();
  const library=new LibraryPreparation(repos,storage);
  for(const row of rows('acg_library_preparations'))await library.tick(owner,String(row.id),catalog,()=>true);
  db.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked'").run();
  await tick();
  expect(service.read(owner,submitted.id)?.children.every(child=>child.automation.phase==='library-preparation')).toBe(true);
  expect(service.read(owner,submitted.id)?.status).not.toBe('blocked');
  service.cancel(owner,submitted.id);await tick();
  expect(rows('acg_cellgen_workflows').every(row=>Boolean(row.cancel_requested))).toBe(true);
  expect(rows('acg_candidate_preparations')).toHaveLength(0);
 });
 it('recovers observation of persisted partial-blocked children without reserving replacements',async()=>{
  const submitted=await service.reserve(owner,request);await tick();
  const library=new LibraryPreparation(repos,storage);
  for(const row of rows('acg_library_preparations'))await library.tick(owner,String(row.id),catalog,()=>true);
  const ids=rows('acg_cellgen_workflows').map(row=>row.id).sort();
  db.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked'").run();
  db.sqlite.prepare("UPDATE acg_interaction_workflows SET phase='blocked'").run();
  await tick();
  expect(service.read(owner,submitted.id)?.children.every(child=>child.automation.phase==='library-preparation')).toBe(true);
  expect(rows('acg_cellgen_workflows').map(row=>row.id).sort()).toEqual(ids);
  expect(rows('acg_candidate_preparations')).toHaveLength(0);
 });
 it('does not revive terminal library failures or cancelled parents',async()=>{
  const submitted=await service.reserve(owner,request);await tick();
  db.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked',assembly_json='{}'").run();
  db.sqlite.prepare("UPDATE acg_interaction_workflows SET phase='blocked'").run();
  await tick();
  expect(service.read(owner,submitted.id)?.status).toBe('blocked');
  service.cancel(owner,submitted.id);await tick();
  expect(service.read(owner,submitted.id)?.status).toBe('cancelled');
  expect(rows('acg_cellgen_workflows')).toHaveLength(0);
 });
 it('marks blocked libraries terminal only after all child cells settle',async()=>{
  const submitted=await service.reserve(owner,request);await tick();
  const library=new LibraryPreparation(repos,storage);
  for(const row of rows('acg_library_preparations'))await library.tick(owner,String(row.id),catalog,()=>true);
  db.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked'").run();
  await tick();
  db.sqlite.prepare("UPDATE acg_library_preparation_items SET status='failed'").run();
  await tick();
  expect(service.read(owner,submitted.id)?.status).toBe('blocked');
  expect(rows('acg_candidate_preparations')).toHaveLength(0);
 });
 it('cancels during bootstrap without publishing a candidate or replacing children on reentry',async()=>{
  const submitted=await service.reserve(owner,request);await tick();await completeLibraries();
  f.builder.mockImplementation(async input=>{service.cancel(owner,submitted.id);return bootstrap(input);});
  await tick();expect(rows('acg_candidate_preparations')).toHaveLength(0);
  expect(service.read(owner,submitted.id)?.status).toBe('cancelled');
  await service.reserve(owner,request);await tick();
  expect(rows('acg_library_preparations')).toHaveLength(4);expect(rows('acg_cellgen_workflows')).toHaveLength(4);
  expect(rows('acg_candidate_preparations')).toHaveLength(0);expect(f.builder).toHaveBeenCalledTimes(1);
 });
});
