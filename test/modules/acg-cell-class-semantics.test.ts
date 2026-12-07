import {describe,expect,test} from 'vitest';
import {readFileSync} from 'node:fs';
import {
  RESEARCH_FUNCTIONS,
  researchCellClass,
  verifyResearchCell,
  type ResearchFunction,
  type ResearchCellClass,
} from '../../server/modules/acgCellgen/cellClassSemantics.ts';

// Single-cell Liberty blocks extracted verbatim from the real official sky130 HD
// reference library (orfs_sky130_fd_sc_hd__tt_025C_1v80.lib). Never embed whole-library fixtures.
const fixture=(name:string)=>readFileSync(`test/fixtures/acg-cell-class-semantics/${name}`,'utf8');

const conb=()=>fixture('conb_1.lib');
const dfrtp=()=>fixture('dfrtp_1.lib');
const dfstp=()=>fixture('dfstp_2.lib');
const dlxtn=()=>fixture('dlxtn_1.lib');

const tieBlock=(name:string,outputPin:string,outputFunction:string,extra='')=>`cell ("${name}") {
    area : 3.7536000000;
    cell_leakage_power : 0.0032400370;
    pg_pin ("VPWR") {
        pg_type : "primary_power";
        voltage_name : "VPWR";
    }
    pg_pin ("VGND") {
        pg_type : "primary_ground";
        voltage_name : "VGND";
    }
    pin ("${outputPin}") {
        direction : "output";
        function : "${outputFunction}";
    }
    ${extra}
}`;

describe('research function classification',()=>{
  test('RESEARCH_FUNCTIONS exposes the eight required functions in frozen order',()=>{
    expect([...RESEARCH_FUNCTIONS]).toEqual(['INV','NAND2','BUF','DFF_RESET','DFF_SET','LATCH_N','TIEHI','TIELO']);
    expect(Object.isFrozen(RESEARCH_FUNCTIONS)).toBe(true);
  });
  test('researchCellClass maps every function to its class',()=>{
    const expected:Record<ResearchFunction,ResearchCellClass>={INV:'combinational',NAND2:'combinational',BUF:'combinational',TIEHI:'static-tie',TIELO:'static-tie',DFF_RESET:'sequential',DFF_SET:'sequential',LATCH_N:'transparent-latch'};
    for(const fn of RESEARCH_FUNCTIONS)expect(researchCellClass(fn)).toBe(expected[fn]);
    expect(()=>researchCellClass('DFF' as ResearchFunction)).toThrow(/Unsupported research function/);
  });
});

describe('combinational semantics (INV/NAND2/BUF)',()=>{
  const officialInv=()=>readFileSync('test/fixtures/acg-library-requirements/official-inv-cell.lib','utf8');
  test('real official inv_1 anchor verifies as INV with real pin inventory',()=>{
    const cell=verifyResearchCell(officialInv(),'sky130_fd_sc_hd__inv_1','INV');
    expect(cell.kind).toBe('combinational');
    expect(cell.constantLogic).toBeNull();
    expect(cell.pins).toMatchObject({inputs:['A'],outputs:['Y'],clocks:[],data:[],enable:[],asyncControl:null});
    expect(cell.details.function).toBe('(!A)');
  });
  test('wrong truth table or wrong cell identity is rejected',()=>{
    expect(()=>verifyResearchCell(officialInv(),'sky130_fd_sc_hd__inv_1','BUF')).toThrow(/Liberty function differs/);
    expect(()=>verifyResearchCell(officialInv(),'sky130_fd_sc_hd__inv_2','INV')).toThrow(/Cell identity differs/);
  });
  test('extra input, tristate output and sequential groups are rejected',()=>{
    const block=`cell ("r") { pin ("A") { direction : "input"; } pin ("Y") { direction : "output"; function : "!A"; } }`;
    expect(()=>verifyResearchCell(block.replace('pin ("A") { direction : "input"; }','pin ("A") { direction : "input"; } pin ("B") { direction : "input"; }'),'r','INV')).toThrow(/Unexpected function pins/);
    expect(()=>verifyResearchCell(block.replace('function : "!A";','function : "!A"; three_state : "A";'),'r','INV')).toThrow(/Tristate unsupported/);
    expect(()=>verifyResearchCell(block.replace('} }','} statetable ("A") { } }'),'r','INV')).toThrow(/Unsupported special\/sequential cell/);
    expect(()=>verifyResearchCell(block.replace('} }','} ff ("IQ","IQ_N") { clocked_on : "A"; next_state : "A"; } }'),'r','INV')).toThrow(/Unsupported special\/sequential cell/);
    expect(()=>verifyResearchCell(`cell ("r") { pin ("A") { direction : "input"; } pin ("A") { direction : "input"; } pin ("Y") { direction : "output"; function : "!A"; } }`,'r','INV')).toThrow(/Invalid pin inventory/);
  });
});

