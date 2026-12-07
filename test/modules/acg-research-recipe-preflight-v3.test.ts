import {describe,it,expect,afterEach} from 'vitest';
import {mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {researchLibraryPreflight} from '../../server/modules/acgCellgen/researchLibraryPreflight.ts';
import type {AcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
const dirs:string[]=[];
afterEach(()=>{for(const dir of dirs.splice(0))rmSync(dir,{recursive:true,force:true});});
const hash=(value:string)=>createHash('sha256').update(value).digest('hex');
const ref={path:'/fixed/private',sha256:'a'.repeat(64)};
const controls={arrangement:'fold',count:1,phase:0} as const;
const profile7={path:'/admin/profile7',sha256:'7'.repeat(64)},profile9={path:'/admin/profile9',sha256:'9'.repeat(64)};
function catalogConfig(profile:{path:string;sha256:string}){
 return {imageDigest:'b'.repeat(64),nativeProfile:profile,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(key=>[key,ref]))};
}
function combCell(id:string,height:7|9,fn:string,master:string,profile:{path:string;sha256:string}){return {id,master,subckt:`sub_${id}`,function:fn,height,ref,config:catalogConfig(profile),charCategory:'combinational' as const};}
const tiehiSem={outputPin:'HI',powerPin:'VDD',groundPin:'VSS',constant:1 as const},tieloSem={outputPin:'LO',powerPin:'VDD',groundPin:'VSS',constant:0 as const};
const dffSem={clockPin:'CLK',dataPin:'D',outputPin:'Q',powerPin:'VDD',groundPin:'VSS',asyncControl:{pin:'RESET_B',kind:'reset' as const,activeLevel:'low' as const}};
const dffSetSem={...dffSem,asyncControl:{pin:'SET_B',kind:'set' as const,activeLevel:'low' as const}},latchSem={dataPin:'D',enablePin:'GATE_N',outputPin:'Q',powerPin:'VDD',groundPin:'VSS',enablePolarity:'low' as const};
const producer={path:'/repo/scripts/acg_cellgen/static_char.py',sha256:'6'.repeat(64)};
function catalogFixture():AcgExperimentalCatalog{
 const cells=new Map<string,unknown>();
 for(const [height,profile] of [[7,profile7],[9,profile9]] as const){
  cells.set(`ibex_inv_${height}t`,combCell(`ibex_inv_${height}t`,height,'INV',`master_inv_${height}`,profile));
  cells.set(`ibex_nand2_${height}t`,combCell(`ibex_nand2_${height}t`,height,'NAND2',`master_nand2_${height}`,profile));
  cells.set(`ibex_buf_${height}t`,combCell(`ibex_buf_${height}t`,height,'BUF',`master_buf_${height}`,profile));
 }
 const retained=(id:string,fn:string,category:'static-tie'|'sequential'|'transparent-latch',semantics:unknown,generationSource:string)=>({id,master:`master_${id}`,subckt:`sub_${id}`,function:fn,height:9,ref:{path:`/retained/${id}`,sha256:'5'.repeat(64)},charCategory:category,charSemantics:semantics,generationSource,retained:{ref:{path:`/retained/${id}/config.json`,sha256:'5'.repeat(64)},sourceHashes:{},provenancePath:`/retained/${id}/provenance.json`}});
 cells.set('ibex_tiehi_9t',retained('ibex_tiehi_9t','TIEHI','static-tie',{...tiehiSem,producer},'retained-derivative'));
 cells.set('ibex_tielo_9t',retained('ibex_tielo_9t','TIELO','static-tie',{...tieloSem,producer},'retained-input'));
 cells.set('ibex_dff_reset_9t',retained('ibex_dff_reset_9t','DFF_RESET','sequential',dffSem,'retained-input'));
 cells.set('ibex_dff_set_9t',retained('ibex_dff_set_9t','DFF_SET','sequential',dffSetSem,'retained-input'));
 cells.set('ibex_latch_n_9t',retained('ibex_latch_n_9t','LATCH_N','transparent-latch',latchSem,'retained-input'));
 const derivativeBinding={binding:{producer:{path:'/repo/scripts/acg_cellgen/source_derivative.py',sha256:'a'.repeat(64)},request:{path:'/req/derivative.json',sha256:'b'.repeat(64)},files:{'parent/candidate.gds':{path:'/gds',sha256:'c'.repeat(64)}}},parsed:{requestSha256:'b'.repeat(64),requestedMaster:'master_tiehi_native_9t',cells:[{name:'master_tiehi_native_9t',output:'HI',function:'1',gateSupply:'VSS',netlist:{path:'/n',sha256:'d'.repeat(64)},bridgeBoxNm:[0,0,1,1]},{name:'master_tielo_native_9t',output:'LO',function:'0',gateSupply:'VDD',netlist:{path:'/n2',sha256:'e'.repeat(64)},bridgeBoxNm:[0,0,1,1]}],parent:{gds:{path:'/gds',sha256:'c'.repeat(64)},source:{path:'/src',sha256:'f'.repeat(64)},lef:{path:'/lef',sha256:'1'.repeat(64)}},layerMapSource:{path:'/lm',sha256:'2'.repeat(64)},lefWriter:{path:'/lw',sha256:'3'.repeat(64)},inputs:[]}};
 cells.set('ibex_tiehi_native_9t',{id:'ibex_tiehi_native_9t',master:'master_tiehi_native_9t',subckt:'sub_tiehi_native_9t',function:'TIEHI',height:9,ref,config:catalogConfig(profile9),charCategory:'static-tie',charSemantics:{...tiehiSem,producer},generationSource:'native-derivative',derivativeBinding});
 for(const [id,fn,category,semantics] of [['tiehi','TIEHI','static-tie',tiehiSem],['tielo','TIELO','static-tie',tieloSem],['dff_reset','DFF_RESET','sequential',dffSem],['dff_set','DFF_SET','sequential',dffSetSem],['latch_n','LATCH_N','transparent-latch',latchSem]] as const)
  cells.set(`ibex_${id}_7t`,{id:`ibex_${id}_7t`,master:`master_${id}_7t`,subckt:`sub_${id}_7t`,function:fn,height:7,ref,charCategory:category,charSemantics:semantics,generationSource:'retained-input',sourceAbsenceReason:`No retained 7-track ${id} source exists.`});
 return {catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:catalogConfig(profile7)}],[9,{ref,config:catalogConfig(profile9)}]]),cells:cells as never};
}
const requirement=(id:string,fn:string,entry:string)=>({id,function:fn,sourceOfficialMaster:`official_${fn.toLowerCase()}`,catalogEntry:entry});
function requirementItems(height:7|9){
 const suffix=`${height}t`;
 const items=[requirement(`inv_${suffix}`,'INV',`ibex_inv_${suffix}`),requirement(`nand2_${suffix}`,'NAND2',`ibex_nand2_${suffix}`),requirement(`buf_${suffix}`,'BUF',`ibex_buf_${suffix}`),
  requirement(`tiehi_${suffix}`,'TIEHI',`ibex_tiehi_${suffix}`),requirement(`tielo_${suffix}`,'TIELO',`ibex_tielo_${suffix}`),
  requirement(`dff_reset_${suffix}`,'DFF_RESET',`ibex_dff_reset_${suffix}`),requirement(`dff_set_${suffix}`,'DFF_SET',`ibex_dff_set_${suffix}`),requirement(`latch_n_${suffix}`,'LATCH_N',`ibex_latch_n_${suffix}`)];
 if(height===9)items.push(requirement('tiehi_native_9t','TIEHI','ibex_tiehi_native_9t'));
 return items;
}
function fixture(manifest7:unknown,manifest9:unknown,nativeProfiles:Record<string,{path:string;sha256:string}>={[profile7.sha256]:profile7,[profile9.sha256]:profile9}){
 const dir=mkdtempSync(join(tmpdir(),'recipe-preflight-v3-'));dirs.push(dir);
 const write=(value:unknown)=>{const data=JSON.stringify(value),file=join(dir,`m-${hash(data).slice(0,12)}.json`);writeFileSync(file,data);return {path:file,sha256:hash(data)};};
 const m7=write(manifest7),m9=write(manifest9),coords=['h7-v095','h7-v105','h9-v095','h9-v105'] as const;
 const group={id:'r',label:'r',points:Object.fromEntries(coords.map((coordinate,index)=>[coordinate,{manifest:index<2?m7:m9,settings:{nativeProfiles,qualification:ref}}]))} as never;
 return {group,catalog:catalogFixture(),dir};
}
const v3Manifest=(height:7|9,overrides:Record<string,unknown>={})=>({schemaVersion:'acg.research-library-requirements.v3',height,items:requirementItems(height).map(item=>({...item,...overrides})),unsupported:[]});
describe('recipe dispatch preflight retention dispatch (v3)',()=>{
 it('emits generation-source-missing for retained entries, both codes for unproduced classes and sourceAbsenceReason for config-null inputs',async()=>{
  const {group,catalog}=fixture(v3Manifest(7),v3Manifest(9));
  const result=await researchLibraryPreflight(group,catalog,controls);
  expect(result.ready).toBe(false);
  const h7=result.issues.filter(issue=>issue.coordinate==='h7-v095'),h9=result.issues.filter(issue=>issue.coordinate==='h9-v095');
  expect(h7.filter(issue=>issue.code==='generation-source-missing')).toHaveLength(5);
  expect(h7.filter(issue=>issue.code==='producer-not-integrated')).toHaveLength(5);
  expect(h7.filter(issue=>issue.code==='generation-source-missing').every(issue=>issue.message.includes('No retained 7-track'))).toBe(true);
  expect(h9).toHaveLength(8);
  expect(h9.filter(issue=>issue.code==='generation-source-missing')).toHaveLength(5);
  expect(h9.filter(issue=>issue.code==='producer-not-integrated').map(issue=>issue.master).sort()).toEqual(['dff_reset_9t','dff_set_9t','latch_n_9t']);
  expect(h9.filter(issue=>issue.code==='generation-source-missing').every(issue=>issue.message.includes('/retained/'))).toBe(true);
  expect(h9.some(issue=>issue.code==='native-profile-missing')).toBe(false);
  expect(result.issues.filter(issue=>issue.master.startsWith('inv_')||issue.master.startsWith('nand2_')||issue.master.startsWith('buf_'))).toHaveLength(0);
 });
 it('reports semantics-mismatch for a v3 function/entry disagreement and still keeps other retained codes',async()=>{
  const manifest7=v3Manifest(7),manifest9=v3Manifest(9);
  for(const manifest of [manifest7,manifest9]){const tie=manifest.items.find(item=>item.id.startsWith('tiehi_'));if(tie)tie.function='INV';}
  const {group,catalog}=fixture(manifest7,manifest9);
  const result=await researchLibraryPreflight(group,catalog,controls);
  const tie=result.issues.filter(issue=>issue.master.startsWith('tiehi_'));
  const tie7=result.issues.filter(issue=>issue.coordinate==='h7-v095'&&issue.master.startsWith('tiehi_')),tie9=result.issues.filter(issue=>issue.coordinate==='h9-v095'&&issue.master.startsWith('tiehi_'));
  expect(tie7.map(issue=>issue.code)).toEqual(['generation-source-missing','producer-not-integrated','semantics-mismatch']);
  expect(tie9.map(issue=>issue.code)).toEqual(['generation-source-missing','semantics-mismatch']);
  expect(tie).toHaveLength(10);
  expect(result.issues.filter(issue=>issue.master.startsWith('inv_')||issue.master.startsWith('nand2_')||issue.master.startsWith('buf_'))).toHaveLength(0);
 });
 it('keeps the exact legacy v1 catalog selector behavior and v2 requirements behavior',async()=>{
  const legacyDir=mkdtempSync(join(tmpdir(),'recipe-preflight-legacy-'));dirs.push(legacyDir);
  const writeManifest=(value:unknown)=>{const data=JSON.stringify(value),file=join(legacyDir,`m-${hash(data).slice(0,12)}.json`);writeFileSync(file,data);return {path:file,sha256:hash(data)};};
  const legacyCatalog=(selector:string,master:string)=>catalogFixture();
  const manifest=(height:7|9,items:unknown[])=>({schemaVersion:'acg.research-library-manifest.v1',height,items});
  const m7=writeManifest(manifest(7,[{selector:'ibex_inv_7t',master:'master_inv_7',function:'INV'}])),m9=writeManifest(manifest(9,[{selector:'unsupported',master:'missing',function:'DFF'}]));
  const coords=['h7-v095','h7-v105','h9-v095','h9-v105'] as const;
  const group={id:'v2',label:'v2',points:Object.fromEntries(coords.map((coordinate,index)=>[coordinate,{manifest:index<2?m7:m9,settings:{nativeProfiles:{[profile7.sha256]:profile7,[profile9.sha256]:profile9},qualification:ref}}]))} as never;
  const result=await researchLibraryPreflight(group,legacyCatalog('ibex_inv_7t','legacy_inv'),controls);
  expect(result.issues.map(issue=>issue.code)).toEqual(['unsupported','unsupported']);
  expect(result.issues.every(issue=>issue.master==='missing')).toBe(true);
  expect(JSON.stringify(result)).not.toContain('/');
  const v2Requirements=(height:7|9)=>({schemaVersion:'acg.research-library-requirements.v2',height,items:height===7?[requirement('inv_7t','INV','ibex_inv_7t')]:[requirement('inv_9t','INV','ibex_inv_9t')],unsupported:height===7?[]:[{id:'dff_reset_9t',function:'DFF_RESET',reason:'no producer'}]});
  const r7=writeManifest(v2Requirements(7)),r9=writeManifest(v2Requirements(9));
  const group2={id:'v2r',label:'v2r',points:Object.fromEntries(coords.map((coordinate,index)=>[coordinate,{manifest:index<2?r7:r9,settings:{nativeProfiles:{[profile7.sha256]:profile7,[profile9.sha256]:profile9},qualification:ref}}]))} as never;
  const v2Result=await researchLibraryPreflight(group2,legacyCatalog('ibex_inv_7t','legacy_inv'),controls);
  expect(v2Result.issues.map(issue=>issue.code)).toEqual(['unsupported','unsupported']);
 });
 it('dispatches native-derivative catalog entries through the native profile path and keeps retained codes unchanged',async()=>{
  const {group,catalog}=fixture(v3Manifest(7),v3Manifest(9));
  const result=await researchLibraryPreflight(group,catalog,controls);
  expect(result.issues.filter(issue=>issue.master==='tiehi_native_9t')).toEqual([]);
  const h9=result.issues.filter(issue=>issue.coordinate==='h9-v095');
  expect(h9.filter(issue=>issue.code==='generation-source-missing')).toHaveLength(5);
  expect(h9.filter(issue=>issue.code==='producer-not-integrated').map(issue=>issue.master).sort()).toEqual(['dff_reset_9t','dff_set_9t','latch_n_9t']);
  const h7=result.issues.filter(issue=>issue.coordinate==='h7-v095');
  expect(h7.filter(issue=>issue.code==='generation-source-missing')).toHaveLength(5);
  expect(h7.filter(issue=>issue.code==='producer-not-integrated')).toHaveLength(5);
  const points=group.points as unknown as Record<string,{settings:{nativeProfiles:Record<string,{path:string;sha256:string}>}}>;
  delete points['h9-v095'].settings.nativeProfiles[profile9.sha256];
  const unbound=await researchLibraryPreflight(group,catalog,controls);
  expect(unbound.issues.find(issue=>issue.coordinate==='h9-v095'&&issue.master==='tiehi_native_9t')).toMatchObject({code:'native-profile-missing'});
  expect(unbound.issues.filter(issue=>issue.coordinate==='h7-v095').map(issue=>issue.code).sort()).toEqual([...new Array(5).fill('generation-source-missing'),...new Array(5).fill('producer-not-integrated')].sort());
 });

});
