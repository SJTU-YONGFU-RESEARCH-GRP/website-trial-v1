import {describe,it,expect,vi} from 'vitest';
import {mkdtemp,mkdir,writeFile,rm,readFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {createHash} from 'node:crypto';
const load=vi.hoisted(()=>vi.fn());
vi.mock('../../server/modules/acgCellgen/diagnosticConfig.ts',async importOriginal=>{
 const original=await importOriginal<typeof import('../../server/modules/acgCellgen/diagnosticConfig.ts')>();
 return {...original,loadAcgDiagnosticConfig:load};
});
import {verifiedFile} from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import {loadAcgExperimentalCatalog,catalogCellIdentity,catalogCellGenerationSource,catalogCellDerivative,catalogCellDerivativeBinding} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
const hash=(s:string|Buffer)=>createHash('sha256').update(s).digest('hex');
const repoRoot=fileURLToPath(new URL('../../',import.meta.url));
type Ref={path:string;sha256:string};
const controls={arrangements:['fold'],accessCombinations:[[1,0]]};
const realScript=async(name:string):Promise<Ref>=>{const file=path.join(repoRoot,'scripts','acg_cellgen',name);return {path:file,sha256:hash(await readFile(file))};};
const tieProducer=async():Promise<Ref>=>{try{return await realScript('static_char.py');}catch{return realScript('char_bridge.py');}};
async function makeFile(root:string,name:string,content:string):Promise<Ref>{const file=path.join(root,name);await writeFile(file,content);return {path:file,sha256:hash(content)};}
const tiePins={HI:'OUTPUT',VDD:'POWER',VSS:'GROUND'},tieloPins={LO:'OUTPUT',VDD:'POWER',VSS:'GROUND'},ffPins={CLK:'INPUT',D:'INPUT',Q:'OUTPUT',RESET_B:'INPUT',VDD:'POWER',VSS:'GROUND'},latchPins={D:'INPUT',GATE_N:'INPUT',Q:'OUTPUT',VDD:'POWER',VSS:'GROUND'};
const tiehiSemantics={outputPin:'HI',powerPin:'VDD',groundPin:'VSS',constant:1};
const dffSemantics={clockPin:'CLK',dataPin:'D',outputPin:'Q',powerPin:'VDD',groundPin:'VSS',asyncControl:{pin:'RESET_B',kind:'reset',activeLevel:'low'}};
const latchSemantics={dataPin:'D',enablePin:'GATE_N',outputPin:'Q',powerPin:'VDD',groundPin:'VSS',enablePolarity:'low'};
type RetainedOptions={master:string;subckt:string;height?:7|9;charCategory:'static-tie'|'sequential'|'transparent-latch';pins:Record<string,string>;producer?:Ref;producerKey?:string;pex?:unknown;extractionEvidence?:unknown;provenance?:string;limitations?:unknown;lefPins?:Record<string,string>;netlistSubckt?:string;cellPatch?:Record<string,unknown>};
async function retainedFiles(root:string,label:string,options:RetainedOptions){
 const height=options.height??9,files:Record<string,Ref>={};
 for(const name of ['gds','lef','lefEvidence','pv'] as const)files[name]=await makeFile(root,`${label}-${name}`,`${label}-${name}-bytes`);
 files.netlist=await makeFile(root,`${label}-netlist.sp`,`.SUBCKT ${options.netlistSubckt??options.subckt} VSS Q VDD\nX1 VSS Q VDD model\n.ENDS\n`);
 files.pex=await makeFile(root,`${label}-pex.sp`,'pex');
 files.extractionEvidence=await makeFile(root,`${label}-extraction.json`,'{"schemaVersion":"acg.extracted-spice.v1"}');
 files.liberty=await makeFile(root,`${label}.lib`,'library(fixture){}');
 files.provenance=await makeFile(root,`${label}-provenance.json`,options.provenance??JSON.stringify({schemaVersion:'acg.retained-cell-provenance.v1',note:label}));
 files.lefProfile=await makeFile(root,`${label}-lef-profile.json`,JSON.stringify({pins:options.lefPins??options.pins,rowCount:1,schemaVersion:'acg.lef.diagnostic-profile.v1',scope:'provisional research SITE; no abutment',siteHeightNm:height*300,siteWidthNm:30,subckt:options.subckt}));
 const classRuntime={bridgeTemplate:null,staticChar:null,sequentialProducer:null,latchProducer:null} as Record<string,Ref|null>;
 if(options.producer && options.producerKey)classRuntime[options.producerKey]=options.producer;
 const config={schemaVersion:'acg.retained-cell-config.v1',status:'diagnostic-ineligible',publicRuntimeEnabled:false,
  cell:{master:options.master,subckt:options.subckt,height,charCategory:options.charCategory,netlist:files.netlist,gds:files.gds,lef:files.lef,lefEvidence:files.lefEvidence,pv:files.pv,pex:options.pex===undefined?files.pex:options.pex,extractionEvidence:options.extractionEvidence===undefined?files.extractionEvidence:options.extractionEvidence,liberty:files.liberty,...(options.cellPatch??{})},
  lefProfile:files.lefProfile,provenance:files.provenance,parentGeneration:null,charRuntime:classRuntime,
  limitations:options.limitations??['retained source only; platform generation not integrated']};
 const ref=await makeFile(root,`${label}-retained.json`,JSON.stringify(config));
 return {ref,files};
}
/** Build a v3 catalog: 6 native-MR combinational + 5 retained 9T + 5 config-null 7T retained-input entries. */
async function v3Fixture(root:string){
 const topConfig7=await makeFile(root,'top-gen7.json',JSON.stringify({track_num:7,common:'x'}));
 const topConfig9=await makeFile(root,'top-gen9.json',JSON.stringify({track_num:9,common:'x'}));
 const topLef7=await makeFile(root,'top-lef7.json',JSON.stringify({siteHeightNm:2100,scope:'provisional research SITE'}));
 const topLef9=await makeFile(root,'top-lef9.json',JSON.stringify({siteHeightNm:2700,scope:'provisional research SITE'}));
 const sharedAssets=Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','modelInventory','modelVariant'].map(key=>[key,{path:`/admin/${key}`,sha256:'1'.repeat(64)}]));
 const topConfig=(gen:Ref,lef:Ref)=>({configSha256:'f'.repeat(64),imageId:'c'.repeat(64),imageDigest:'d'.repeat(64),nativeProfile:{path:'/admin/profile',sha256:'2'.repeat(64)},pdkInventory:{path:'/admin/pdk',sha256:'3'.repeat(64)},generation:{config:gen,rules:{path:'/admin/rules',sha256:'e'.repeat(64)},netlist:{path:'/admin/net',sha256:'f'.repeat(64)}},assets:{...sharedAssets,lefProfile:lef},charRuntime:{runtimeVerifier:{path:'/admin/verifier',sha256:'4'.repeat(64)}}});
 const top7=topConfig(topConfig7,topLef7),top9=topConfig(topConfig9,topLef9);
 const entries=[{tracks:7,config:{path:'/admin/7',sha256:'a'.repeat(64)}},{tracks:9,config:{path:'/admin/9',sha256:'b'.repeat(64)}}];
 const configFiles=new Map<string,unknown>([['/admin/7',top7],['/admin/9',top9]]);
 const cells:Record<string,unknown>[]=[];
 for(let index=0;index<6;index++){
  const id=`cell_${index}`,subckt=`sub_${index}`,height=index<3?7:9;
  const generation=await makeFile(root,`cell${index}-generation.json`,JSON.stringify({tech:'sky130',track_num:height}));
  const netlist=await makeFile(root,`cell${index}.sp`,`.subckt ${subckt} A Y VDD VSS\n.ends ${subckt}\n`);
  const lef=await makeFile(root,`cell${index}-lef.json`,JSON.stringify({pins:{A:'INPUT',Y:'OUTPUT',VDD:'POWER',VSS:'GROUND'},rowCount:1,schemaVersion:'acg.lef.diagnostic-profile.v1',scope:'provisional research SITE; no abutment',siteHeightNm:height*300,siteWidthNm:30,subckt}));
  const bridge=await makeFile(root,`cell${index}-bridge.json`,JSON.stringify({scanLibcharConfig:{cells:[{inputs:['A'],output:'Y',power:'VDD',ground:'VSS',function:'!A',truthTable:{'0':1,'1':0}}]}}));
  const cfg={...top7,generation:{config:generation,rules:top7.generation.rules,netlist},assets:{...sharedAssets,lefProfile:lef},charRuntime:{bridgeTemplate:bridge}};
  const configRef={path:`/admin/cell-${index}`,sha256:String(index+5).repeat(64)};
  configFiles.set(configRef.path,cfg);
  cells.push({charCategory:'combinational',config:configRef,controls,function:['INV','NAND2','BUF'][index%3],height,id,master:`master_${index}`,subckt});
 }
 const boundProducer=await tieProducer(),otherProducer=await realScript('sequential_characterization.py');
 const derivativeProducer=await realScript('source_derivative.py');
 const [parentGds,parentLef,layerMapSource,lefWriter]=await Promise.all([
  makeFile(root,'derivative-parent-gds.bin','parent-gds'),
  makeFile(root,'derivative-parent-lef.lef','parent-lef'),
  makeFile(root,'derivative-layer-map.json',JSON.stringify({name:'sky130_research_v5',schemaVersion:'acg.lef.layer-map.v3',scope:'provisional research SITE'})),
  makeFile(root,'derivative-lef-writer.py','# pinned lef writer fixture'),
 ]);
 const derivativePayload={schemaVersion:'acg.source-derivative.v1',mode:'parent-gate-bridge',
  parent:{gds:parentGds,lef:parentLef,source:null as unknown as Ref},
  layerMapSource,lefWriter,
  frame:{dbuUm:0.00025,nominalSizeNm:[9390,2700],siteWidthNm:30,siteHeightNm:2700,rowCount:1},
  bridgeLayer:[68,20],
  derivedLayerMap:{name:'sky130_research_v5',schemaVersion:'acg.lef.layer-map.v3',scope:'provisional research SITE'},
  cells:[{name:'m_tiehi',output:'HI',function:'1',gateSupply:'VDD',bridgeBoxNm:[0,0,9390,2700],netlist:null as unknown as Ref},{name:'m_tielo',output:'LO',function:'0',gateSupply:'VSS',bridgeBoxNm:[0,0,9390,2700],netlist:null as unknown as Ref}]};
 const retained={
  tiehi:await retainedFiles(root,'tiehi',{master:'m_tiehi',subckt:'tie_cell',charCategory:'static-tie',pins:tiePins,producer:boundProducer,producerKey:'staticChar'}),
  tielo:await retainedFiles(root,'tielo',{master:'m_tielo',subckt:'tielo_cell',charCategory:'static-tie',pins:tieloPins,lefPins:tieloPins}),
  dff:await retainedFiles(root,'dff',{master:'m_dff',subckt:'dff_cell',charCategory:'sequential',pins:ffPins}),
  dffSet:await retainedFiles(root,'dff-set',{master:'m_dff_set',subckt:'dff_set_cell',charCategory:'sequential',pins:ffPins}),
  latch:await retainedFiles(root,'latch',{master:'m_latch',subckt:'latch_cell',charCategory:'transparent-latch',pins:latchPins}),
 };
 derivativePayload.parent.source=retained.tiehi.files.netlist;
 derivativePayload.cells[0]!.netlist=retained.tiehi.files.netlist;
 derivativePayload.cells[1]!.netlist=retained.tielo.files.netlist;
 const derivativeRequest=await makeFile(root,'tie-source-derivative-request.json',JSON.stringify(derivativePayload));
 const derivative={producer:derivativeProducer,request:derivativeRequest};
 const retainedCells=[
  {charCategory:'static-tie',charSemantics:{...tiehiSemantics,producer:boundProducer},config:retained.tiehi.ref,controls,function:'TIEHI',generationSource:'retained-derivative',height:9,id:'ibex_tiehi_9t',master:'m_tiehi',subckt:'tie_cell'},
  {charCategory:'static-tie',charSemantics:{outputPin:'LO',powerPin:'VDD',groundPin:'VSS',constant:0},config:retained.tielo.ref,controls,function:'TIELO',generationSource:'retained-input',height:9,id:'ibex_tielo_9t',master:'m_tielo',subckt:'tielo_cell'},
  {charCategory:'sequential',charSemantics:dffSemantics,config:retained.dff.ref,controls,function:'DFF_RESET',generationSource:'retained-input',height:9,id:'ibex_dff_reset_9t',master:'m_dff',subckt:'dff_cell'},
  {charCategory:'sequential',charSemantics:{...dffSemantics,asyncControl:{pin:'RESET_B',kind:'set',activeLevel:'high'}},config:retained.dffSet.ref,controls,function:'DFF_SET',generationSource:'retained-input',height:9,id:'ibex_dff_set_9t',master:'m_dff_set',subckt:'dff_set_cell'},
  {charCategory:'transparent-latch',charSemantics:latchSemantics,config:retained.latch.ref,controls,function:'LATCH_N',generationSource:'retained-input',height:9,id:'ibex_latch_n_9t',master:'m_latch',subckt:'latch_cell'},
 ];
 const absentSpecs=[['tiehi','TIEHI','static-tie',tiehiSemantics],['tielo','TIELO','static-tie',{outputPin:'LO',powerPin:'VDD',groundPin:'VSS',constant:0}],['dff_reset','DFF_RESET','sequential',dffSemantics],['dff_set','DFF_SET','sequential',{...dffSemantics,asyncControl:{pin:'RESET_B',kind:'set',activeLevel:'high'}}],['latch_n','LATCH_N','transparent-latch',latchSemantics]] as const;
 for(const [name,fn,category,semantics] of absentSpecs)cells.push({charCategory:category,charSemantics:semantics,config:null,controls,function:fn,generationSource:'retained-input',height:7,id:`ibex_${name}_7t`,master:`master_${name}_7t`,subckt:`sub_${name}_7t`,sourceAbsenceReason:'No retained 7-track source exists for this class.'});
 cells.push(...retainedCells);
 const writeCatalog=async()=>makeFile(root,'experimental-catalog.json',JSON.stringify({schemaVersion:'acg.experimental-catalog.v3',scope:'research-diagnostic-only',entries,cells}));
 load.mockImplementation(async(ref:Ref)=>{const found=configFiles.get(ref.path);if(!found)throw new Error('unexpected config');return found;});
 return {entries,cells,writeCatalog,retained,otherProducer,configFiles,derivative,derivativePayload,derivativeProducer};
}
async function rewriteRetained(entry:Record<string,unknown>,fixturePath:Ref,name:string,patch:(config:Record<string,unknown>)=>void,root:string):Promise<void>{
 const config=JSON.parse((await readFile(fixturePath.path,'utf8')) as string) as Record<string,unknown>;patch(config);
 entry.config=await makeFile(root,name,JSON.stringify(config));
}
describe('experimental catalog',()=>{
 it('bounds administrator asset reads',async()=>{const root=await mkdtemp(path.join(tmpdir(),'acg-bound-'));try{const p=path.join(root,'asset');await writeFile(p,'12345');await expect(verifiedFile({path:p,sha256:hash('12345')},4)).rejects.toThrow(/size/);expect((await verifiedFile({path:p,sha256:hash('12345')},5)).toString()).toBe('12345');}finally{await rm(root,{recursive:true,force:true});}});
 it('accepts only pinned matched profiles and detects height/source tampering',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-catalog-'));
  try{
   const make=async(name:string,text:string)=>{const f=path.join(root,name);await writeFile(f,text);return {path:f,sha256:hash(text)};};
   const a=await make('config7',JSON.stringify({track_num:7,common:'x'})),b=await make('config9',JSON.stringify({track_num:9,common:'x'}));
   const l7=await make('lef7',JSON.stringify({siteHeightNm:2100,scope:'provisional research SITE'})),l9=await make('lef9',JSON.stringify({siteHeightNm:2700,scope:'provisional research SITE'}));
   const aRef={path:'/admin/7',sha256:'a'.repeat(64)},bRef={path:'/admin/9',sha256:'b'.repeat(64)};
   const makeConfig=(config:typeof a,lef:typeof l7)=>({configSha256:'f'.repeat(64),imageId:'c'.repeat(64),imageDigest:'d'.repeat(64),generation:{config,rules:{sha256:'e'.repeat(64)},netlist:{sha256:'f'.repeat(64)}},assets:{lefProfile:lef},charRuntime:{}});
   const aa=makeConfig(a,l7),bb=makeConfig(b,l9);load.mockImplementation(async(ref:{path:string})=>ref.path===aRef.path?aa:ref.path===bRef.path?bb:aa);
   const catalog=await make('catalog',JSON.stringify({schemaVersion:'acg.experimental-catalog.v1',scope:'research-diagnostic-only',entries:[{tracks:7,config:aRef},{tracks:9,config:bRef}]}));
   expect((await loadAcgExperimentalCatalog(catalog,'/podman')).entries.size).toBe(2);
   const net=await make('cell.sp','.subckt custom A Y VP VN\n.ends custom\n'), lf=await make('cell-lef.json',JSON.stringify({subckt:'custom',siteHeightNm:2100,scope:'provisional research SITE'})),bridge=await make('bridge.json',JSON.stringify({scanLibcharConfig:{cells:[{inputs:['A'],output:'Y',power:'VP',ground:'VN',function:'!A',truthTable:{'0':1,'1':0}}]}})), gc=await make('gen-custom',JSON.stringify({tech:'sky130',track_num:7}));
   const cref={path:'/admin/custom',sha256:'1'.repeat(64)}, custom={...aa,generation:{config:gc,rules:aa.generation.rules,netlist:net},assets:{lefProfile:lf},charRuntime:{bridgeTemplate:bridge}};
   load.mockImplementation(async(ref:{path:string})=>ref.path===aRef.path?aa:ref.path===bRef.path?bb:custom);
   const cell={id:'custom',master:'custom_master',subckt:'custom',function:'INV',height:7,config:cref,charCategory:'combinational',controls:{arrangements:['fold'],accessCombinations:[[1,0]]}};
   const v2=await make('catalog-v2',JSON.stringify({schemaVersion:'acg.experimental-catalog.v2',scope:'research-diagnostic-only',entries:[{tracks:7,config:aRef},{tracks:9,config:bRef}],cells:[cell]}));
   expect((await loadAcgExperimentalCatalog(v2,'/podman')).cells?.get('custom')?.master).toBe('custom_master');
   for(const patch of [{id:'inverter'},{id:'nand2'},{id:'unsupported'},{id:'entry$'},{id:'x'.repeat(65)},{function:'FUNC$'},{function:'x'.repeat(65)},{master:'bad-name'},{subckt:'bad-name'}]){
    const invalid=await make('invalid-names',JSON.stringify({schemaVersion:'acg.experimental-catalog.v2',scope:'research-diagnostic-only',entries:[{tracks:7,config:aRef},{tracks:9,config:bRef}],cells:[{...cell,...patch}]}));
    await expect(loadAcgExperimentalCatalog(invalid,'/podman')).rejects.toThrow(/catalog entry/);
   }
   const bad=await make('catalog-bad',JSON.stringify({schemaVersion:'acg.experimental-catalog.v2',scope:'research-diagnostic-only',entries:[{tracks:7,config:aRef},{tracks:9,config:bRef}],cells:[{...cell,subckt:'wrong'}]}));
   await expect(loadAcgExperimentalCatalog(bad,'/podman')).rejects.toThrow(/sources or characterization/);
   const missing=await make('catalog-missing',JSON.stringify({schemaVersion:'acg.experimental-catalog.v2',scope:'research-diagnostic-only',entries:[{tracks:7,config:aRef},{tracks:9,config:bRef}],cells:[{...cell,charCategory:undefined}]}));
   await expect(loadAcgExperimentalCatalog(missing,'/podman')).rejects.toThrow(/catalog entry/);
   bb.generation.netlist.sha256='0'.repeat(64);await expect(loadAcgExperimentalCatalog(catalog,'/podman')).rejects.toThrow(/share frozen source/);
   bb.generation.netlist.sha256='f'.repeat(64);await writeFile(b.path,'tampered');await expect(loadAcgExperimentalCatalog(catalog,'/podman')).rejects.toThrow(/hash differs/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('loads a v3 catalog with 6 native-MR combinational, 5 retained 9T and 5 config-null retained-input entries',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-v3-'));
  try{
   const fixture=await v3Fixture(root),catalog=await loadAcgExperimentalCatalog(await fixture.writeCatalog(),'/podman');
   expect(catalog.cells?.size).toBe(16);
   expect(catalog.cells?.get('ibex_tiehi_9t')?.generationSource).toBe('retained-derivative');
   expect(catalog.cells?.get('ibex_tiehi_9t')?.retained?.config.schemaVersion).toBe('acg.retained-cell-config.v1');
   expect(catalog.cells?.get('ibex_latch_n_7t')?.sourceAbsenceReason).toMatch(/No retained 7-track/);
   expect(catalogCellGenerationSource(catalog,'cell_0')).toBe('native-mr');
   expect(catalogCellGenerationSource(catalog,'ibex_dff_reset_9t')).toBe('retained-input');
   const retained=catalogCellIdentity(catalog,'ibex_tiehi_9t',9,1,'fold',1,0);
   expect(retained.identity.retained).toBe(true);
   expect(retained.identity.nativeProfileSha256).toBe(fixture.retained.tiehi.ref.sha256);
   expect(retained.identity.imageDigest).toBe(fixture.retained.tiehi.ref.sha256);
   expect(Object.values(retained.identity.sourceHashes).every(value=>/^[a-f0-9]{64}$/.test(value))).toBe(true);
   expect(catalogCellIdentity(catalog,'cell_0',7,1,'fold',1,0).identity.nativeProfileSha256).toBe('2'.repeat(64));
   expect(()=>catalogCellIdentity(catalog,'ibex_latch_n_7t',7,1,'fold',1,0)).toThrow(/no bound configuration/);
   const provenance=JSON.parse((await readFile(fixture.retained.tiehi.files.provenance.path,'utf8')) as string);
   expect(provenance.schemaVersion).toBe('acg.retained-cell-provenance.v1');
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('rejects invalid retained and native-MR v3 bindings with closed failures',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-v3-bad-'));
  try{
   let index=0;
   const reject=async(mutate:(fixture:Awaited<ReturnType<typeof v3Fixture>>,cells:Record<string,unknown>[])=>Promise<void>,error:RegExp)=>{
    const dir=path.join(root,`bad-${index++}`);await mkdir(dir);
    const fixture=await v3Fixture(dir),cells=structuredClone(fixture.cells) as Record<string,unknown>[];
    await mutate(fixture,cells);
    const ref=await makeFile(dir,'catalog.json',JSON.stringify({schemaVersion:'acg.experimental-catalog.v3',scope:'research-diagnostic-only',entries:fixture.entries,cells}));
    await expect(loadAcgExperimentalCatalog(ref,'/podman')).rejects.toThrow(error);
   };
   const entry=(cells:Record<string,unknown>[],id:string)=>cells.find(cell=>cell.id===id)!;
   await reject(async(_f,cells)=>{entry(cells,'ibex_tiehi_9t').config=null;},/Invalid retained catalog entry/);
   await reject(async(_f,cells)=>{entry(cells,'ibex_tiehi_9t').function='TIELO';},/Unsupported cell catalog entry/);
   await reject(async(_f,cells)=>{entry(cells,'ibex_tiehi_9t').charCategory='sequential';},/Unsupported cell catalog entry/);
   await reject(async(fixture,cells)=>{entry(cells,'ibex_tiehi_9t').charSemantics={...tiehiSemantics,producer:fixture.otherProducer};entry(cells,'ibex_tiehi_9t').config=fixture.retained.tiehi.ref;},/not bound to its diagnostic configuration/);
   await reject(async(fixture,cells)=>{const dir=path.dirname((fixture.retained.tiehi.ref as Ref).path),provenance=await makeFile(dir,'bad-provenance-file.json',JSON.stringify({schemaVersion:'wrong'}));await rewriteRetained(entry(cells,'ibex_tiehi_9t'),fixture.retained.tiehi.ref,'bad-provenance.json',config=>{config.provenance=provenance;},dir);},/Invalid retained cell provenance/);
   await reject(async(fixture,cells)=>{const dir=path.dirname((fixture.retained.tiehi.ref as Ref).path),pex=await makeFile(dir,'lone-pex.sp','pex');await rewriteRetained(entry(cells,'ibex_tiehi_9t'),fixture.retained.tiehi.ref,'bad-extraction.json',config=>{config.cell={...(config.cell as Record<string,unknown>),pex,extractionEvidence:null};},dir);},/Retained extraction binding is incomplete/);
   await reject(async(fixture,cells)=>{const dir=path.dirname((fixture.retained.tiehi.ref as Ref).path),lef=await makeFile(dir,'bad-pins.json',JSON.stringify({pins:{HI:'INPUT',VDD:'POWER',VSS:'GROUND'},rowCount:1,schemaVersion:'acg.lef.diagnostic-profile.v1',scope:'provisional research SITE',siteHeightNm:2700,siteWidthNm:30,subckt:'tie_cell'}));await rewriteRetained(entry(cells,'ibex_tiehi_9t'),fixture.retained.tiehi.ref,'bad-pins-retained.json',config=>{config.lefProfile=lef;},dir);},/sources or characterization differ/);
   await reject(async(_f,cells)=>{delete entry(cells,'ibex_latch_n_7t').sourceAbsenceReason;},/Invalid retained catalog entry/);
   await reject(async(_f,cells)=>{entry(cells,'ibex_tiehi_9t').generationSource='bogus';},/Unsupported cell catalog entry/);
   await reject(async(fixture,cells)=>{const dir=path.dirname((fixture.retained.tiehi.ref as Ref).path);await rewriteRetained(entry(cells,'ibex_tiehi_9t'),fixture.retained.tiehi.ref,'bad-identity.json',config=>{config.cell={...(config.cell as Record<string,unknown>),master:'wrong_master'};},dir);},/Retained cell identity differs/);
   await reject(async(fixture,cells)=>{const dir=path.dirname((fixture.retained.tiehi.ref as Ref).path),netlist=await makeFile(dir,'bad-netlist.sp','.SUBCKT other VSS Q VDD\n.ENDS\n');await rewriteRetained(entry(cells,'ibex_tiehi_9t'),fixture.retained.tiehi.ref,'bad-netlist-retained.json',config=>{config.cell={...(config.cell as Record<string,unknown>),netlist};},dir);},/does not declare the catalog subckt/);
   await reject(async(fixture,cells)=>{const dir=path.dirname((fixture.retained.tiehi.ref as Ref).path);await rewriteRetained(entry(cells,'ibex_tiehi_9t'),fixture.retained.tiehi.ref,'bad-limits.json',config=>{config.limitations=[];},dir);},/Invalid retained cell limitations/);
   await reject(async(_f,cells)=>{entry(cells,'ibex_tiehi_9t').charSemantics={...tiehiSemantics,extra:1};},/Unsupported cell catalog entry/);
   await reject(async(fixture,cells)=>{const dir=path.dirname((fixture.retained.tiehi.ref as Ref).path),diagnostic=await makeFile(dir,'podman-config.json',JSON.stringify({schemaVersion:'acg.diagnostic-config.v1',status:'diagnostic-ineligible'}));entry(cells,'ibex_tiehi_9t').config=diagnostic;},/Invalid retained cell configuration/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('binds a validated source-derivative producer/request on retained-derivative entries and rejects inconsistent bindings',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-v3-derivative-'));
  try{
   const fixture=await v3Fixture(root);
   (fixture.cells.find(cell=>cell.id==='ibex_tiehi_9t') as Record<string,unknown>).derivative=fixture.derivative;
   const catalog=await loadAcgExperimentalCatalog(await fixture.writeCatalog(),'/podman');
   const binding=catalogCellDerivative(catalog,'ibex_tiehi_9t');
   expect(binding).not.toBeNull();
   expect(binding!.producer.path.endsWith('/scripts/acg_cellgen/source_derivative.py')).toBe(true);
   expect(binding!.producer.sha256).toBe(fixture.derivativeProducer.sha256);
   expect(binding!.request.sha256).toBe(fixture.derivative.request.sha256);
   expect(catalogCellDerivative(catalog,'cell_0')).toBeNull();
   expect(()=>catalogCellDerivative(catalog,'missing_cell')).toThrow(/Unknown catalog cell/);
   let index=0;
   const reject=async(mutate:(fixture:Awaited<ReturnType<typeof v3Fixture>>,cells:Record<string,unknown>[],dir:string)=>Promise<void>,error:RegExp)=>{
    const dir=path.join(root,`derivative-bad-${index++}`);await mkdir(dir);
    const directoryFixture=await v3Fixture(dir),cells=structuredClone(directoryFixture.cells) as Record<string,unknown>[];
    await mutate(directoryFixture,cells,dir);
    const ref=await makeFile(dir,'catalog.json',JSON.stringify({schemaVersion:'acg.experimental-catalog.v3',scope:'research-diagnostic-only',entries:directoryFixture.entries,cells}));
    await expect(loadAcgExperimentalCatalog(ref,'/podman')).rejects.toThrow(error);
   };
   const entry=(cells:Record<string,unknown>[],id:string)=>cells.find(cell=>cell.id===id)!;
   const withRequest=async(fixture:Awaited<ReturnType<typeof v3Fixture>>,cells:Record<string,unknown>[],dir:string,name:string,mutate:(payload:Record<string,unknown>)=>void)=>{
    const payload=structuredClone(fixture.derivativePayload) as unknown as Record<string,unknown>;mutate(payload);
    const request=await makeFile(dir,name,JSON.stringify(payload));
    entry(cells,'ibex_tiehi_9t').derivative={producer:fixture.derivativeProducer,request};
   };
   await reject(async(fixture,cells)=>{entry(cells,'ibex_tiehi_7t').derivative=fixture.derivative;},/requires a retained-derivative catalog entry with a bound configuration/);
   await reject(async(fixture,cells)=>{entry(cells,'ibex_tiehi_9t').generationSource='native-mr';entry(cells,'ibex_tiehi_9t').derivative=fixture.derivative;},/requires a retained-derivative catalog entry with a bound configuration/);
   await reject(async(fixture,cells)=>{entry(cells,'ibex_tiehi_9t').derivative={producer:await realScript('char_bridge.py'),request:fixture.derivative.request};},/not the installed producer/);
   await reject(async(fixture,cells)=>{entry(cells,'ibex_tiehi_9t').derivative={producer:fixture.derivativeProducer,request:{path:fixture.derivative.request.path,sha256:'0'.repeat(64)}};},/hash differs/);
   await reject(async(fixture,cells,dir)=>{await withRequest(fixture,cells,dir,'netlist-mismatch.json',payload=>{(payload.cells as Array<Record<string,unknown>>)[0]!.netlist=fixture.retained.tiehi.files.gds;});},/does not match the retained cell netlist/);
   await reject(async(fixture,cells,dir)=>{await withRequest(fixture,cells,dir,'missing-mode.json',payload=>{delete payload.mode;});},/Invalid source derivative request/);
   await reject(async(fixture,cells,dir)=>{await withRequest(fixture,cells,dir,'wrong-mode.json',payload=>{payload.mode='direct';});},/Invalid source derivative request/);
   await reject(async(fixture,cells,dir)=>{await withRequest(fixture,cells,dir,'wrong-frame.json',payload=>{(payload.frame as Record<string,unknown>).siteHeightNm=2100;});},/Invalid source derivative frame/);
   await reject(async(fixture,cells,dir)=>{await withRequest(fixture,cells,dir,'wrong-bridge-layer.json',payload=>{payload.bridgeLayer=[68,21];});},/Invalid source derivative bridge layer/);
   await reject(async(fixture,cells,dir)=>{await withRequest(fixture,cells,dir,'one-cell.json',payload=>{payload.cells=[(payload.cells as unknown[])[0]];});},/Invalid source derivative cells/);
   await reject(async(fixture,cells,dir)=>{await withRequest(fixture,cells,dir,'duplicate-output.json',payload=>{(payload.cells as Array<Record<string,unknown>>)[1]!.output='HI';});},/Invalid source derivative output coverage/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('binds a native-derivative diagnostic configuration and rejects inconsistent derivative blocks',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'acg-v3-native-derivative-'));
  try{
   const repoProducer=await realScript('source_derivative.py');
   const derivativeFixture=async(dir:string)=>{
    const files:Record<string,Ref>={};
    for(const relativePath of ['parent/candidate.gds','parent/source.sp','parent/candidate.lef','layer-map.json','lef_writer.py','netlists/tiehi.sp','netlists/tielo.sp'])
     files[relativePath]=await makeFile(dir,relativePath.replace(/\//g,'-'),`bound:${relativePath}`);
    const container=(relativePath:string)=>({path:`/work/input/${relativePath}`,sha256:files[relativePath]!.sha256});
    const payload={schemaVersion:'acg.source-derivative.v1',mode:'parent-gate-bridge',
     parent:{gds:container('parent/candidate.gds'),source:container('parent/source.sp'),lef:container('parent/candidate.lef')},
     layerMapSource:container('layer-map.json'),lefWriter:container('lef_writer.py'),
     frame:{dbuUm:0.00025,nominalSizeNm:[9390,2700],siteWidthNm:30,siteHeightNm:2700,rowCount:1},bridgeLayer:[68,20],
     derivedLayerMap:{name:'sky130_research_v5',schemaVersion:'acg.lef.layer-map.v3',scope:'provisional research SITE'},
     cells:[{name:'m_tiehi_native',output:'HI',function:'1',gateSupply:'VSS',bridgeBoxNm:[0,0,9390,2700],netlist:container('netlists/tiehi.sp')},{name:'m_tielo_native',output:'LO',function:'0',gateSupply:'VDD',bridgeBoxNm:[0,0,9390,2700],netlist:container('netlists/tielo.sp')}]};
    const request=await makeFile(dir,'native-derivative-request.json',JSON.stringify(payload));
    return {producer:repoProducer,request,files,payload};
   };
   const nativeConfig=async(dir:string,derivative:unknown)=>{
    const generation=await makeFile(dir,'native-generation.json',JSON.stringify({tech:'sky130',track_num:9}));
    const netlist=await makeFile(dir,'native-cell.sp','.SUBCKT tie_cell_native VSS HI VDD\n.ENDS\n');
    const lef=await makeFile(dir,'native-lef.json',JSON.stringify({pins:{HI:'OUTPUT',VDD:'POWER',VSS:'GROUND'},rowCount:1,schemaVersion:'acg.lef.diagnostic-profile.v1',scope:'provisional research SITE; no abutment',siteHeightNm:2700,siteWidthNm:30,subckt:'tie_cell_native'}));
    const bridge=await makeFile(dir,'native-bridge.json',JSON.stringify({scanLibcharConfig:{cells:[{inputs:[],output:'HI',power:'VDD',ground:'VSS',function:'1',truthTable:{'':1}}]}}));
    const tool=(name:string)=>({path:`/admin/${name}`,sha256:'1'.repeat(64)});
    return {configSha256:'f'.repeat(64),imageId:'c'.repeat(64),imageDigest:'d'.repeat(64),nativeProfile:{path:'/admin/np',sha256:'2'.repeat(64)},pdkInventory:{path:'/admin/pdk',sha256:'3'.repeat(64)},generation:{config:generation,rules:{path:'/admin/rules',sha256:'e'.repeat(64)},netlist},assets:{lefProfile:lef,pvDriver:tool('pvd'),pvTopCheck:tool('pvt'),pvFeolDeck:tool('pvf'),lefWriter:tool('lw'),lefLayerMap:tool('llm'),modelInventory:tool('mi'),modelVariant:tool('mv')},charRuntime:{bridgeTemplate:bridge},...(derivative!==undefined?{derivative}:{})};
   };
   const nativeCell=(configPath:string,generationSource='native-derivative')=>({charCategory:'static-tie',charSemantics:tiehiSemantics,config:{path:configPath,sha256:'4'.repeat(64)},controls,function:'TIEHI',generationSource,height:9,id:'ibex_tiehi_native_9t',master:'m_tiehi_native',subckt:'tie_cell_native'});
   const fixture=await v3Fixture(root),bound=await derivativeFixture(root);
   const derivativeBlock=(value:Record<string,unknown>|undefined)=>value?{producer:value['producer'],request:value['request'],files:value['files']}:undefined;
   fixture.configFiles.set('/admin/native-tie',await nativeConfig(root,derivativeBlock(bound as unknown as Record<string,unknown>)));
   fixture.cells.push(nativeCell('/admin/native-tie'));
   const catalog=await loadAcgExperimentalCatalog(await fixture.writeCatalog(),'/podman');
   const parsedBinding=catalogCellDerivativeBinding(catalog,'ibex_tiehi_native_9t');
   expect(parsedBinding).not.toBeNull();
   expect(parsedBinding!.binding.producer.sha256).toBe(repoProducer.sha256);
   expect(parsedBinding!.binding.request.sha256).toBe(bound.request.sha256);
   expect(parsedBinding!.parsed.cells.map(cell=>cell.name)).toEqual(['m_tiehi_native','m_tielo_native']);
   expect(parsedBinding!.parsed.inputs).toHaveLength(7);
   const identity=catalogCellIdentity(catalog,'ibex_tiehi_native_9t',9,1,'fold',1,0).identity;
   expect(identity.sourceHashes).toMatchObject({derivativeProducer:repoProducer.sha256,derivativeRequest:bound.request.sha256,parentGds:bound.files['parent/candidate.gds']!.sha256,parentNetlist:bound.files['parent/source.sp']!.sha256,parentLef:bound.files['parent/candidate.lef']!.sha256,layerMapSource:bound.files['layer-map.json']!.sha256});
   expect(catalogCellDerivativeBinding(catalog,'cell_0')).toBeNull();
   expect(()=>catalogCellDerivativeBinding(catalog,'missing_cell')).toThrow(/Unknown catalog cell/);
   let index=0;
   const reject=async(mutate:(context:{dir:string;bound:Record<string,unknown>;generationSource?:string},cells:Record<string,unknown>[])=>Promise<void>,error:RegExp)=>{
    const dir=path.join(root,`native-derivative-bad-${index++}`);await mkdir(dir);
    const caseFixture=await v3Fixture(dir),caseBound=await derivativeFixture(dir),caseCells=structuredClone(caseFixture.cells) as Record<string,unknown>[];
    const context={dir,bound:caseBound as unknown as Record<string,unknown>,generationSource:undefined as string|undefined};
    await mutate(context,caseCells);
    const configPath=`/admin/native-tie-${index}`;
    caseFixture.configFiles.set(configPath,await nativeConfig(dir,derivativeBlock(context.bound)));
    caseCells.push(nativeCell(configPath,context.generationSource??'native-derivative'));
    const ref=await makeFile(dir,'catalog.json',JSON.stringify({schemaVersion:'acg.experimental-catalog.v3',scope:'research-diagnostic-only',entries:caseFixture.entries,cells:caseCells}));
    await expect(loadAcgExperimentalCatalog(ref,'/podman')).rejects.toThrow(error);
   };
   await reject(async(context)=>{context.bound=undefined as never;},/Native derivative catalog entry requires a bound derivative configuration/);
   await reject(async(context)=>{context.generationSource='native-mr';},/Native MR catalog entry must not bind a derivative configuration/);
   await reject(async(context)=>{delete ((context.bound as never)['files'] as Record<string,Ref>)['parent/candidate.gds'];},/not bound identically/);
   await reject(async(context)=>{const files=(context.bound as never)['files'] as Record<string,Ref>;files['parent/candidate.gds']={...(files['parent/candidate.gds'] as Ref),sha256:'0'.repeat(64)};},/not bound identically/);
   await reject(async(context)=>{const payload=structuredClone((context.bound as never)['payload']) as Record<string,unknown>;((payload.parent as Record<string,Record<string,unknown>>).gds as Record<string,unknown>).path='/tmp/evil.gds';context.bound={producer:(context.bound as never)['producer'],request:await makeFile(context.dir,'bad-container-request.json',JSON.stringify(payload)),files:(context.bound as never)['files']};},/Invalid derivative request reference: parent\.gds/);
   await reject(async(context)=>{const payload=structuredClone((context.bound as never)['payload']) as Record<string,unknown>;((payload.parent as Record<string,Record<string,unknown>>).gds as Record<string,unknown>).path='/work/input/../evil.gds';context.bound={producer:(context.bound as never)['producer'],request:await makeFile(context.dir,'unsafe-request.json',JSON.stringify(payload)),files:(context.bound as never)['files']};},/Unsafe derivative input path: parent\.gds/);
   await reject(async(context)=>{context.bound={producer:await realScript('char_bridge.py'),request:(context.bound as never)['request'],files:(context.bound as never)['files']};},/Derivative producer is not the installed producer/);
   await reject(async(context)=>{const files=(context.bound as never)['files'] as Record<string,Ref>;for(let extra=0;extra<11;extra++)files[`extra/file-${extra}.bin`]={path:`/extra/${extra}`,sha256:'a'.repeat(64)};},/Invalid derivative binding references/);
   await reject(async(context)=>{const payload=structuredClone((context.bound as never)['payload']) as Record<string,unknown>;((payload.parent as Record<string,Record<string,unknown>>).gds as Record<string,unknown>).path='/work/input/other/candidate.gds';const files=(context.bound as never)['files'] as Record<string,Ref>;files['other/candidate.gds']=files['parent/candidate.gds'] as Ref;context.bound={producer:(context.bound as never)['producer'],request:await makeFile(context.dir,'wrong-parent-request.json',JSON.stringify(payload)),files:(context.bound as never)['files']};},/lacks the retained parent GDS/);
  }finally{await rm(root,{recursive:true,force:true});}
 });

});