describe('static-tie semantics (official conb_1 anchor + research ties)',()=>{
  test('official conb_1 anchor accepts TIEHI and TIELO with sibling constant outputs',()=>{
    const hi=verifyResearchCell(conb(),'sky130_fd_sc_hd__conb_1','TIEHI',{allowSiblingConstantOutputs:true});
    expect(hi.kind).toBe('static-tie');
    expect(hi.constantLogic).toBe(1);
    expect(hi.pins).toMatchObject({inputs:[],outputs:['HI','LO'],clocks:[],data:[],enable:[],asyncControl:null});
    expect(hi.details).toMatchObject({outputPin:'HI',constant:'1',powerPin:'VPWR',groundPin:'VGND'});
    const lo=verifyResearchCell(conb(),'sky130_fd_sc_hd__conb_1','TIELO',{allowSiblingConstantOutputs:true});
    expect(lo.constantLogic).toBe(0);
    expect(lo.details.outputPin).toBe('LO');
  });
  test('research tie requires exactly one output pin and the exact constant',()=>{
    expect(verifyResearchCell(tieBlock('research_tiehi','HI','1'),'research_tiehi','TIEHI')).toMatchObject({kind:'static-tie',constantLogic:1,pins:{inputs:[],outputs:['HI']}});
    expect(verifyResearchCell(tieBlock('research_tielo','LO','0'),'research_tielo','TIELO')).toMatchObject({constantLogic:0,pins:{outputs:['LO']}});
    expect(verifyResearchCell(tieBlock('research_tiehi_neg','HI','!0'),'research_tiehi_neg','TIEHI').constantLogic).toBe(1);
    expect(verifyResearchCell(tieBlock('research_tiehi_paren','HI','(1)'),'research_tiehi_paren','TIEHI').constantLogic).toBe(1);
  });
  test('wrong constant, extra output, input pin, timing arc and state groups fail closed',()=>{
    expect(()=>verifyResearchCell(tieBlock('t','HI','0'),'t','TIEHI')).toThrow(/Static tie function is not constant 1/);
    expect(()=>verifyResearchCell(tieBlock('t','HI','A'),'t','TIEHI')).toThrow(/Static tie function is not constant/);
    expect(()=>verifyResearchCell(tieBlock('t','HI','1','pin ("HI2") { direction : "output"; function : "1"; }'),'t','TIEHI')).toThrow(/exactly one constant output/);
    expect(()=>verifyResearchCell(tieBlock('t','HI','1','pin ("A") { direction : "input"; }'),'t','TIEHI')).toThrow(/must not have input pins/);
    expect(()=>verifyResearchCell(tieBlock('t','HI','1','timing () { related_pin : "HI"; }'),'t','TIEHI')).toThrow(/must not contain timing/);
    expect(()=>verifyResearchCell(tieBlock('t','HI','1','ff ("IQ","IQ_N") { clocked_on : "CLK"; next_state : "D"; }'),'t','TIEHI')).toThrow(/must not contain ff/);
    expect(()=>verifyResearchCell(tieBlock('t','HI','1','latch ("IQ","IQ_N") { data_in : "D"; enable : "!G"; }'),'t','TIEHI')).toThrow(/must not contain latch/);
  });
  test('official sibling output must itself be a valid constant and the expected constant must be unique',()=>{
    // LO changed to the same constant as HI -> ambiguous expected output
    expect(()=>verifyResearchCell(conb().replace('function : "0";','function : "1";'),'sky130_fd_sc_hd__conb_1','TIEHI',{allowSiblingConstantOutputs:true})).toThrow(/Static tie function is not constant 1/);
    // sibling output references a nonexistent signal -> not a constant
    expect(()=>verifyResearchCell(conb().replace('function : "0";','function : "A";'),'sky130_fd_sc_hd__conb_1','TIEHI',{allowSiblingConstantOutputs:true})).toThrow(/Static tie function is not constant/);
    expect(()=>verifyResearchCell(conb(),'sky130_fd_sc_hd__conb_1','TIEHI')).toThrow(/exactly one constant output/);
  });
});

