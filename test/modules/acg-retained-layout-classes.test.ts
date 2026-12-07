import {afterEach,describe,expect,test,vi} from 'vitest';
import {createHash} from 'node:crypto';
import {mkdtemp,mkdir,readFile,realpath,rm,writeFile} from 'node:fs/promises';
import {mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const podman=vi.hoisted(()=>({stdout:'[]'}));
vi.mock('node:child_process',async importOriginal=>{
 const original=await importOriginal<typeof import('node:child_process')>();
 return {...original,execFile:(...args:unknown[])=>{
  const callback=args[args.length-1] as (error:unknown,result:{stdout:string;stderr:string})=>void;
  callback(null,{stdout:podman.stdout,stderr:''});
 }};
});
const loadDiagnosticConfig=vi.hoisted(()=>vi.fn());
vi.mock('../../server/modules/acgCellgen/diagnosticConfig.ts',async importOriginal=>{
 const original=await importOriginal<typeof import('../../server/modules/acgCellgen/diagnosticConfig.ts')>();
 return {...original,loadAcgDiagnosticConfig:loadDiagnosticConfig};
});
import {loadAcgRetainedLayoutConfig,RETAINED_LAYOUT_PRODUCER_KEY} from '../../server/modules/acgCellgen/retainedLayoutConfig.ts';
import {catalogCellIdentity,loadAcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import {researchLibraryPreflight} from '../../server/modules/acgCellgen/researchLibraryPreflight.ts';
import type {AcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';

const repoRoot=fileURLToPath(new URL('../../',import.meta.url));
const sha=(value:Buffer|string)=>createHash('sha256').update(value).digest('hex');
const dirs:string[]=[];
afterEach(async()=>{for(const dir of dirs.splice(0))await rm(dir,{recursive:true,force:true});});
type Ref={path:string;sha256:string};
type LayoutClass='static-tie'|'transparent-latch'|'sequential';
const classSpec:Record<LayoutClass,{master:string,subckt:string,height:7|9,producerScript:string,template:Record<string,unknown>}>={
 'static-tie':{master:'research_tiehi_inv_v1',subckt:'research_tiehi_inv_v1',height:7,producerScript:'static_char.py',template:{schemaVersion:'acg.static-char.v1',scanLibcharConfig:{cells:[{name:'research_tiehi_inv_v1',inputs:[]}]}}},
 'transparent-latch':{master:'research_hierarchical_latch',subckt:'research_hierarchical_latch',height:9,producerScript:'latch_producer.py',template:{schemaVersion:'acg.latch-producer-request.v1',cellName:'research_hierarchical_latch'}},
 sequential:{master:'research_composed_dff_reset',subckt:'research_composed_dff_reset',height:9,producerScript:'dff_producer.py',template:{schemaVersion:'acg.dff-producer-request.v1',cellName:'research_composed_dff_reset',master:'research_composed_dff_reset',function:'DFF_RESET'}},
};
const classPins:Record<LayoutClass,Record<string,string>>={
 'static-tie':{HI:'OUTPUT',VDD:'POWER',VSS:'GROUND'},
 'transparent-latch':{D:'INPUT',GATE_N:'INPUT',Q:'OUTPUT',VDD:'POWER',VSS:'GROUND'},
 sequential:{CLK:'INPUT',D:'INPUT',Q:'OUTPUT',RESET_B:'INPUT',VDD:'POWER',VSS:'GROUND'},
};
const repoScript=async(name:string):Promise<Ref>=>{const file=path.join(repoRoot,'scripts/acg_cellgen',name);return {path:file,sha256:sha(await readFile(file))};};
async function write(root:string,relativePath:string,content:Buffer|string):Promise<Ref>{
 const target=path.join(root,relativePath);await mkdir(path.dirname(target),{recursive:true});await writeFile(target,content);return {path:target,sha256:sha(content)};
}
async function realDir(root:string,relativePath:string):Promise<string>{const dir=path.join(root,relativePath);await mkdir(dir,{recursive:true});return realpath(dir);}
type LayoutOptions={charCategory?:LayoutClass;runtime?:Record<string,unknown>;template?:Record<string,unknown>;profileCell?:Record<string,unknown>;unknownRuntimeKey?:boolean;producers?:Partial<Record<'staticChar'|'latchProducer'|'sequentialProducer',Ref|null>>};
async function layoutFixture(options:LayoutOptions={}){
 const root=await mkdtemp(path.join(tmpdir(),'acg-retained-layout-classes-'));dirs.push(root);
 const charCategory=options.charCategory??'transparent-latch',spec=classSpec[charCategory],pins=classPins[charCategory];
 const graphRoot=await realDir(root,'storage/graph'),runRoot=await realDir(root,'storage/run'),xdgRuntimeDir=await realDir(root,'storage/xdg'),pdkRoot=await realDir(root,'pdk');
 const imageId='1'.repeat(64),imageDigest='2'.repeat(64);
 const netlist=await write(root,'cell.sp',`.subckt ${spec.subckt} ${Object.keys(pins).join(' ')}\n.ends\n`);
 const gds=await write(root,'candidate.gds',Buffer.from('gds-bytes')),lef=await write(root,'candidate.lef','VERSION 5.8 ;\nEND LIBRARY\n');
 const lefEvidence=await write(root,'lef-evidence.json',JSON.stringify({schemaVersion:'acg.lef.evidence.v1',topcell:spec.master,gdsSha256:gds.sha256}));
 const pv=await write(root,'pv.json',JSON.stringify({status:'PASS'}));
 const pex=await write(root,'extracted.rc.spice','R1 a b 1\n');
 const extractionEvidence=await write(root,'extraction-evidence.json',JSON.stringify({status:'PASS',extractionScope:'parasitic-rc'}));
 const provenance=await write(root,'provenance.json',JSON.stringify({schemaVersion:'acg.retained-cell-provenance.v1',cell:spec.master}));
 const profile=await write(root,'layout-profile.json',JSON.stringify({schemaVersion:'acg.retained-layout-profile.v1',profile:'sky130-legacy',referenceScale:1,substrate:'VSS',cell:{master:spec.master,subckt:spec.subckt,height:spec.height,charCategory,...(options.profileCell??{})},sourceHashes:{netlist:netlist.sha256,gds:gds.sha256,lef:lef.sha256,lefEvidence:lefEvidence.sha256,pv:pv.sha256,pex:pex.sha256,extractionEvidence:extractionEvidence.sha256}}));
 const layoutProducer=await repoScript('retained_layout_producer.py');
 const cellRefs={master:spec.master,subckt:spec.subckt,netlist,gds,lef,lefEvidence,pv,pex,extractionEvidence};
 const layoutRequest=await write(root,'layout-request.json',JSON.stringify({schemaVersion:'acg.retained-layout-generation.v1',request:provenance,cell:cellRefs}));
 const assetScript=async(name:string)=>await write(root,`assets/${name}`,`# ${name}\n`);
 const assets={
  modelVariant:await assetScript('model_variant.py'),modelInventory:await write(root,'assets/model-inventory.json','{}'),modelEntry:await assetScript('model-entry.sp'),
  lefWriter:await assetScript('lef_writer.py'),lefLayerMap:await write(root,'assets/lef-layer-map.json','{}'),lefProfile:await write(root,'assets/lef-profile.json','{}'),
  pvDriver:await assetScript('pv_driver.py'),pvTopCheck:await assetScript('check_top.rb'),pvFeolDeck:await write(root,'assets/feol.lydrc','# feol deck'),pdkDrcDeck:await write(root,'assets/drc.drc','# drc deck'),pdkLvsDeck:await write(root,'assets/lvs.lvs','# lvs deck'),
  pexDriver:await assetScript('pex_kpex.py'),charBridge:await assetScript('char_bridge.py'),
 };
 const bridgeTemplate=await write(root,'bridge-template.json',JSON.stringify(options.template??spec.template));
 const processFenceEvidence=await write(root,'process-fence.json',JSON.stringify({schemaVersion:'acg.pex-process-fence.v1',pexDriverSha256:assets.pexDriver.sha256,sameProcessGroup:true,cancelTest:'PASS',hardKillTest:'PASS'}));
 const interpreter='/usr/bin/python3';
 const baseRuntime={
  pexInventory:await write(root,'runtime/pex-inventory.json','{}'),charInventory:await write(root,'runtime/char-inventory.json','{}'),runtimeVerifier:await assetScript('verify.py'),
  pexTemplate:await write(root,'runtime/pex-template.json','{}'),bridgeTemplate,pexDriver:assets.pexDriver,charBridge:assets.charBridge,scanLibchar:await assetScript('scan_libchar.py'),
  ppaCharacterize:await assetScript('characterize.py'),processFenceEvidence,pexInterpreter:interpreter,charInterpreter:interpreter,
 };
 const producerKey=RETAINED_LAYOUT_PRODUCER_KEY[charCategory];
 const producerRef=await repoScript(spec.producerScript);
 const runtime:{[key:string]:unknown}={...baseRuntime,[producerKey]:producerRef,...(options.producers??{})};
 if(options.unknownRuntimeKey)runtime.unknownProducer=producerRef;
 const imageInspection=await write(root,'image-inspection.json',JSON.stringify([{Id:imageId,Digest:`sha256:`+imageDigest}]));
 const config={
  schemaVersion:'acg.retained-layout-config.v1',status:'diagnostic-ineligible',publicRuntimeEnabled:false,imageId,imageDigest,imageInspection,
  containerStorage:{graphRoot,runRoot,xdgRuntimeDir},pdkRoot,pdkInventory:await write(root,'pdk-inventory.json','{}'),nativeProfile:profile,
  assets,cell:{master:spec.master,subckt:spec.subckt,height:spec.height,charCategory,netlist,gds,lef,lefEvidence,pv,pex,extractionEvidence,liberty:null},
  layoutGeneration:{producer:layoutProducer,request:layoutRequest},charRuntime:runtime,provenance,limitations:['declared retained layout only; not qualification'],
 };
 const configRef=await write(root,'retained-layout-config.json',JSON.stringify(config));
 podman.stdout=JSON.stringify([{Id:imageId,Digest:`sha256:${imageDigest}`}]);
 return {root,write,configRef,config,producerRef,producerKey,imageId,imageDigest,provenance,layoutProducer,layoutRequest,netlist,gds,lef,lefEvidence,pv,pex,extractionEvidence,spec,charCategory,profile,assets};
}
const podmanPath='/usr/bin/podman';

describe('declared retained-layout configuration classes',()=>{
 test('loads a static-tie retained-layout configuration with its declared static producer',async()=>{
  const fixture=await layoutFixture({charCategory:'static-tie'});
  const loaded=await loadAcgRetainedLayoutConfig(fixture.configRef,podmanPath);
  expect(loaded.cell.charCategory).toBe('static-tie');
  expect(loaded.cell.height).toBe(7);
  expect(loaded.charRuntime.staticChar?.sha256).toBe(fixture.producerRef.sha256);
  expect(loaded.charRuntime.latchProducer ?? null).toBeNull();
  expect(loaded.charRuntime.sequentialProducer ?? null).toBeNull();
 });
 test('loads a sequential retained-layout configuration with its declared sequential producer',async()=>{
  const fixture=await layoutFixture({charCategory:'sequential'});
  const loaded=await loadAcgRetainedLayoutConfig(fixture.configRef,podmanPath);
  expect(loaded.cell.charCategory).toBe('sequential');
  expect(loaded.charRuntime.sequentialProducer?.sha256).toBe(fixture.producerRef.sha256);
  expect(loaded.charRuntime.staticChar ?? null).toBeNull();
 });
 test('keeps the existing transparent-latch retained-layout configuration loading unchanged',async()=>{
  const fixture=await layoutFixture({charCategory:'transparent-latch'});
  const loaded=await loadAcgRetainedLayoutConfig(fixture.configRef,podmanPath);
  expect(loaded.cell.charCategory).toBe('transparent-latch');
  expect(loaded.charRuntime.latchProducer?.sha256).toBe(fixture.producerRef.sha256);
  expect(loaded.charRuntime.staticChar ?? null).toBeNull();
 });
 test('rejects a class producer bound under the wrong runtime key',async()=>{
  const wrong=await repoScript('latch_producer.py');
  const fixture=await layoutFixture({charCategory:'static-tie',producers:{latchProducer:wrong}});
  await expect(loadAcgRetainedLayoutConfig(fixture.configRef,podmanPath)).rejects.toThrow(/producer does not match the cell class: latchProducer/);
 });
 test('rejects a class runtime without its declared producer',async()=>{
  const missingStatic=await layoutFixture({charCategory:'static-tie',producers:{staticChar:null}});
  await expect(loadAcgRetainedLayoutConfig(missingStatic.configRef,podmanPath)).rejects.toThrow(/requires the declared staticChar producer/);
  const missingSequential=await layoutFixture({charCategory:'sequential',producers:{sequentialProducer:null}});
  await expect(loadAcgRetainedLayoutConfig(missingSequential.configRef,podmanPath)).rejects.toThrow(/requires the declared sequentialProducer producer/);
 });
 test('rejects a characterization template whose schema differs from the cell class',async()=>{
  const staticWithLatch=await layoutFixture({charCategory:'static-tie',template:{schemaVersion:'acg.latch-producer-request.v1',cellName:'research_tiehi_inv_v1'}});
  await expect(loadAcgRetainedLayoutConfig(staticWithLatch.configRef,podmanPath)).rejects.toThrow(/Invalid static-tie characterization request template/);
  const sequentialWithLatch=await layoutFixture({charCategory:'sequential',template:{schemaVersion:'acg.latch-producer-request.v1',cellName:'research_composed_dff_reset'}});
  await expect(loadAcgRetainedLayoutConfig(sequentialWithLatch.configRef,podmanPath)).rejects.toThrow(/Invalid sequential characterization request template/);
  const latchWithSequential=await layoutFixture({charCategory:'transparent-latch',template:{schemaVersion:'acg.dff-producer-request.v1',cellName:'research_hierarchical_latch'}});
  await expect(loadAcgRetainedLayoutConfig(latchWithSequential.configRef,podmanPath)).rejects.toThrow(/Invalid latch characterization request template/);
  const staticWithInputs=await layoutFixture({charCategory:'static-tie',template:{schemaVersion:'acg.static-char.v1',scanLibcharConfig:{cells:[{name:'research_tiehi_inv_v1',inputs:['A']}]}}});
  await expect(loadAcgRetainedLayoutConfig(staticWithInputs.configRef,podmanPath)).rejects.toThrow(/Invalid static-tie characterization request template/);
 });
 test('rejects profile/cell class mismatches, unsupported classes and unknown runtime keys',async()=>{
  const profileMismatch=await layoutFixture({charCategory:'static-tie',profileCell:{charCategory:'transparent-latch'}});
  await expect(loadAcgRetainedLayoutConfig(profileMismatch.configRef,podmanPath)).rejects.toThrow(/profile cell differs/);
  const heightMismatch=await layoutFixture({charCategory:'static-tie',profileCell:{height:9}});
  await expect(loadAcgRetainedLayoutConfig(heightMismatch.configRef,podmanPath)).rejects.toThrow(/profile cell differs/);
  const unsupported=await layoutFixture({charCategory:'static-tie'});
  const unsupportedConfig=JSON.parse(JSON.stringify(unsupported.config)) as Record<string,unknown>;
  (unsupportedConfig.cell as Record<string,unknown>).charCategory='unsupported';
  await writeFile(unsupported.configRef.path,JSON.stringify(unsupportedConfig));
  const unsupportedRef={path:unsupported.configRef.path,sha256:sha(await readFile(unsupported.configRef.path))};
  await expect(loadAcgRetainedLayoutConfig(unsupportedRef,podmanPath)).rejects.toThrow(/Invalid retained layout cell identity/);
  const unknownKey=await layoutFixture({charCategory:'static-tie',unknownRuntimeKey:true});
  await expect(loadAcgRetainedLayoutConfig(unknownKey.configRef,podmanPath)).rejects.toThrow(/Invalid retained layout characterization configuration/);
 });
});

async function catalogFixture(options:{catalogClass?:LayoutClass;producerMismatch?:boolean;omitProducer?:boolean;layoutClass?:LayoutClass}={}){
 const layout=await layoutFixture({charCategory:options.layoutClass??options.catalogClass??'static-tie'});
 const root=layout.root;
 const topConfig7=await write(root,'top/config7.json',JSON.stringify({track_num:7,common:'x'}));
 const topConfig9=await write(root,'top/config9.json',JSON.stringify({track_num:9,common:'x'}));
 const topLef7=await write(root,'top/lef7.json',JSON.stringify({siteHeightNm:2100,scope:'provisional research SITE'}));
 const topLef9=await write(root,'top/lef9.json',JSON.stringify({siteHeightNm:2700,scope:'provisional research SITE'}));
 const sharedAssets=Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','modelInventory','modelVariant'].map(key=>[key,{path:`/admin/${key}`,sha256:'1'.repeat(64)}]));
 const topConfig=(generation:Ref,lef:Ref)=>({configSha256:'f'.repeat(64),imageId:'c'.repeat(64),imageDigest:'d'.repeat(64),nativeProfile:{path:'/admin/profile',sha256:'2'.repeat(64)},pdkInventory:{path:'/admin/pdk',sha256:'3'.repeat(64)},generation:{config:generation,rules:{path:'/admin/rules',sha256:'e'.repeat(64)},netlist:{path:'/admin/net',sha256:'f'.repeat(64)}},assets:{...sharedAssets,lefProfile:lef},charRuntime:{runtimeVerifier:{path:'/admin/verifier',sha256:'4'.repeat(64)}}});
 loadDiagnosticConfig.mockImplementation(async(ref:Ref)=>{
  if(ref.path==='/admin/7')return topConfig(topConfig7,topLef7);
  if(ref.path==='/admin/9')return topConfig(topConfig9,topLef9);
  throw new Error('unexpected diagnostic config');
 });
 const catalogClass=options.catalogClass??'static-tie';
 const declaredProducer={...layout.producerRef,...(options.producerMismatch?{sha256:'9'.repeat(64)}:{})};
 const semantics=catalogClass==='static-tie'
  ?{outputPin:'HI',powerPin:'VDD',groundPin:'VSS',constant:1,...(options.omitProducer?{}:{producer:declaredProducer})}
  :catalogClass==='transparent-latch'?{dataPin:'D',enablePin:'GATE_N',enablePolarity:'low',outputPin:'Q',powerPin:'VDD',groundPin:'VSS',producer:declaredProducer}
  :{clockPin:'CLK',dataPin:'D',outputPin:'Q',powerPin:'VDD',groundPin:'VSS',asyncControl:{pin:'RESET_B',kind:'reset',activeLevel:'low'},...(options.omitProducer?{}:{producer:declaredProducer})};
 const functionName=catalogClass==='static-tie'?'TIEHI':catalogClass==='transparent-latch'?'LATCH_N':'DFF_RESET';
 const master=classSpec[catalogClass].master;
 const cell={charCategory:catalogClass,charSemantics:semantics,config:layout.configRef,controls:{arrangements:['fold'],accessCombinations:[[1,0]]},function:functionName,generationSource:'retained-layout',height:layout.spec.height,id:`retained_${functionName.toLowerCase()}`,master,subckt:master};
 const catalogRef=await write(root,'experimental-catalog.json',JSON.stringify({schemaVersion:'acg.experimental-catalog.v3',scope:'research-diagnostic-only',entries:[{tracks:7,config:{path:'/admin/7',sha256:'a'.repeat(64)}},{tracks:9,config:{path:'/admin/9',sha256:'b'.repeat(64)}}],cells:[cell]}));
 return {catalogRef,layout,cellId:cell.id};
}
describe('declared retained-layout catalog producer binding',()=>{
 test.each(['sequential','transparent-latch'] as const)('requires complete routed signal evidence for %s and a measured threshold request',async catalogClass=>{
  const {catalogRef,layout,cellId}=await catalogFixture({catalogClass});
  const {root,gds,lef,spec,config}=layout;
  const catalog=JSON.parse(await readFile(catalogRef.path,'utf8'));
  const profile=JSON.parse(await readFile(layout.profile.path,'utf8'));
  const signals=Object.keys(classPins[catalogClass]).filter(pin=>!['VSS','VDD'].includes(pin)).sort();
  const proof={master:spec.master,physical:gds,abstract:lef,routerViolations:0,detectedOpenControls:signals,
   landings:Object.fromEntries(signals.map((pin,i)=>[pin,{localNm:[230+i*460,510],windowNm:[70+i*460,380,390+i*460,640]}])),
   layout:await write(root,'route.def','test DEF'),database:await write(root,'route.odb','test database')};
  async function load(phase:number){
   profile.routedAccess=await write(root,'proof.json',JSON.stringify(proof));
   config.nativeProfile=await write(root,'profile.json',JSON.stringify(profile));
   catalog.cells[0].config=await write(root,'cfg.json',JSON.stringify(config));
   catalog.cells[0].controls.accessCombinations=[[1,phase]];
   return loadAcgExperimentalCatalog(await write(root,'catalog.json',JSON.stringify(catalog)),podmanPath);
  }
  const loaded=await load(1);
  expect(catalogCellIdentity(loaded,cellId,9,1,'fold',1,1).identity.variables.pin_offset_phase).toBe(1);
  expect(()=>catalogCellIdentity(loaded,cellId,9,1.048707942956246,'fold',1,1)).toThrow(/Missing measured characterization/);
  for(const scale of [.95,1.05])expect(()=>catalogCellIdentity(loaded,cellId,9,scale,'fold',1,1)).toThrow(/Missing measured characterization/);
  await expect(load(0)).rejects.toThrow(/differs from the routed layout/);
  delete proof.landings[catalogClass==='sequential'?'RESET_B':'GATE_N'];
  await expect(load(1)).rejects.toThrow(/Routed access evidence differs/);
 });
 test('binds the class producer to the loaded runtime for static-tie and sequential entries',async()=>{
  for(const catalogClass of ['static-tie','sequential'] as const){
   const fixture=await catalogFixture({catalogClass});
   const catalog=await loadAcgExperimentalCatalog(fixture.catalogRef,podmanPath);
   const entry=catalog.cells?.get(fixture.cellId);
   expect(entry?.generationSource).toBe('retained-layout');
   expect(entry?.retainedLayout?.cell.charCategory).toBe(catalogClass);
   const identity=catalogCellIdentity(catalog,fixture.cellId,fixture.layout.spec.height,1,'fold',1,0).identity;
   expect(identity.sourceHashes.retainedLayoutProducer).toBe(fixture.layout.layoutProducer.sha256);
   expect(identity.sourceHashes.retainedLayoutRequest).toBe(fixture.layout.layoutRequest.sha256);
  }
 });
 test('rejects a catalog entry whose declared producer hash differs from the loaded class producer',async()=>{
  const fixture=await catalogFixture({catalogClass:'static-tie',producerMismatch:true});
  await expect(loadAcgExperimentalCatalog(fixture.catalogRef,podmanPath)).rejects.toThrow(/Retained layout characterization producer binding differs/);
 });
 test('rejects a catalog entry without a declared producer binding',async()=>{
  const fixture=await catalogFixture({catalogClass:'static-tie',omitProducer:true});
  await expect(loadAcgExperimentalCatalog(fixture.catalogRef,podmanPath)).rejects.toThrow(/Retained layout characterization producer binding differs/);
 });
 test('rejects a catalog entry whose class differs from the loaded runtime class',async()=>{
  const fixture=await catalogFixture({catalogClass:'sequential',layoutClass:'static-tie'});
  await expect(loadAcgExperimentalCatalog(fixture.catalogRef,podmanPath)).rejects.toThrow(/Retained layout runtime configuration cell differs/);
 });
});

const runtimeRef:Ref={path:'/runtime',sha256:'a'.repeat(64)};
function catalogRuntime(layoutClass:LayoutClass,producer:Ref){
 const producerKey=RETAINED_LAYOUT_PRODUCER_KEY[layoutClass];
 const spec=classSpec[layoutClass];
 return {configSha256:'d'.repeat(64),imageId:'1'.repeat(64),imageDigest:'2'.repeat(64),containerStorage:{graphRoot:'/g',runRoot:'/r',xdgRuntimeDir:'/x'},pdkRoot:'/pdk',pdkInventory:runtimeRef,nativeProfile:{path:'/np',sha256:'3'.repeat(64)},referenceScale:1,substrate:'VSS',
  assets:Object.fromEntries(['lefProfile','pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','modelInventory','modelVariant'].map(key=>[key,{path:`/a/${key}`,sha256:'4'.repeat(64)}])),
  charRuntime:{[producerKey]:producer,pexInventory:runtimeRef,charInventory:runtimeRef,runtimeVerifier:runtimeRef,pexTemplate:runtimeRef,bridgeTemplate:runtimeRef,pexDriver:runtimeRef,charBridge:runtimeRef,scanLibchar:runtimeRef,ppaCharacterize:runtimeRef,processFenceEvidence:runtimeRef,pexInterpreter:'/usr/bin/python3',charInterpreter:'/usr/bin/python3'},
  cell:{master:spec.master,subckt:spec.subckt,height:spec.height,charCategory:layoutClass,netlist:{path:'/c/net',sha256:'5'.repeat(64)},gds:{path:'/c/gds',sha256:'6'.repeat(64)},lef:{path:'/c/lef',sha256:'7'.repeat(64)},lefEvidence:{path:'/c/lefe',sha256:'8'.repeat(64)},pv:{path:'/c/pv',sha256:'9'.repeat(64)},pex:{path:'/c/pex',sha256:'a'.repeat(64)},extractionEvidence:{path:'/c/ex',sha256:'b'.repeat(64)},liberty:null},
  layoutGeneration:{producer:{path:'/l/p',sha256:'c'.repeat(64)},request:{path:'/l/r',sha256:'d'.repeat(64)}},provenance:{path:'/prov',sha256:'e'.repeat(64)},limitations:['declared retained layout only']};
}
function preflightFixtureDirs(){const dir=mkdtempSync(path.join(tmpdir(),'acg-retained-layout-preflight-'));preflightDirs.push(dir);return dir;}
const preflightDirs:string[]=[];
afterEach(()=>{for(const dir of preflightDirs.splice(0))rmSync(dir,{recursive:true,force:true});});
function preflightGroup(manifests:{height:7|9;data:unknown}[]){
 const dir=preflightFixtureDirs();
 const writeSync=(value:unknown)=>{const data=JSON.stringify(value),file=path.join(dir,`m-${sha(data).slice(0,12)}.json`);writeFileSync(file,data);return {path:file,sha256:sha(data)};};
 const byHeight=new Map(manifests.map(entry=>[entry.height,writeSync(entry.data)]));
 const coords=['h7-v095','h7-v105','h9-v095','h9-v105'] as const;
 return {id:'g',label:'g',points:Object.fromEntries(coords.map((coordinate,index)=>[coordinate,{manifest:byHeight.get(index<2?7:9),settings:{nativeProfiles:{},qualification:runtimeRef}}]))} as never;
}
const requirement=(id:string,fn:string,entry:string)=>({id,function:fn,sourceOfficialMaster:`official_${fn.toLowerCase()}`,catalogEntry:entry});
function preflightCatalog(entries:Record<string,unknown>){
 return {catalogSha256:'f'.repeat(64),entries:new Map([[7,{ref:runtimeRef,config:{}}],[9,{ref:runtimeRef,config:{}}]]),cells:new Map(Object.entries(entries))} as unknown as AcgExperimentalCatalog;
}
describe('declared retained-layout preflight dispatch',()=>{
 test('treats bound retained-layout runtime cells of any class as dispatchable',async()=>{
  const staticProducer:Ref={path:'/p/static_char.py',sha256:'a'.repeat(64)},sequentialProducer:Ref={path:'/p/dff_producer.py',sha256:'b'.repeat(64)};
  const manifests=[{height:7 as const,data:{schemaVersion:'acg.research-library-requirements.v3',height:7,items:[requirement('tiehi_7t','TIEHI','retained_tiehi')],unsupported:[]}},{height:9 as const,data:{schemaVersion:'acg.research-library-requirements.v3',height:9,items:[requirement('dff_reset_9t','DFF_RESET','retained_dff_reset')],unsupported:[]}}];
  const catalog=preflightCatalog({
   retained_tiehi:{id:'retained_tiehi',master:'research_tiehi_inv_v1',subckt:'research_tiehi_inv_v1',function:'TIEHI',height:7,charCategory:'static-tie',generationSource:'retained-layout',charSemantics:{outputPin:'HI',powerPin:'VDD',groundPin:'VSS',constant:1,producer:staticProducer},retainedLayout:catalogRuntime('static-tie',staticProducer)},
   retained_dff_reset:{id:'retained_dff_reset',master:'research_composed_dff_reset',subckt:'research_composed_dff_reset',function:'DFF_RESET',height:9,charCategory:'sequential',generationSource:'retained-layout',charSemantics:{clockPin:'CLK',dataPin:'D',outputPin:'Q',powerPin:'VDD',groundPin:'VSS',asyncControl:{pin:'RESET_B',kind:'reset',activeLevel:'low'},producer:sequentialProducer},retainedLayout:catalogRuntime('sequential',sequentialProducer)},
  });
  const missing = await researchLibraryPreflight(preflightGroup(manifests),catalog,{arrangement:'fold',count:1,phase:0});
  expect(missing.issues.map(({coordinate,code}) => ({coordinate,code}))).toEqual([
   {coordinate:'h9-v095',code:'coordinate-measurement-missing'},
   {coordinate:'h9-v105',code:'coordinate-measurement-missing'}
  ]);
  catalog.cells!.get('retained_dff_reset')!.retainedLayout!.charRuntime.coordinateTemplates = {
   '0.95': {path:'/measure/095.json',sha256:'6'.repeat(64)},
   '1.05': {path:'/measure/105.json',sha256:'7'.repeat(64)}
  };
  const result=await researchLibraryPreflight(preflightGroup(manifests),catalog,{arrangement:'fold',count:1,phase:0});
  expect(result).toEqual({ready:true,issues:[]});
 });
 test('reports a missing class producer binding as producer-not-integrated',async()=>{
  const staticProducer:Ref={path:'/p/static_char.py',sha256:'a'.repeat(64)};
  const manifests=[{height:7 as const,data:{schemaVersion:'acg.research-library-requirements.v3',height:7,items:[requirement('tiehi_7t','TIEHI','retained_tiehi')],unsupported:[]}},{height:9 as const,data:{schemaVersion:'acg.research-library-requirements.v3',height:9,items:[requirement('tiehi_9t','TIEHI','retained_tiehi')],unsupported:[]}}];
  const catalog=preflightCatalog({
   retained_tiehi:{id:'retained_tiehi',master:'research_tiehi_inv_v1',subckt:'research_tiehi_inv_v1',function:'TIEHI',height:7,charCategory:'static-tie',generationSource:'retained-layout',charSemantics:{outputPin:'HI',powerPin:'VDD',groundPin:'VSS',constant:1},retainedLayout:catalogRuntime('static-tie',staticProducer)},
  });
  const result=await researchLibraryPreflight(preflightGroup(manifests),catalog,{arrangement:'fold',count:1,phase:0});
  expect(result.ready).toBe(false);
  const h7=result.issues.filter(issue=>issue.coordinate==='h7-v095');
  expect(h7).toHaveLength(1);
  expect(h7[0]).toMatchObject({master:'tiehi_7t',code:'producer-not-integrated'});
  expect(h7[0]!.message).toContain('staticChar');
 });
 test('keeps the declared retained-layout fallback without runtime configuration reporting its precise gaps',async()=>{
  const manifests=[{height:7 as const,data:{schemaVersion:'acg.research-library-requirements.v3',height:7,items:[requirement('tiehi_7t','TIEHI','declared_tiehi')],unsupported:[]}},{height:9 as const,data:{schemaVersion:'acg.research-library-requirements.v3',height:9,items:[requirement('tiehi_9t','TIEHI','declared_tiehi')],unsupported:[]}}];
  const catalog=preflightCatalog({
   declared_tiehi:{id:'declared_tiehi',master:'research_tiehi_inv_v1',subckt:'research_tiehi_inv_v1',function:'TIEHI',height:7,charCategory:'static-tie',generationSource:'retained-layout',charSemantics:{outputPin:'HI',powerPin:'VDD',groundPin:'VSS',constant:1},retained:{ref:{path:'/retained/config.json',sha256:'1'.repeat(64)},config:{cell:{master:'research_tiehi_inv_v1',subckt:'research_tiehi_inv_v1'},layoutGeneration:{producer:{path:'/l/p',sha256:'2'.repeat(64)},request:{path:'/l/r',sha256:'3'.repeat(64)}}},sourceHashes:{},provenancePath:'/retained/provenance.json'}},
  });
  const result=await researchLibraryPreflight(preflightGroup(manifests),catalog,{arrangement:'fold',count:1,phase:0});
  const h7=result.issues.filter(issue=>issue.coordinate==='h7-v095').map(issue=>issue.code).sort();
  expect(h7).toEqual(['generation-source-missing','producer-not-integrated']);
 });
});
