import {describe,it,expect,vi} from 'vitest';
import Fastify from 'fastify';
import {randomUUID} from 'node:crypto';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
const f=vi.hoisted(()=>({catalog:vi.fn()}));
vi.mock('../../server/modules/acgCellgen/experimentalCatalog.ts',async original=>({...await original<typeof import('../../server/modules/acgCellgen/experimentalCatalog.ts')>(),loadAcgExperimentalCatalog:f.catalog}));
import {experimentalSnapshotMatches} from '../../server/modules/acgCellgen/experimentalBootstrap.ts';
import {experimentalIdentity} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import {registerAcgCellgenRoutes} from '../../server/modules/acgCellgen/routes.ts';
const ref={path:'/private',sha256:'a'.repeat(64)};
const cfg={imageDigest:'b'.repeat(64),nativeProfile:ref,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(k=>[k,ref]))};
describe('owner-scoped experimental submission',()=>{
 it('fences permission and csrf, rejects forged inputs and persists idempotent catalog-bound dispatch',async()=>{
  const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db);
  const owner=repos.users.create({username:'research-owner',password:'test password',allowedModules:['acg']}),other=repos.users.create({username:'other-user',password:'test password',allowedModules:['acg']});
  const session=repos.sessions.create(owner.id,1),foreign=repos.sessions.create(other.id,1);
  const previous={...process.env};process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS=owner.id;process.env.EDA_ACG_EXPERIMENTAL_CATALOG_PATH='/private/catalog';process.env.EDA_ACG_EXPERIMENTAL_CATALOG_SHA256='c'.repeat(64);
  f.catalog.mockResolvedValue({catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]])});
  for(const [moduleId,toolId] of [['acg-cellgen','acg-cellgen-podman'],['acg-model-variant','acg-model-python'],['acg-lef-writer','acg-lef-podman'],['acg-pv','acg-pv-podman'],['acg-char-bridge','acg-pex-python'],['acg-char-bridge','acg-char-python']] as const){
   const t=repos.tools.save({toolId,moduleId,adapterId:toolId,adapterVersion:'1',enabled:true,rootPath:null,executablePath:'/bin/true',interpreterPath:null,entryPoint:null,workingDirectory:null,timeoutSeconds:1,maxConcurrency:1,environment:{},environmentNames:[],versionProbeArgv:[]});repos.tools.addHealth({id:randomUUID(),toolConfigurationId:t.id,status:'healthy',version:null,checkedAt:new Date().toISOString(),durationMs:0,message:'test',missingDependencies:[],selfTestPassed:true});
  }
  const app=Fastify();app.decorateRequest('edaUser',null);app.decorateRequest('edaCsrfHash',null);app.addHook('onRequest',async req=>{const r=repos.sessions.resolve(String(req.headers['x-session']??''));req.edaUser=r?.user??null;req.edaCsrfHash=r?.csrfTokenHash??null;});registerAcgCellgenRoutes(app,repos);
  const payload={cellHeightTracks:7,nfetVth0Scale:1,idempotencyKey:'experiment-token-0001'},headers={'x-session':session.sessionId,'x-csrf-token':session.csrfToken};
  try{
   expect((await app.inject({method:'GET',url:'/api/acg-cellgen/experimental-options',headers})).json().data.available).toBe(true);
   const submit=async(p:object=payload,h:Record<string,string>=headers)=>app.inject({method:'POST',url:'/api/acg-cellgen/experimental-workflows',headers:h,payload:p});
   expect((await submit(payload,{'x-session':foreign.sessionId,'x-csrf-token':foreign.csrfToken})).statusCode).toBe(403);
   expect((await submit(payload,{'x-session':session.sessionId,'x-csrf-token':'invalid'})).statusCode).toBe(403);
   expect((await submit({...payload,sourcePath:'/tmp/evil'})).statusCode).toBe(400);
   expect((await submit({...payload,nfetVth0Scale:1.051})).statusCode).toBe(400);
   const first=await submit();expect(first.statusCode).toBe(200);const id=first.json().data.id;expect((await submit()).json().data.id).toBe(id);
   expect((await submit({...payload,cellHeightTracks:9})).statusCode).toBe(409);
   const row=db.sqlite.prepare('SELECT identity_json FROM acg_cellgen_workflows WHERE id=?').get(id) as {identity_json:string};const snapshot=JSON.parse(row.identity_json);const catalog={catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]])} as unknown as Parameters<typeof experimentalIdentity>[0];expect(experimentalSnapshotMatches(catalog,snapshot)).toBe(true);expect(experimentalSnapshotMatches(catalog,{...snapshot,catalogSha256:'d'.repeat(64)})).toBe(false);expect(experimentalSnapshotMatches(catalog,{...snapshot,identity:{...snapshot.identity,sourceHashes:{...snapshot.identity.sourceHashes,netlist:'e'.repeat(64)}}})).toBe(false);expect(experimentalSnapshotMatches(catalog,{...snapshot,identity:{...snapshot.identity,variables:{...snapshot.identity.variables,pin_access_count:2}}})).toBe(false);expect(JSON.parse(row.identity_json)).toMatchObject({catalogSha256:'c'.repeat(64),configSha256:'a'.repeat(64),identity:{cellName:'sky130_inverter',variables:{cell_height_tracks:7,vth0Scale:1}}});
   for(const scale of [0.99101,0.99102]){
    const run=await submit({...payload,nfetVth0Scale:scale,idempotencyKey:'experimental-doe-'+scale.toString().slice(2)});
    expect(run.statusCode).toBe(200);
    const row=db.sqlite.prepare('SELECT identity_json FROM acg_cellgen_workflows WHERE id=?').get(run.json().data.id) as {identity_json:string};
    const frozen=JSON.parse(row.identity_json);
    expect(frozen.identity.variables.vth0Scale).toBe(scale);
    expect(experimentalSnapshotMatches(catalog,frozen)).toBe(true);
   }
   const aref={path:'/private/arrangement',sha256:'d'.repeat(64)},acfg={...cfg,generation:{...cfg.generation,arrangementBase:{path:'/private/base',sha256:'e'.repeat(64)}}};
   const withArrangement={catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]]),arrangementEntry:{ref:aref,config:acfg}};f.catalog.mockResolvedValue(withArrangement);
   const opts=(await app.inject({method:'GET',url:'/api/acg-cellgen/experimental-options',headers})).json().data;
   expect(opts.capabilities).toContainEqual({cellName:'sky130_fd_sc_hd__nand2_2',heights:[9],arrangements:['fold','interdigit']});
   const nand={...payload,cellHeightTracks:9,idempotencyKey:'experiment-nand-0001',cellName:'sky130_fd_sc_hd__nand2_2',txArrangement:'interdigit'};
   const n=await submit(nand);expect(n.statusCode).toBe(200);
   const nr=db.sqlite.prepare('SELECT identity_json FROM acg_cellgen_workflows WHERE id=?').get(n.json().data.id) as {identity_json:string};const ns=JSON.parse(nr.identity_json);
   expect(ns.identity).toMatchObject({cellName:nand.cellName,variables:{tx_arrangement:'interdigit'},controls:{tx_arrangement:'supported'},sourceHashes:{arrangementBase:'e'.repeat(64)}});
   expect(experimentalSnapshotMatches(withArrangement as any,ns)).toBe(true);
   expect(experimentalSnapshotMatches(withArrangement as any,{...ns,identity:{...ns.identity,sourceHashes:{...ns.identity.sourceHashes,arrangementBase:'f'.repeat(64)}}})).toBe(false);
   expect((await submit({...nand,cellHeightTracks:7,idempotencyKey:'experiment-nand-0002'})).statusCode).toBe(400);
   expect((await submit({...nand,cellName:'sky130_inverter',idempotencyKey:'experiment-nand-0003'})).statusCode).toBe(400);
  }finally{await app.close();db.close();process.env=previous;}
 });
});