describe('sequential semantics (DFF_RESET/DFF_SET official anchors)',()=>{
  test('official dfrtp_1 anchor verifies as DFF_RESET with active-low reset',()=>{
    const cell=verifyResearchCell(dfrtp(),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET');
    expect(cell.kind).toBe('sequential');
    expect(cell.constantLogic).toBeNull();
    expect(cell.pins).toMatchObject({clocks:['CLK'],data:['D'],enable:[]});
    expect(cell.pins.asyncControl).toEqual({pin:'RESET_B',kind:'reset',activeLevel:'low'});
    expect(cell.pins.outputs).toEqual(['Q']);
    expect(cell.details).toMatchObject({state:'IQ',clockedOn:'CLK',nextState:'D',clear:'!RESET_B',activeLevel:'low',outputPin:'Q'});
  });
  test('official dfstp_2 anchor verifies as DFF_SET with active-low preset',()=>{
    const cell=verifyResearchCell(dfstp(),'sky130_fd_sc_hd__dfstp_2','DFF_SET');
    expect(cell.pins.asyncControl).toEqual({pin:'SET_B',kind:'set',activeLevel:'low'});
    expect(cell.details.preset).toBe('!SET_B');
    expect(()=>verifyResearchCell(dfstp(),'sky130_fd_sc_hd__dfstp_2','DFF_RESET')).toThrow(/DFF_RESET requires clear/);
    expect(()=>verifyResearchCell(dfrtp(),'sky130_fd_sc_hd__dfrtp_1','DFF_SET')).toThrow(/DFF_SET requires preset/);
  });
  test('missing/ambiguous async polarity, missing groups and mixed state groups fail closed',()=>{
    expect(()=>verifyResearchCell(dfrtp().replace(/\s*clear : "!RESET_B";/,''),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/DFF_RESET requires clear/);
    expect(()=>verifyResearchCell(dfrtp().replace('clear : "!RESET_B";','clear : "!RESET_B | CLK";'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/clear\/preset polarity differs/);
    expect(verifyResearchCell(dfrtp().replace('clear : "!RESET_B";','clear : "RESET_B";'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET').pins.asyncControl?.activeLevel).toBe('high');
    expect(()=>verifyResearchCell(dfrtp().replace('ff ("IQ","IQ_N") {','latch ("IQ","IQ_N") { data_in : "D"; enable : "!GATE_N"; } ff ("IQ","IQ_N") {'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/must not contain latch/);
    expect(()=>verifyResearchCell(dfrtp().replace(/(\n    \}\s*)$/,'\n        statetable ("CLK", "IQ") { table : "x"; }\n    }\n'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/statetable/);
    expect(()=>verifyResearchCell(dfrtp().replace(/(\n    \}\s*)$/,'\n        latch ("IQ2","IQ_N2") { data_in : "D"; enable : "!GATE_N"; }\n    }\n'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/must not contain latch/);
  });
  test('clock/data/output declaration errors are rejected',()=>{
    expect(()=>verifyResearchCell(dfrtp().replace('clocked_on : "CLK";','clocked_on : "CLK & D";'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/clocked_on/);
    expect(()=>verifyResearchCell(dfrtp().replace('clocked_on : "CLK";','clocked_on : "CLKX";'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/clock pin differs/);
    expect(()=>verifyResearchCell(dfrtp().replace('next_state : "D";','next_state : "D & CLK";'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/data pin differs/);
    expect(()=>verifyResearchCell(dfrtp().replace('function : "IQ";','function : "D";'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/does not reference FF state/);
    expect(()=>verifyResearchCell(dfrtp().replace('pin ("Q") {\n            direction : "output";','pin ("Q") {\n            direction : "output";\n            three_state : "CLK";'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/Tristate unsupported/);
    expect(()=>verifyResearchCell(dfrtp().replace(/(\n    \}\s*)$/,'\n        pin ("Q2") { direction : "output"; function : "IQ_N"; }\n    }\n'),'sky130_fd_sc_hd__dfrtp_1','DFF_RESET')).toThrow(/exactly one output pin/);
  });
});

describe('transparent-latch semantics (official dlxtn_1 anchor)',()=>{
  test('official dlxtn_1 anchor verifies as LATCH_N with active-low enable',()=>{
    const cell=verifyResearchCell(dlxtn(),'sky130_fd_sc_hd__dlxtn_1','LATCH_N');
    expect(cell.kind).toBe('transparent-latch');
    expect(cell.pins).toMatchObject({clocks:[],data:['D'],enable:['GATE_N'],asyncControl:null});
    expect(cell.pins.outputs).toEqual(['Q']);
    expect(cell.details).toMatchObject({state:'IQ',dataIn:'D',enable:'!GATE_N',enablePolarity:'low',outputPin:'Q'});
  });
  test('active-high enable, non-literal enable, ff group and bad pins fail closed',()=>{
    expect(()=>verifyResearchCell(dlxtn().replace('enable : "!GATE_N";','enable : "GATE_N";'),'sky130_fd_sc_hd__dlxtn_1','LATCH_N')).toThrow(/active-low enable/);
    expect(()=>verifyResearchCell(dlxtn().replace('enable : "!GATE_N";','enable : "!GATE_N & D";'),'sky130_fd_sc_hd__dlxtn_1','LATCH_N')).toThrow(/enable polarity differs/);
    expect(()=>verifyResearchCell(dlxtn().replace('latch ("IQ","IQ_N") {','ff ("IQ2","IQ_N2") { clocked_on : "CLK"; next_state : "D"; } latch ("IQ","IQ_N") {'),'sky130_fd_sc_hd__dlxtn_1','LATCH_N')).toThrow(/must not contain ff/);
    expect(()=>verifyResearchCell(dlxtn().replace('data_in : "D";','data_in : "D & GATE_N";'),'sky130_fd_sc_hd__dlxtn_1','LATCH_N')).toThrow(/data pin differs/);
    expect(()=>verifyResearchCell(dlxtn().replace('function : "IQ";','function : "D";'),'sky130_fd_sc_hd__dlxtn_1','LATCH_N')).toThrow(/does not reference latch state/);
  });
});

describe('parser robustness and fail-closed declarations',()=>{
  test('quoted names, comments and multi-arg state groups are parsed',()=>{
    const withComments='/* header */\n// line comment\n'+dfstp();
    expect(verifyResearchCell(withComments,'sky130_fd_sc_hd__dfstp_2','DFF_SET').pins.asyncControl?.kind).toBe('set');
    expect(dfstp()).toContain('ff ("IQ","IQ_N")');
    expect(conb()).toContain('cell ("sky130_fd_sc_hd__conb_1")');
  });
  test('unknown top-level groups are rejected',()=>{
    expect(()=>verifyResearchCell(tieBlock('t','HI','1','mystery () { x : "1"; }'),'t','TIEHI')).toThrow(/Unsupported Liberty group: mystery/);
  });
  test('empty or non-cell input is rejected',()=>{
    expect(()=>verifyResearchCell('','m','INV')).toThrow(/Empty Liberty block/);
    expect(()=>verifyResearchCell('pin ("A") { direction : "input"; }','m','INV')).toThrow(/Invalid cell/);
  });
  test('missing output function is rejected for every class',()=>{
    expect(()=>verifyResearchCell(`cell ("c") { pin ("A") { direction : "input"; } pin ("Y") { direction : "output"; } }`,'c','INV')).toThrow(/Missing or ambiguous function/);
    expect(()=>verifyResearchCell(tieBlock('t','HI','1').replace(/\s*function : "1";/,''),'t','TIEHI')).toThrow(/Missing or ambiguous function/);
  });
});
