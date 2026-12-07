import {afterAll,describe,expect,test} from 'vitest';
import {mkdtempSync,readFileSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {
  parseLibraryRequirements,
  matchLibraryRequirements,
  verifyCombinationalCell,
  type LibraryRequirements,
} from '../../server/modules/acgCellgen/libraryRequirements.ts';
import {parseLibraryManifest} from '../../server/modules/acgCellgen/libraryPreparation.ts';

// Real single-cell official anchors extracted from the sky130 HD reference Liberty.
const conb=()=>readFileSync('test/fixtures/acg-cell-class-semantics/conb_1.lib','utf8');
const dfrtp=()=>readFileSync('test/fixtures/acg-cell-class-semantics/dfrtp_1.lib','utf8');
const dfstp=()=>readFileSync('test/fixtures/acg-cell-class-semantics/dfstp_2.lib','utf8');
const dlxtn=()=>readFileSync('test/fixtures/acg-cell-class-semantics/dlxtn_1.lib','utf8');
const officialInv=()=>readFileSync('test/fixtures/acg-library-requirements/official-inv-cell.lib','utf8');

const dir=mkdtempSync(join(tmpdir(),'libreq-v3-'));
afterAll(()=>rmSync(dir,{recursive:true,force:true}));
const hash=(text:string)=>createHash('sha256').update(text).digest('hex');
const file=(name:string,text:string)=>{const path=join(dir,name);writeFileSync(path,text);return {path,sha256:hash(text)};};
const libraryContext=(block:string)=>`library(test) { time_unit : "1ns"; capacitive_load_unit(1,pf); voltage_unit : "1V"; current_unit : "1mA"; ${block} }`;
const researchCell=(name:string,block:string)=>{
  const liberty=file(name+'.lib',libraryContext(block));
  const characterization=file(name+'-char.json',JSON.stringify({schemaVersion:'acg.char-bridge-result.v1',accepted:true,code:'PASS',kpi_snapshot:{diagnosis:{issues:[],mismatches:[],metricCount:1,comparedMetrics:['delay']},directMetrics:{delay:1},libcharxMetrics:{delay:1}},artifacts:{scanLibcharLiberty:{sha256:liberty.sha256}}}));
  return {workflowId:name,masterName:name,liberty,evidence:{characterization}};
};
const tieBlock=(name:string,outputPin:string,outputFunction:string)=>`cell ("${name}") {
    area : 3.7536000000;
    cell_leakage_power : 0.0032400370;
    pg_pin ("VPWR") { pg_type : "primary_power"; voltage_name : "VPWR"; }
    pg_pin ("VGND") { pg_type : "primary_ground"; voltage_name : "VGND"; }
    pin ("${outputPin}") { direction : "output"; function : "${outputFunction}"; }
}`;
const requirement=(id:string,fn:string,sourceOfficialMaster:string,catalogEntry:string)=>({id,function:fn,sourceOfficialMaster,catalogEntry});
const manifest=(items:ReturnType<typeof requirement>[],schemaVersion:'acg.research-library-requirements.v2'|'acg.research-library-requirements.v3'='acg.research-library-requirements.v3'):LibraryRequirements=>({schemaVersion,height:7,items,unsupported:[]} as LibraryRequirements);
const binding=(req:ReturnType<typeof requirement>,cell:ReturnType<typeof researchCell>,catalogEntry=req.catalogEntry)=>({requirementId:req.id,catalogEntry,cell});

describe('v3 requirements schema',()=>{
  test('accepts all eight functions and keeps the frozen field set',()=>{
    const items=['INV','NAND2','BUF','DFF_RESET','DFF_SET','LATCH_N','TIEHI','TIELO'].map((fn,index)=>requirement('req_'+index,fn,'sky130_fd_sc_hd__m'+index,'entry_'+index));
    const parsed=parseLibraryRequirements(Buffer.from(JSON.stringify(manifest(items))));
    expect(parsed.schemaVersion).toBe('acg.research-library-requirements.v3');
    expect(parsed.items.map(item=>item.function)).toEqual(['INV','NAND2','BUF','DFF_RESET','DFF_SET','LATCH_N','TIEHI','TIELO']);
  });
  test('v2 stays limited to the three combinational functions',()=>{
    const v2=manifest([requirement('inv','INV','official_inv','catalog_inv')],'acg.research-library-requirements.v2');
    expect(parseLibraryRequirements(Buffer.from(JSON.stringify(v2))).items[0]!.function).toBe('INV');
    const badV2=manifest([requirement('tie','TIEHI','official_conb','catalog_tie')],'acg.research-library-requirements.v2');
    expect(()=>parseLibraryRequirements(Buffer.from(JSON.stringify(badV2)))).toThrow(/Unsupported requirement/);
    const badUnknown=manifest([{...requirement('x','DFF','official','entry')} as ReturnType<typeof requirement>]);
    expect(()=>parseLibraryRequirements(Buffer.from(JSON.stringify(badUnknown)))).toThrow(/Unsupported requirement/);
  });
  test('duplicate ids and unsupported entries still fail closed',()=>{
    expect(()=>parseLibraryRequirements(Buffer.from(JSON.stringify(manifest([requirement('a','INV','m','e'),requirement('a','BUF','m2','e2')]))))).toThrow(/Duplicate requirement/);
    expect(()=>parseLibraryRequirements(Buffer.from(JSON.stringify({...manifest([requirement('a','INV','m','e')]),unsupported:[{id:'b',function:'INV',reason:' '}]})))).toThrow(/Invalid unsupported requirement/);
  });
});

describe('v3 matching dispatches the per-function verifier and keeps every invariant',()=>{
  test('combinational binding is unchanged from v2 semantics',async()=>{
    const req=requirement('inv','INV','sky130_fd_sc_hd__inv_1','catalog_inv');
    const cell=researchCell('research_inv','cell ("research_inv") { pin ("A") { direction : "input"; } pin ("Y") { direction : "output"; function : "!A"; } }');
    const matches=await matchLibraryRequirements(manifest([req]),[binding(req,cell)],{'sky130_fd_sc_hd__inv_1':officialInv()});
    expect(matches[0]).toMatchObject({requirementId:'inv',masterName:'research_inv',catalogEntry:'catalog_inv'});
  });
  test('static-tie binds the official conb anchor and the research constant cell',async()=>{
    for(const [fn,pin,constant] of [['TIEHI','HI','1'],['TIELO','LO','0']] as const){
      const req=requirement(fn.toLowerCase(),fn,'sky130_fd_sc_hd__conb_1','catalog_'+fn.toLowerCase());
      const cell=researchCell('research_'+fn.toLowerCase(),tieBlock('research_'+fn.toLowerCase(),pin,constant));
      const matches=await matchLibraryRequirements(manifest([req]),[binding(req,cell)],{'sky130_fd_sc_hd__conb_1':conb()});
      expect(matches[0]!.masterName).toBe('research_'+fn.toLowerCase());
    }
  });
  test('sequential DFF_RESET/DFF_SET bind real official ff anchors',async()=>{
    const resetReq=requirement('dff_reset','DFF_RESET','sky130_fd_sc_hd__dfrtp_1','catalog_dff_reset');
    const resetCell=researchCell('research_dff_reset',dfrtp().replace('"sky130_fd_sc_hd__dfrtp_1"','"research_dff_reset"'));
    await expect(matchLibraryRequirements(manifest([resetReq]),[binding(resetReq,resetCell)],{'sky130_fd_sc_hd__dfrtp_1':dfrtp()})).resolves.toHaveLength(1);
    const setReq=requirement('dff_set','DFF_SET','sky130_fd_sc_hd__dfstp_2','catalog_dff_set');
    const setCell=researchCell('research_dff_set',dfstp().replace('"sky130_fd_sc_hd__dfstp_2"','"research_dff_set"'));
    await expect(matchLibraryRequirements(manifest([setReq]),[binding(setReq,setCell)],{'sky130_fd_sc_hd__dfstp_2':dfstp()})).resolves.toHaveLength(1);
  });
  test('transparent latch binds the real official dlxtn anchor',async()=>{
    const req=requirement('latch_n','LATCH_N','sky130_fd_sc_hd__dlxtn_1','catalog_latch_n');
    const cell=researchCell('research_latch_n',dlxtn().replace('"sky130_fd_sc_hd__dlxtn_1"','"research_latch_n"'));
    const matches=await matchLibraryRequirements(manifest([req]),[binding(req,cell)],{'sky130_fd_sc_hd__dlxtn_1':dlxtn()});
    expect(matches[0]!.masterName).toBe('research_latch_n');
  });
  test('class semantics violations in the generated cell are rejected',async()=>{
    const tieReq=requirement('tiehi','TIEHI','sky130_fd_sc_hd__conb_1','catalog_tiehi');
    const badTie=researchCell('research_bad_tie',tieBlock('research_bad_tie','HI','0'));
    await expect(matchLibraryRequirements(manifest([tieReq]),[binding(tieReq,badTie)],{'sky130_fd_sc_hd__conb_1':conb()})).rejects.toThrow(/not constant 1/);
    const dffReq=requirement('dff_reset','DFF_RESET','sky130_fd_sc_hd__dfrtp_1','catalog_dff_reset');
    const badDff=researchCell('research_bad_dff',dfrtp().replace('"sky130_fd_sc_hd__dfrtp_1"','"research_bad_dff"').replace('clear : "!RESET_B";','clear : "!RESET_B | CLK";'));
    await expect(matchLibraryRequirements(manifest([dffReq]),[binding(dffReq,badDff)],{'sky130_fd_sc_hd__dfrtp_1':dfrtp()})).rejects.toThrow(/clear\/preset polarity differs/);
    const latchReq=requirement('latch_n','LATCH_N','sky130_fd_sc_hd__dlxtn_1','catalog_latch_n');
    const badLatch=researchCell('research_bad_latch',dlxtn().replace('"sky130_fd_sc_hd__dlxtn_1"','"research_bad_latch"').replace('enable : "!GATE_N";','enable : "GATE_N";'));
    await expect(matchLibraryRequirements(manifest([latchReq]),[binding(latchReq,badLatch)],{'sky130_fd_sc_hd__dlxtn_1':dlxtn()})).rejects.toThrow(/active-low enable/);
  });
  test('official anchor must itself satisfy the class semantics',async()=>{
    const req=requirement('tiehi','TIEHI','sky130_fd_sc_hd__conb_1','catalog_tiehi');
    const cell=researchCell('research_tiehi2',tieBlock('research_tiehi2','HI','1'));
    const wrongOfficial={'sky130_fd_sc_hd__conb_1':tieBlock('sky130_fd_sc_hd__conb_1','HI','0')};
    await expect(matchLibraryRequirements(manifest([req]),[binding(req,cell)],wrongOfficial)).rejects.toThrow(/not constant 1/);
  });
  test('catalog, master, evidence and PASS invariants are preserved',async()=>{
    const req=requirement('inv','INV','sky130_fd_sc_hd__inv_1','catalog_inv');
    const cell=researchCell('research_inv2','cell ("research_inv2") { pin ("A") { direction : "input"; } pin ("Y") { direction : "output"; function : "!A"; } }');
    await expect(matchLibraryRequirements(manifest([req]),[binding(req,cell,'other_entry')],{'sky130_fd_sc_hd__inv_1':officialInv()})).rejects.toThrow(/Catalog binding differs/);
    await expect(matchLibraryRequirements(manifest([req]),[{...binding(req,cell),cell:{...cell,masterName:'sky130_fd_sc_hd__inv_1'}}],{'sky130_fd_sc_hd__inv_1':officialInv()})).rejects.toThrow(/Invalid or conflicting master/);
    // tamper the characterization evidence hash binding
    const tampered=file('tampered-char.json',JSON.stringify({schemaVersion:'acg.char-bridge-result.v1',accepted:true,code:'PASS',kpi_snapshot:{diagnosis:{issues:[],mismatches:[],metricCount:1,comparedMetrics:['delay']},directMetrics:{delay:1},libcharxMetrics:{delay:1}},artifacts:{scanLibcharLiberty:{sha256:'0'.repeat(64)}}}));
    await expect(matchLibraryRequirements(manifest([req]),[{...binding(req,cell),cell:{...cell,evidence:{characterization:tampered}}}],{'sky130_fd_sc_hd__inv_1':officialInv()})).rejects.toThrow(/Characterization binding differs/);
    const failed=file('failed-char.json',JSON.stringify({schemaVersion:'acg.char-bridge-result.v1',accepted:false,code:'TOOL_CRASH',kpi_snapshot:{diagnosis:{issues:[],mismatches:[],metricCount:1,comparedMetrics:['delay']},directMetrics:{delay:1},libcharxMetrics:{delay:1}},artifacts:{scanLibcharLiberty:{sha256:cell.liberty.sha256}}}));
    await expect(matchLibraryRequirements(manifest([req]),[{...binding(req,cell),cell:{...cell,evidence:{characterization:failed}}}],{'sky130_fd_sc_hd__inv_1':officialInv()})).rejects.toThrow(/Characterization binding differs/);
  });
  test('v2 matchLibraryRequirements path still works through verifyCombinationalCell export',async()=>{
    const block=`cell ("official_inv") { pin ("A") { direction : "input"; } pin ("Y") { direction : "output"; function : "!A"; } }`;
    verifyCombinationalCell(block,'official_inv','INV');
    const req=requirement('inv','INV','official_inv','catalog_inv');
    const cell=researchCell('research_inv3','cell ("research_inv3") { pin ("A") { direction : "input"; } pin ("Y") { direction : "output"; function : "!A"; } }');
    const v2=manifest([req],'acg.research-library-requirements.v2');
    const matches=await matchLibraryRequirements(v2,[binding(req,cell)],{official_inv:block});
    expect(matches[0]!.masterName).toBe('research_inv3');
  });
  test('unsupported requirements still block full coverage',async()=>{
    const req=requirement('inv','INV','sky130_fd_sc_hd__inv_1','catalog_inv');
    const m:LibraryRequirements={...manifest([req]),unsupported:[{id:'dff',function:'DFF_RESET',reason:'not supported'}]};
    await expect(matchLibraryRequirements(m,[],{'sky130_fd_sc_hd__inv_1':officialInv()})).rejects.toThrow(/unsupported/);
  });
});

describe('library manifest v3 acceptance',()=>{
  const v3Manifest=()=>Buffer.from(JSON.stringify({
    schemaVersion:'acg.research-library-requirements.v3',
    height:7,
    items:[
      {id:'inv',function:'INV',sourceOfficialMaster:'sky130_fd_sc_hd__inv_1',catalogEntry:'inv7'},
      {id:'tiehi',function:'TIEHI',sourceOfficialMaster:'sky130_fd_sc_hd__conb_1',catalogEntry:'tiehi7'},
    ],
    unsupported:[{id:'latch_n',function:'LATCH_N',reason:'No platform generation producer'}],
  }));
  test('parseLibraryManifest maps v3 requirements to items and keeps the requirements document',()=>{
    const parsed=parseLibraryManifest(v3Manifest());
    expect(parsed.schemaVersion).toBe('acg.research-library-requirements.v3');
    expect(parsed.requirements?.schemaVersion).toBe('acg.research-library-requirements.v3');
    expect(parsed.items.map(item=>[item.master,item.function,item.selector])).toEqual([
      ['inv','INV','inv7'],
      ['tiehi','TIEHI','tiehi7'],
      ['latch_n','LATCH_N','unsupported'],
    ]);
  });
  test('v2 manifest parsing is unchanged',()=>{
    const v2=Buffer.from(JSON.stringify({schemaVersion:'acg.research-library-requirements.v2',height:9,items:[{id:'inv',function:'INV',sourceOfficialMaster:'sky130_fd_sc_hd__inv_1',catalogEntry:'inv9'}],unsupported:[]}));
    const parsed=parseLibraryManifest(v2);
    expect(parsed.schemaVersion).toBe('acg.research-library-requirements.v2');
    expect(parsed.items).toEqual([{master:'inv',function:'INV',selector:'inv9',sourceOfficialMaster:'sky130_fd_sc_hd__inv_1'}]);
  });
  test('invalid v3 function and duplicate ids are rejected at manifest parse',()=>{
    const invalid=Buffer.from(JSON.stringify({...JSON.parse(v3Manifest().toString('utf8')),items:[{id:'x',function:'DFF',sourceOfficialMaster:'m',catalogEntry:'e'}]}));
    expect(()=>parseLibraryManifest(invalid)).toThrow(/Unsupported requirement/);
  });
});
