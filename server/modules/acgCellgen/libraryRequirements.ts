import {candidateLibertyProjection} from './candidateAssembly.ts';
import {validateBridge} from './contracts.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import * as staticAdmission from './candidateWorkflowInputs.ts';
import type {CandidateWorkflowCellInput} from './candidateWorkflowInputs.ts';
import {RESEARCH_FUNCTIONS, researchCellClass, verifyResearchCell, type ResearchFunction} from './cellClassSemantics.ts';

type V2Function='INV'|'NAND2'|'BUF';
const V2_FUNCTIONS:readonly V2Function[]=['INV','NAND2','BUF'];
export type LibraryRequirement={id:string;function:ResearchFunction;sourceOfficialMaster:string;catalogEntry:string};
export type UnsupportedRequirement={id:string;function:string;reason:string};
export type LibraryRequirements={schemaVersion:'acg.research-library-requirements.v2'|'acg.research-library-requirements.v3';height:7|9;items:LibraryRequirement[];unsupported:UnsupportedRequirement[]};
const ident=(s:unknown):s is string=>typeof s==='string' && /^[A-Za-z_][A-Za-z0-9_$]*$/.test(s);
export function parseLibraryRequirements(bytes:Buffer):LibraryRequirements {
 const x=JSON.parse(bytes.toString('utf8')) as LibraryRequirements;
 const version=x?.schemaVersion;
 if(!x || Object.keys(x).sort().join(',')!=='height,items,schemaVersion,unsupported' || (version!=='acg.research-library-requirements.v2' && version!=='acg.research-library-requirements.v3') || ![7,9].includes(x.height) || !Array.isArray(x.items) || !x.items.length || x.items.length>64 || !Array.isArray(x.unsupported) || x.unsupported.length>64)throw Error('Invalid requirements');
 const v3=version==='acg.research-library-requirements.v3';
 for(const r of x.items)if(!r || Object.keys(r).sort().join(',')!=='catalogEntry,function,id,sourceOfficialMaster' || !ident(r.id) || !ident(r.sourceOfficialMaster) || !(typeof r.catalogEntry==='string' && /^[A-Za-z_][A-Za-z0-9_-]{0,63}$/.test(r.catalogEntry)) || !(v3?RESEARCH_FUNCTIONS.includes(r.function):V2_FUNCTIONS.includes(r.function as V2Function)))throw Error('Unsupported requirement');
 for(const r of x.unsupported)if(!r || Object.keys(r).sort().join(',')!=='function,id,reason' || !ident(r.id) || !ident(r.function) || typeof r.reason!=='string' || !r.reason.trim())throw Error('Invalid unsupported requirement');
 const ids=[...x.items,...x.unsupported].map(r=>r.id);if(new Set(ids).size!==ids.length)throw Error('Duplicate requirement');
 return x;
}
// Tokenize comments and strings before parsing; declarations are traversed structurally.
type Node={key:string;arg?:string;value?:string;children?:Node[]};
function parseCell(s:string):Node {
 const t:string[]=[];const re=/\s+|\/\*[\s\S]*?\*\/|\/\/[^\n]*|"(?:\\.|[^"\\])*"|[{}():;,]|[^\s{}():;,"/]+/gy;let pos=0;
 while(pos<s.length){re.lastIndex=pos;const m=re.exec(s);if(!m)throw Error('Unsupported Liberty syntax');pos=re.lastIndex;if(!/^\s|^\/\//.test(m[0]) && !m[0].startsWith('/*'))t.push(m[0]);}
 let i=0;const take=(v:string)=>{if(t[i++]!==v)throw Error('Invalid Liberty declaration');};
 const decoded=(v:string|undefined)=>{if(!v)throw Error('Missing Liberty token');if(v.startsWith('"')){try{return JSON.parse(v) as string;}catch{throw Error('Invalid Liberty string');}}return v;};
 function decl():Node {const key=t[i++];if(!key || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(key))throw Error('Invalid Liberty key');
  if(t[i]===':'){i++;const vals:string[]=[];while(i<t.length && t[i]!==';'){if(['{','}',':'].includes(t[i]!))throw Error('Invalid attribute');vals.push(t[i++]!);}take(';');if(vals.length!==1)throw Error('Unsupported attribute');return {key,value:decoded(vals[0])};}
  take('(');const args:string[]=[];while(i<t.length && t[i]!==')'){if(['{','}','(', ';'].includes(t[i]!))throw Error('Invalid group');args.push(t[i++]!);}take(')');if(t[i]===';'){i++;return {key};}take('{');const children:Node[]=[];while(t[i]!=='}'){if(i>=t.length)throw Error('Unterminated group');children.push(decl());}take('}');return {key,arg:args.length===1?decoded(args[0]):undefined,children}; }
  const n=decl();if(i!==t.length || n.key!=='cell'||!n.arg||!n.children)throw Error('Invalid cell');return n;
}
function uniqueValue(nodes:Node[],key:string):string {const x=nodes.filter(n=>n.key===key);if(x.length!==1 || x[0]!.value===undefined)throw Error('Missing or ambiguous '+key);return x[0]!.value!;}
function expression(expr:string,inputs:string[],bits:boolean[]):boolean {
 const t=expr.match(/[A-Za-z_][A-Za-z0-9_$]*|[!~&*|+^()']/g)??[];if(t.join('')!==expr.replace(/\s/g,''))throw Error('Unsupported Boolean syntax');let i=0;
 function unary():boolean {if(t[i]==='!'||t[i]==='~'){i++;return !unary();}let x:boolean;if(t[i]==='('){i++;x=or();if(t[i++]!==')')throw Error('Unbalanced expression');}else{const n=inputs.indexOf(t[i++]??'');if(n<0)throw Error('Unknown Boolean pin');x=bits[n]!;}while(t[i]==="'"){i++;x=!x;}return x;}
 function and():boolean {let x=unary();while(t[i]==='&'||t[i]==='*'){i++;const y=unary();x=x&&y;}return x;}
 function xor():boolean {let x=and();while(t[i]==='^'){i++;const y=and();x=x!==y;}return x;}
 function or():boolean {let x=xor();while(t[i]==='|'||t[i]==='+'){i++;const y=xor();x=x||y;}return x;}
 const out=or();if(i!==t.length)throw Error('Trailing expression');return out;
}
/** Legacy v2 combinational verifier kept byte-compatible for the existing v2 callers and tests. */
export function verifyCombinationalCell(block:string,master:string,kind:V2Function):void {
 const cell=parseCell(block);if(cell.arg!==master)throw Error('Cell identity differs');const c=cell.children!;
 if(c.some(n=>['ff','latch','statetable','is_isolation_cell','is_level_shifter','is_clock_gating_cell','is_retention_cell'].includes(n.key)))throw Error('Unsupported special/sequential cell');
 const pins=c.filter(n=>n.key==='pin');if(pins.some(p=>!p.arg||!p.children)||new Set(pins.map(p=>p.arg)).size!==pins.length)throw Error('Invalid pin inventory');
 const inputs:string[]=[],outputs:Node[]=[];for(const p of pins){const direction=uniqueValue(p.children!,'direction');if(direction==='input')inputs.push(p.arg!);else if(direction==='output')outputs.push(p);else throw Error('Unsupported pin direction');}
 if(outputs.length!==1 || inputs.length!==(kind==='NAND2'?2:1))throw Error('Unexpected function pins');const out=outputs[0]!;if(out.children!.some(n=>n.key==='three_state'))throw Error('Tristate unsupported');const f=uniqueValue(out.children!,'function');
 for(let n=0;n<(1<<inputs.length);n++){const b=inputs.map((_,i)=>Boolean(n&(1<<i))),expected=kind==='INV'?!b[0]:kind==='BUF'?b[0]:!(b[0]&&b[1]);if(expression(f,inputs,b)!==expected)throw Error('Liberty function differs from requirement');}
}
export async function matchLibraryRequirements(manifest:LibraryRequirements,bindings:ReadonlyArray<{requirementId:string;catalogEntry:string;cell:CandidateWorkflowCellInput}>,officialCells:Readonly<Record<string,string>>) {
 parseLibraryRequirements(Buffer.from(JSON.stringify(manifest)));if(manifest.unsupported.length)throw Error('Full coverage contains unsupported requirements');if(bindings.length!==manifest.items.length || new Set(bindings.map(b=>b.requirementId)).size!==bindings.length)throw Error('Requirement bindings incomplete');
 const used=new Set<string>(),result=[];
 for(const req of manifest.items){const matches=bindings.filter(b=>b.requirementId===req.id);if(matches.length!==1)throw Error('Missing requirement binding');if(matches[0]!.catalogEntry!==req.catalogEntry)throw Error('Catalog binding differs');const cell=matches[0]!.cell;if(!ident(cell.masterName)||used.has(cell.masterName)||Object.hasOwn(officialCells,cell.masterName))throw Error('Invalid or conflicting master');used.add(cell.masterName);
  const [lib,char]=await Promise.all([candidateLibertyProjection(cell.liberty),verifiedFile(cell.evidence.characterization)]);const evidence=JSON.parse(char.toString('utf8'));if(Object.keys(lib.cells).length!==1 || !lib.cells[cell.masterName])throw Error('Liberty master differs');
  // Declared transparent-latch characterization: a research assembly of real prior measurements, not a LibCharX run.
  // It is admitted without an official-anchor 5% comparison but keeps its explicit declared/censored limitations.
  if(researchCellClass(req.function)==='transparent-latch' && evidence.schemaVersion==='acg.latch-char-result.v1'){
   checkDeclaredLatchCharacterization(evidence,cell.liberty.sha256);
   verifyResearchCell(lib.cells[cell.masterName]!,cell.masterName,req.function);
   result.push({requirementId:req.id,sourceOfficialMaster:req.sourceOfficialMaster,catalogEntry:req.catalogEntry,workflowId:cell.workflowId,masterName:cell.masterName,liberty:cell.liberty,declared:true});
   continue;
  }
  if(researchCellClass(req.function)==='sequential' && evidence.schemaVersion==='acg.dff-char-result.v1'){
   checkDeclaredSequentialCharacterization(evidence,cell.liberty.sha256,cell.masterName,req.function);
   verifyResearchCell(lib.cells[cell.masterName]!,cell.masterName,req.function);
   result.push({requirementId:req.id,sourceOfficialMaster:req.sourceOfficialMaster,catalogEntry:req.catalogEntry,workflowId:cell.workflowId,masterName:cell.masterName,liberty:cell.liberty,declared:true});
   continue;
  }
  if(researchCellClass(req.function)==='static-tie'){
   // Declared retained static-tie: no native-MR source exists. Admission rests on the declared retained-layout
   // generation evidence plus the real static characterization artifact (constant Liberty, leakage bridge, named
   // DRC/LVS ports) with its declared/qualification disclosures. No official-anchor comparison is required.
   const identity=cell.identity as unknown as {cellName?:string;sourceHashes?:Record<string,string>}|undefined;
   const retainedLayout=typeof identity?.sourceHashes?.retainedLayoutProducer==='string';
   if(evidence.schemaVersion==='acg.declared-static-char.v1'){
    staticAdmission.checkDeclaredStaticCharacterization(evidence,cell.liberty.sha256,cell.masterName,req.function,identity?.cellName);
    await staticAdmission.verifyDeclaredStaticCharacterizationEvidence(evidence,cell.liberty.sha256,cell.masterName,req.function);
    verifyResearchCell(lib.cells[cell.masterName]!,cell.masterName,req.function);
    result.push({requirementId:req.id,sourceOfficialMaster:req.sourceOfficialMaster,catalogEntry:req.catalogEntry,workflowId:cell.workflowId,masterName:cell.masterName,liberty:cell.liberty,declared:true});
    continue;
   }
   if(retainedLayout && evidence.schemaVersion==='acg.char-bridge-result.v1'){
    validateBridge(evidence);staticAdmission.checkStaticDeclaredBridge(evidence,cell.liberty.sha256,cell.masterName,req.function);
    verifyResearchCell(lib.cells[cell.masterName]!,cell.masterName,req.function);
    result.push({requirementId:req.id,sourceOfficialMaster:req.sourceOfficialMaster,catalogEntry:req.catalogEntry,workflowId:cell.workflowId,masterName:cell.masterName,liberty:cell.liberty,declared:true});
    continue;
   }
  }
  if(!Object.hasOwn(officialCells,req.sourceOfficialMaster))throw Error('Invalid or conflicting master');verifyResearchCell(officialCells[req.sourceOfficialMaster]!,req.sourceOfficialMaster,req.function,{allowSiblingConstantOutputs:researchCellClass(req.function)==='static-tie'});
  validateBridge(evidence);if(!evidence.accepted || evidence.code!=='PASS' ||(evidence.artifacts.scanLibcharLiberty as {sha256?:unknown}|undefined)?.sha256!==cell.liberty.sha256)throw Error('Characterization binding differs');verifyResearchCell(lib.cells[cell.masterName]!,cell.masterName,req.function);await verifiedFile(cell.evidence.characterization);
  result.push({requirementId:req.id,sourceOfficialMaster:req.sourceOfficialMaster,catalogEntry:req.catalogEntry,workflowId:cell.workflowId,masterName:cell.masterName,liberty:cell.liberty}); }
 return result;
}

/** Declared sequential characterization admission (validated again on the exact published artifact). */
export function checkDeclaredSequentialCharacterization(value:unknown,libertySha256:string,masterName:string,functionName:string):void{
 if(!value || typeof value!=='object' || Array.isArray(value))throw Error('Declared sequential characterization differs');
 const evidence=value as Record<string,unknown>;
 if(evidence.schemaVersion!=='acg.dff-char-result.v1' || evidence.declared!==true || evidence.accepted!==true || evidence.code!=='PASS' || evidence.kind!=='declared-sequential-characterization')throw Error('Declared sequential characterization differs');
 if(evidence.cellName!==masterName || evidence.master!==masterName || evidence.function!==functionName || evidence.charCategory!=='sequential')throw Error('Declared sequential characterization identity differs');
 const liberty=evidence.liberty as {sha256?:unknown}|undefined;
 if(!liberty || liberty.sha256!==libertySha256)throw Error('Declared sequential characterization Liberty differs');
 if(typeof evidence.records!=='number' || !Number.isSafeInteger(evidence.records) || evidence.records<=0)throw Error('Declared sequential characterization records differ');
 const measurement=evidence.measurement as Record<string,unknown>|undefined;
 if(!measurement || measurement.schemaVersion!=='acg.dff-measurement-records.v1')throw Error('Declared sequential characterization measurement differs');
 const timing=measurement.timing as Record<string,unknown>|undefined,setupHold=timing?.setupHold as Record<string,unknown>|undefined;
 if(!timing || !setupHold || Object.keys(setupHold).sort().join(',')!=='hold_fall,hold_rise,setup_fall,setup_rise')throw Error('Declared sequential characterization setup/hold records differ');
 const leakage=measurement.leakage as Record<string,unknown>|undefined;
 if(!leakage || !Array.isArray(leakage.states) || leakage.states.length<4)throw Error('Declared sequential characterization leakage records differ');
 if(!Array.isArray(evidence.limitations) || !evidence.limitations.some((item)=>typeof item==='string' && /declared/i.test(item)) || !evidence.limitations.some((item)=>typeof item==='string' && /qualification/i.test(item)))throw Error('Declared sequential characterization limitations differ');
}

/** Declared latch characterization admission (validated again on the exact published artifact). */
export function checkDeclaredLatchCharacterization(value:unknown,libertySha256:string):void{
 if(!value || typeof value!=='object' || Array.isArray(value))throw Error('Declared latch characterization differs');
 const evidence=value as Record<string,unknown>;
 if(evidence.schemaVersion!=='acg.latch-char-result.v1' || evidence.declared!==true || evidence.accepted!==true || evidence.code!=='PASS' || evidence.kind!=='declared-latch-characterization')throw Error('Declared latch characterization differs');
 const liberty=evidence.liberty as {sha256?:unknown}|undefined;
 if(!liberty || liberty.sha256!==libertySha256)throw Error('Declared latch characterization Liberty differs');
 if(typeof evidence.records!=='number' || !Number.isSafeInteger(evidence.records) || evidence.records<=0)throw Error('Declared latch characterization records differ');
 if(!Array.isArray(evidence.limitations) || !evidence.limitations.some((item)=>typeof item==='string' && /censored/i.test(item)))throw Error('Declared latch characterization limitations differ');
}