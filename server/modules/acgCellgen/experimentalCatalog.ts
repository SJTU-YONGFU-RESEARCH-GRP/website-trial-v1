import { isDeepStrictEqual } from 'node:util';
import { verifyDualRoutedAccess } from './dualRoutedAccess.ts';
import {validNfetVth0Scale} from './contracts.ts';
import type { AcgCellgenIdentity } from '../../../shared/contracts/acgCellgen.ts';
import { loadAcgRetainedLayoutConfig, type RetainedLayoutConfig } from './retainedLayoutConfig.ts';
import { loadAcgDiagnosticConfig, verifiedFile } from './diagnosticConfig.ts';
import { parseNativeAccessProfile } from './nativeAccess.ts';
import { deriveArrangementReplay } from './arrangementReplay.ts';
import { loadDerivativeBinding, type DerivativeBinding, type ParsedDerivativeRequest } from './sourceDerivativeGeneration.ts';

export type Reference = {path:string;sha256:string};
type DiagnosticConfig = Awaited<ReturnType<typeof loadAcgDiagnosticConfig>>;
export type CatalogCellClass = 'combinational'|'static-tie'|'sequential'|'transparent-latch';
export type RetainedCellClass = Exclude<CatalogCellClass,'combinational'>;
/** Optional hash-bound producer script recorded for non-combinational cells. */
export type CatalogCellSemantics = {producer?:Reference};
export type CatalogGenerationSource = 'native-mr'|'native-derivative'|'retained-derivative'|'retained-input'|'retained-layout';
/** Bound declared retained-layout generation producer plus its immutable request document. */
export type CatalogLayoutGeneration = {producer:Reference;request:Reference};
/** Retained (no container image / no MR generation) per-cell source configuration. */
export type RetainedCellConfig = {
  schemaVersion:'acg.retained-cell-config.v1';
  status:'diagnostic-ineligible';
  publicRuntimeEnabled:false;
  cell:{master:string;subckt:string;height:7|9;charCategory:RetainedCellClass;netlist:Reference;gds:Reference;lef:Reference;lefEvidence:Reference;pv:Reference;pex:Reference|null;extractionEvidence:Reference|null;liberty:Reference|null};
  lefProfile:Reference;
  provenance:Reference;
  parentGeneration:{config:Reference;rules:Reference;netlist:Reference}|null;
  charRuntime:{bridgeTemplate:Reference|null;staticChar:Reference|null;sequentialProducer:Reference|null;latchProducer:Reference|null}|null;
  /** Present only for cells generated from a declared retained layout (no native MR input). */
  layoutGeneration?:CatalogLayoutGeneration;
  limitations:string[];
};
export type RetainedCellSource = {ref:Reference;config:RetainedCellConfig;sourceHashes:Record<string,string>;provenancePath:string};
/** Bound source-derivative generation producer plus the exact immutable derivation request. */
export type CatalogSourceDerivative = {producer:Reference;request:Reference};
export type CatalogCell = {
  id:string;master:string;subckt:string;function:string;height:7|9;ref:Reference;
  config?:DiagnosticConfig;
  arrangement?:'fold'|'interdigit';
  accessCombinations?:[number,number][];
  measuredThresholds?:number[];
  charCategory?:CatalogCellClass;charSemantics?:CatalogCellSemantics;generationSource?:CatalogGenerationSource;
  /** Declared absence of any retained generation source (only for `config:null` retained-input entries). */
  sourceAbsenceReason?:string;
  /** Present only for retained (non native-MR) entries. */
  retained?:RetainedCellSource;
  /** Present only for retained-layout entries whose configuration is a diagnostic runtime binding. */
  retainedLayout?:RetainedLayoutConfig;
  /** Bound source-derivative generation producer (only for `native-derivative` entries). */
  derivativeBinding?:{binding:DerivativeBinding;parsed:ParsedDerivativeRequest};
  /** Bound source-derivative generation producer (only for `retained-derivative` entries). */
  derivative?:CatalogSourceDerivative;
};
export type AcgExperimentalCatalog = {
  catalogSha256:string;
  cells?: Map<string, CatalogCell>;
  entries: Map<7|9, {ref:Reference;config:DiagnosticConfig;accessCombinations?:[number,number][]}>;
  arrangementEntry?: {ref:Reference;config:DiagnosticConfig};
};

const SINGLE_HEIGHT_SCHEMA='acg.experimental-single-height.v1';
const CATALOG_SCHEMAS=[SINGLE_HEIGHT_SCHEMA,'acg.experimental-catalog.v1','acg.experimental-catalog.v2','acg.experimental-catalog.v3'];
const CATALOG_KEY_SETS=['entries,schemaVersion,scope','arrangement,entries,schemaVersion,scope','cells,entries,schemaVersion,scope','arrangement,cells,entries,schemaVersion,scope'];
const CELL_CLASS:Readonly<Record<string,CatalogCellClass>>={INV:'combinational',NAND2:'combinational',BUF:'combinational',TIEHI:'static-tie',TIELO:'static-tie',DFF_RESET:'sequential',DFF_SET:'sequential',LATCH_N:'transparent-latch'};
const GENERATION_SOURCES=['native-mr','native-derivative','retained-derivative','retained-input','retained-layout'] as const;
const PRODUCER_RUNTIME_KEY:Readonly<Record<CatalogCellClass,string|null>>={'static-tie':'staticChar',combinational:null,sequential:'sequentialProducer','transparent-latch':'latchProducer'};
const V3_CELL_KEYS:Readonly<Record<CatalogCellClass,readonly string[]>>={
  combinational:['charCategory','config','controls','function','height','id','master','subckt'],
  'static-tie':['charCategory','charSemantics','config','controls','function','generationSource','height','id','master','subckt','sourceAbsenceReason'],
  sequential:['charCategory','charSemantics','config','controls','function','generationSource','height','id','master','subckt','sourceAbsenceReason'],
  'transparent-latch':['charCategory','charSemantics','config','controls','function','generationSource','height','id','master','subckt','sourceAbsenceReason'],
};
const isObject=(v:unknown):v is Record<string,unknown>=>!!v && typeof v==='object' && !Array.isArray(v);
const isPin=(v:unknown):v is string=>typeof v==='string' && /^[A-Za-z_][A-Za-z0-9_$]*$/.test(v);
const hasKeys=(v:Record<string,unknown>,required:readonly string[],optional:readonly string[]=[]):boolean=>{
  const keys=Object.keys(v);
  return required.every(key=>Object.hasOwn(v,key)) && keys.every(key=>required.includes(key)||optional.includes(key)) && keys.length===required.length+keys.filter(key=>optional.includes(key)).length;
};
const isReference=(v:unknown):v is Reference=>isObject(v) && Object.keys(v).sort().join(',')==='path,sha256' && typeof v.path==='string' && typeof v.sha256==='string' && /^[a-f0-9]{64}$/.test(v.sha256);
const isGenerationSource=(v:unknown):v is CatalogGenerationSource=>typeof v==='string' && (GENERATION_SOURCES as readonly string[]).includes(v);
const SOURCE_DERIVATIVE_KEYS='bridgeLayer,cells,derivedLayerMap,frame,layerMapSource,lefWriter,mode,parent,schemaVersion';
const isCellClass=(v:unknown):v is CatalogCellClass=>v==='combinational'||v==='static-tie'||v==='sequential'||v==='transparent-latch';
type PinDirections=Readonly<Record<string,'INPUT'|'OUTPUT'|'POWER'|'GROUND'>>;
const CONTROL_KEYS=['accessCombinations,arrangements'];
/** Validate the declared charSemantics object and derive its expected LEF pin directions. */
function validateCharSemantics(charCategory:RetainedCellClass,functionName:string,candidate:unknown):{semantics:Record<string,unknown>;pins:PinDirections}{
  if(!isObject(candidate))throw new Error('Unsupported cell catalog entry');
  const names=(values:unknown[])=>new Set(values).size===values.length;
  if(charCategory==='static-tie'){
    if(!hasKeys(candidate,['constant','groundPin','outputPin','powerPin'],['producer']) || !isPin(candidate.outputPin) || !isPin(candidate.powerPin) || !isPin(candidate.groundPin) || ![0,1].includes(candidate.constant as number) || !names([candidate.outputPin,candidate.powerPin,candidate.groundPin]))throw new Error('Unsupported cell catalog entry');
    const constant=candidate.constant as 0|1;
    if((functionName==='TIEHI' && constant!==1) || (functionName==='TIELO' && constant!==0))throw new Error('Unsupported cell catalog entry');
    return {semantics:candidate,pins:({[candidate.outputPin as string]:'OUTPUT',[candidate.powerPin as string]:'POWER',[candidate.groundPin as string]:'GROUND'} as PinDirections)};
  }
  if(charCategory==='sequential'){
    if(!hasKeys(candidate,['asyncControl','clockPin','dataPin','groundPin','outputPin','powerPin'],['producer']) || !isPin(candidate.clockPin) || !isPin(candidate.dataPin) || !isPin(candidate.outputPin) || !isPin(candidate.powerPin) || !isPin(candidate.groundPin))throw new Error('Unsupported cell catalog entry');
    const control=candidate.asyncControl;
    if(!isObject(control) || !hasKeys(control,['activeLevel','kind','pin']) || !isPin(control.pin) || !['reset','set'].includes(String(control.kind)) || !['low','high'].includes(String(control.activeLevel)))throw new Error('Unsupported cell catalog entry');
    if((functionName==='DFF_RESET' && control.kind!=='reset') || (functionName==='DFF_SET' && control.kind!=='set'))throw new Error('Unsupported cell catalog entry');
    const controlPin=control.pin as string;
    if(!names([candidate.clockPin,candidate.dataPin,candidate.outputPin,candidate.powerPin,candidate.groundPin,controlPin]))throw new Error('Unsupported cell catalog entry');
    return {semantics:candidate,pins:({[candidate.clockPin as string]:'INPUT',[candidate.dataPin as string]:'INPUT',[candidate.outputPin as string]:'OUTPUT',[candidate.powerPin as string]:'POWER',[candidate.groundPin as string]:'GROUND',[controlPin]:'INPUT'} as PinDirections)};
  }
  if(!hasKeys(candidate,['dataPin','enablePin','enablePolarity','groundPin','outputPin','powerPin'],['producer']) || !isPin(candidate.dataPin) || !isPin(candidate.enablePin) || !isPin(candidate.outputPin) || !isPin(candidate.powerPin) || !isPin(candidate.groundPin) || candidate.enablePolarity!=='low')throw new Error('Unsupported cell catalog entry');
  if(!names([candidate.dataPin,candidate.enablePin,candidate.outputPin,candidate.powerPin,candidate.groundPin]))throw new Error('Unsupported cell catalog entry');
  return {semantics:candidate,pins:({[candidate.dataPin as string]:'INPUT',[candidate.enablePin as string]:'INPUT',[candidate.outputPin as string]:'OUTPUT',[candidate.powerPin as string]:'POWER',[candidate.groundPin as string]:'GROUND'} as PinDirections)};
}
/** The class-specific producer binding must match the diagnostic-config runtime field exactly. */
async function verifyProducerBinding(producer:unknown,runtime:unknown,runtimeKey:string):Promise<void>{
  if(producer===undefined)return;
  if(!isReference(producer) || !isObject(runtime))throw new Error('Invalid cell producer reference');
  const bound=runtime[runtimeKey];
  if(!isReference(bound) || bound.path!==producer.path || bound.sha256!==producer.sha256)throw new Error('Cell producer is not bound to its diagnostic configuration');
  await verifiedFile(producer);
}
function verifyLefPins(lef:unknown,expected:PinDirections):void{
  if(!isObject(lef)||!isObject(lef.pins))throw new Error('Cell entry sources or characterization differ');
  const pins=lef.pins as Record<string,unknown>,names=Object.keys(expected);
  if(Object.keys(pins).length!==names.length || names.some(name=>pins[name]!==expected[name]))throw new Error('Cell entry sources or characterization differ');
}
function verifyCommonSources(generation:Buffer,lef:Buffer,cell:Record<string,unknown>,height:number):Record<string,unknown>{
  const g=JSON.parse(generation.toString()),l=JSON.parse(lef.toString());
  if(g.tech!=='sky130' || g.track_num!==height || l.subckt!==cell.subckt || l.siteHeightNm!==height*300 || typeof l.scope!=='string' || !l.scope.startsWith('provisional research SITE'))throw new Error('Cell entry sources or characterization differ');
  return l as Record<string,unknown>;
}
function subcktPorts(netlist:Buffer,subckt:string):string[]{
  const lines=netlist.toString().split(/\r?\n/),index=lines.findIndex(line=>/^\s*\.subckt\s/i.test(line));
  if(index<0)throw new Error('Cell entry sources or characterization differ');
  const first=/^\s*\.subckt\s+(\S+)(.*)$/i.exec(lines[index]!);
  if(!first || first[1]!==subckt)throw new Error('Cell entry sources or characterization differ');
  let text=first[2]!;
  for(let next=index+1;next<lines.length;next++){const line=lines[next]!;if(!/^\s*\+/.test(line))break;text+=' '+line.replace(/^\s*\+/,'');}
  const ports=text.trim().split(/\s+/).filter(Boolean);
  if(ports.length!==3 || new Set(ports).size!==3 || !ports.every(isPin))throw new Error('Cell entry sources or characterization differ');
  return ports;
}
async function requireReference(value:unknown):Promise<Buffer>{
  if(!isReference(value))throw new Error('Invalid administrator asset reference');
  return verifiedFile(value);
}
function verifyStaticTieBridge(bridge:Buffer,semantics:Record<string,unknown>):void{
 const b=JSON.parse(bridge.toString()) as {scanLibcharConfig?:{cells?:unknown}},cells=b.scanLibcharConfig?.cells;
 if(!Array.isArray(cells) || cells.length!==1 || !isObject(cells[0]))throw new Error('Cell entry sources or characterization differ');
 const tie=cells[0] as Record<string,unknown>,constant=semantics.constant as 0|1;
 if(!Array.isArray(tie.inputs) || tie.inputs.length!==0 || tie.output!==semantics.outputPin || tie.power!==semantics.powerPin || tie.ground!==semantics.groundPin || String(tie.function)!==String(constant))throw new Error('Cell entry sources or characterization differ');
 const truthTable=tie.truthTable;
 if(!isObject(truthTable) || Object.keys(truthTable).length!==1 || !Object.hasOwn(truthTable,'') || truthTable['']!==constant)throw new Error('Cell entry sources or characterization differ');
}
/** Validate the fixed combinational source shape shared by v2 and v3 catalog cells. */
async function loadCombinationalSources(config:DiagnosticConfig,cell:Record<string,unknown>,height:7|9,withAccess=false):Promise<void>{
  if(!config.charRuntime || !config.assets.lefProfile || config.generation.arrangementBase || Boolean(config.generation.nativeAccessProfile)!==withAccess || Boolean(config.generation.nativeAccessSource)!==withAccess)throw new Error('Cell entry requires fixed combinational diagnostic stages');
  const [gen,lef,net,bridge]=await Promise.all([verifiedFile(config.generation.config),verifiedFile(config.assets.lefProfile),verifiedFile(config.generation.netlist),verifiedFile(config.charRuntime.bridgeTemplate)]);
  const g=JSON.parse(gen.toString()),l=JSON.parse(lef.toString()),b=JSON.parse(bridge.toString()),cc=b.scanLibcharConfig?.cells;
  const names=[...net.toString().matchAll(/^\s*\.subckt\s+(\S+)/gim)].map(m=>m[1]);
  if(g.tech!=='sky130' || g.track_num!==height || l.subckt!==cell.subckt || l.siteHeightNm!==height*300 || typeof l.scope!=='string' || !l.scope.startsWith('provisional research SITE') || names.length!==1 || names[0]!==cell.subckt || !Array.isArray(cc) || cc.length!==1 || !Array.isArray(cc[0]?.inputs) || cc[0].inputs.length<1 || cc[0].inputs.length>3 || ![...cc[0].inputs,cc[0].output,cc[0].power,cc[0].ground].every((v:unknown)=>typeof v==='string' && /^[A-Za-z_][A-Za-z0-9_$]*$/.test(v)) || new Set([...cc[0].inputs,cc[0].output,cc[0].power,cc[0].ground]).size!==cc[0].inputs.length+3 || typeof cc[0].function!=='string' || !/^[A-Za-z0-9_!&|^() ]+$/.test(cc[0].function) || !cc[0].truthTable || typeof cc[0].truthTable!=='object' || Object.keys(cc[0].truthTable).length!==2**cc[0].inputs.length || Object.entries(cc[0].truthTable).some(([key,v])=>!new RegExp(`^[01]{${cc[0].inputs.length}}$`).test(key) || (v!==0 && v!==1)))throw new Error('Cell entry sources or characterization differ');
}
/** Validate a native-MR non-combinational cell against its full diagnostic configuration. */
async function loadNativeNonCombinationalSources(config:DiagnosticConfig,cell:Record<string,unknown>,height:7|9,charCategory:RetainedCellClass,semantics:Record<string,unknown>,pins:PinDirections):Promise<void>{
  if(!config.assets.lefProfile)throw new Error('Cell entry requires complete diagnostic stages');
  const producer=semantics.producer,runtimeKey=PRODUCER_RUNTIME_KEY[charCategory]!;
  await verifyProducerBinding(producer,config.charRuntime,runtimeKey);
  if(charCategory==='static-tie'){
    if(!config.charRuntime || config.generation.arrangementBase || config.generation.nativeAccessProfile || config.generation.nativeAccessSource)throw new Error('Static tie entry requires fixed diagnostic stages');
    const [generation,lef,netlist,bridge]=await Promise.all([verifiedFile(config.generation.config),verifiedFile(config.assets.lefProfile),verifiedFile(config.generation.netlist),verifiedFile(config.charRuntime.bridgeTemplate)]);
    const l=verifyCommonSources(generation,lef,cell,height);
    verifyLefPins(l,pins);
    const ports=subcktPorts(netlist,cell.subckt as string);
    if(new Set([...ports,...Object.keys(pins)]).size!==3)throw new Error('Cell entry sources or characterization differ');
    verifyStaticTieBridge(bridge,semantics);
    return;
  }
  const [generation,lef]=await Promise.all([verifiedFile(config.generation.config),verifiedFile(config.assets.lefProfile)]);
  const l=verifyCommonSources(generation,lef,cell,height);
  verifyLefPins(l,pins);
}
const DERIVATIVE_PARENT_KEYS='gds,lef,source';
const DERIVATIVE_CELL_KEYS='bridgeBoxNm,function,gateSupply,name,netlist,output';
/**
 * Load and verify a bound source-derivative generation producer: the producer must be the installed
 * repo `source_derivative.py`, and the request must be a complete hash-bound `acg.source-derivative.v1`
 * request. This validates the declared generation source; it does not execute the producer.
 */
export async function loadSourceDerivativeBinding(value:unknown):Promise<CatalogSourceDerivative>{
 if(!isObject(value) || !hasKeys(value,['producer','request']))throw new Error('Invalid source derivative binding');
 const producer=value.producer,request=value.request;
 if(!isReference(producer) || !isReference(request))throw new Error('Invalid source derivative binding');
 if(!producer.path.endsWith('/scripts/acg_cellgen/source_derivative.py'))throw new Error('Source derivative producer is not the installed producer');
 await verifiedFile(producer);
 const raw:unknown=JSON.parse((await verifiedFile(request,64*1024)).toString('utf8'));
 if(!isObject(raw) || Object.keys(raw).sort().join(',')!==SOURCE_DERIVATIVE_KEYS || raw.schemaVersion!=='acg.source-derivative.v1' || raw.mode!=='parent-gate-bridge')throw new Error('Invalid source derivative request');
 const parent=raw.parent;
 if(!isObject(parent) || Object.keys(parent).sort().join(',')!==DERIVATIVE_PARENT_KEYS)throw new Error('Invalid source derivative parent');
 for(const name of ['gds','source','lef'] as const)await requireReference(parent[name]);
 await requireReference(raw.layerMapSource);await requireReference(raw.lefWriter);
 const frame=raw.frame;
 if(!isObject(frame) || Object.keys(frame).sort().join(',')!=='dbuUm,nominalSizeNm,rowCount,siteHeightNm,siteWidthNm' || frame.dbuUm!==0.00025 || frame.siteWidthNm!==30 || frame.siteHeightNm!==2700 || frame.rowCount!==1 || JSON.stringify(frame.nominalSizeNm)!=='[9390,2700]')throw new Error('Invalid source derivative frame');
 if(JSON.stringify(raw.bridgeLayer)!=='[68,20]')throw new Error('Invalid source derivative bridge layer');
 const layerMap=raw.derivedLayerMap;
 if(!isObject(layerMap) || Object.keys(layerMap).sort().join(',')!=='name,schemaVersion,scope' || layerMap.schemaVersion!=='acg.lef.layer-map.v3' || typeof layerMap.name!=='string' || !layerMap.name.trim() || typeof layerMap.scope!=='string' || !layerMap.scope.trim())throw new Error('Invalid source derivative layer map');
 const cells=raw.cells;
 if(!Array.isArray(cells) || cells.length!==2)throw new Error('Invalid source derivative cells');
 for(const cell of cells){
  if(!isObject(cell) || Object.keys(cell).sort().join(',')!==DERIVATIVE_CELL_KEYS || !isPin(cell.name) || !['HI','LO'].includes(cell.output as string) || !['0','1'].includes(cell.function as string) || !['VDD','VSS'].includes(cell.gateSupply as string) || !Array.isArray(cell.bridgeBoxNm) || cell.bridgeBoxNm.length!==4 || cell.bridgeBoxNm.some(v=>!Number.isSafeInteger(v)))throw new Error('Invalid source derivative cell');
  await requireReference(cell.netlist);
 }
 if(new Set(cells.map(cell=>(cell as Record<string,unknown>).output)).size!==2)throw new Error('Invalid source derivative output coverage');
 return {producer,request};
}
/** Load and verify a retained (non native-MR) per-cell source configuration. Exported for tests. */export async function loadAcgRetainedCellConfig(ref:Reference,entry:{master:string;subckt:string;height:7|9;function:string;charCategory:RetainedCellClass;charSemantics:Record<string,unknown>}):Promise<RetainedCellSource>{
  const raw:unknown=JSON.parse((await verifiedFile(ref)).toString('utf8'));
  const requiredKeys='cell,charRuntime,lefProfile,limitations,parentGeneration,provenance,publicRuntimeEnabled,schemaVersion,status';
  const layoutKeys='cell,charRuntime,layoutGeneration,lefProfile,limitations,parentGeneration,provenance,publicRuntimeEnabled,schemaVersion,status';
  if(!isObject(raw) || ![requiredKeys,layoutKeys].includes(Object.keys(raw).sort().join(',')) || raw.schemaVersion!=='acg.retained-cell-config.v1' || raw.status!=='diagnostic-ineligible' || raw.publicRuntimeEnabled!==false)throw new Error('Invalid retained cell configuration');
  const cell=raw.cell;
  if(!isObject(cell) || Object.keys(cell).sort().join(',')!=='charCategory,extractionEvidence,gds,height,lef,lefEvidence,liberty,master,netlist,pex,pv,subckt' || cell.master!==entry.master || cell.subckt!==entry.subckt || cell.height!==entry.height || cell.charCategory!==entry.charCategory || !isPin(cell.master) || !isPin(cell.subckt))throw new Error('Retained cell identity differs');
  const {pins}=validateCharSemantics(entry.charCategory,entry.function,entry.charSemantics);
  const netlist=await requireReference(cell.netlist);
  for(const name of ['gds','lef','lefEvidence','pv'] as const)await requireReference(cell[name]);
  const both=(a:unknown,b:unknown)=>a===null?b===null:b!==null;
  if(!both(cell.pex,cell.extractionEvidence))throw new Error('Retained extraction binding is incomplete');
  if(cell.pex!==null)await Promise.all([requireReference(cell.pex),requireReference(cell.extractionEvidence)]);
  if(cell.liberty!==null)await requireReference(cell.liberty);
  if(!netlist.toString().match(new RegExp(`^\\s*\\.subckt\\s+${entry.subckt.replace(/[$]/g,'\\$&')}(\\s|$)`,'im')))throw new Error('Retained netlist does not declare the catalog subckt');
  const lefProfile=await requireReference(raw.lefProfile),l=JSON.parse(lefProfile.toString());
  if(!isObject(l) || Object.keys(l).sort().join(',')!=='pins,rowCount,schemaVersion,scope,siteHeightNm,siteWidthNm,subckt' || l.subckt!==cell.subckt || l.siteHeightNm!==entry.height*300 || typeof l.scope!=='string' || typeof l.schemaVersion!=='string')throw new Error('Retained LEF profile differs');
  verifyLefPins(l,pins);
  const provenance=await requireReference(raw.provenance),p=JSON.parse(provenance.toString());
  if(!isObject(p) || p.schemaVersion!=='acg.retained-cell-provenance.v1')throw new Error('Invalid retained cell provenance');
  if(raw.parentGeneration!==null){
    const parent=raw.parentGeneration;
    if(!isObject(parent) || Object.keys(parent).sort().join(',')!=='config,netlist,rules')throw new Error('Invalid retained parent generation');
    await Promise.all(['config','rules','netlist'].map(name=>requireReference(parent[name])));
  }
  if(raw.charRuntime!==null){
    const runtime=raw.charRuntime;
    if(!isObject(runtime) || Object.keys(runtime).sort().join(',')!=='bridgeTemplate,latchProducer,sequentialProducer,staticChar')throw new Error('Invalid retained characterization runtime');
    for(const name of ['bridgeTemplate','staticChar','sequentialProducer','latchProducer'] as const)if(runtime[name]!==null)await requireReference(runtime[name]);
    await verifyProducerBinding(entry.charSemantics.producer,runtime,PRODUCER_RUNTIME_KEY[entry.charCategory]!);
    if(entry.charCategory==='static-tie' && runtime.bridgeTemplate!==null)verifyStaticTieBridge(await requireReference(runtime.bridgeTemplate),entry.charSemantics);
  }else if(entry.charSemantics.producer!==undefined)throw new Error('Invalid cell producer reference');
  let layoutGeneration:CatalogLayoutGeneration|undefined;
  if(raw.layoutGeneration!==undefined){
    const value=raw.layoutGeneration;
    if(!isObject(value) || Object.keys(value).sort().join(',')!=='producer,request')throw new Error('Invalid declared layout generation binding');
    const producer=value.producer as Reference,request=value.request as Reference;
    await requireReference(producer);const requestBytes=await requireReference(request);
    const requestValue=JSON.parse(requestBytes.toString('utf8'));
    if(!isObject(requestValue) || requestValue.schemaVersion!=='acg.retained-layout-generation.v1' || !isObject(requestValue.cell) || !isObject(requestValue.request))throw new Error('Invalid declared layout generation request');
    const requested=requestValue.cell as Record<string,unknown>;
    if(requested.master!==cell.master || requested.subckt!==cell.subckt)throw new Error('Declared layout request cell differs');
    for(const name of ['netlist','gds','lef','lefEvidence','pv','pex','extractionEvidence'] as const){
      const expected=(cell[name] as Reference|null);
      const actual=requested[name];
      if(expected===null || !isObject(actual) || (actual as Reference).sha256!==expected.sha256 || (actual as Reference).path!==expected.path)throw new Error(`Declared layout request ${name} differs`);
    }
    const provenanceRef=raw.provenance as Reference;
    const requestProvenance=requestValue.request as Reference;
    if(requestProvenance.path!==provenanceRef.path || requestProvenance.sha256!==provenanceRef.sha256)throw new Error('Declared layout request provenance differs');
    layoutGeneration={producer,request};
  }
  const limitations=raw.limitations;
  if(!Array.isArray(limitations) || !limitations.length || limitations.some(v=>typeof v!=='string' || !v.trim()))throw new Error('Invalid retained cell limitations');
  const sourceHashes:Record<string,string>={netlist:(cell.netlist as Reference).sha256,gds:(cell.gds as Reference).sha256,lef:(cell.lef as Reference).sha256,lefEvidence:(cell.lefEvidence as Reference).sha256,pv:(cell.pv as Reference).sha256,lefProfile:(raw.lefProfile as Reference).sha256};
  if(layoutGeneration){sourceHashes.retainedLayoutProducer=layoutGeneration.producer.sha256;sourceHashes.retainedLayoutRequest=layoutGeneration.request.sha256;}
  return {ref,config:raw as RetainedCellConfig,sourceHashes,provenancePath:(raw.provenance as Reference).path};
}
/** Administrator-pinned research catalog. This loader does not grant admission. */
async function verifyRoutedAccess(cfg:RetainedLayoutConfig,routedAccess:boolean,signalPins:string[],count=1,phase=1):Promise<void>{
  const profile=JSON.parse((await verifiedFile(cfg.nativeProfile)).toString());
  if (profile.routedAccess || routedAccess) {
    if (!routedAccess || !isReference(profile.routedAccess)) throw new Error('Catalog access differs from the routed layout');
    await verifyRoutedAccessForCount(count,profile.routedAccess,cfg.cell.master,cfg.cell.gds.sha256,cfg.cell.lef.sha256,signalPins,phase);
  }
}

export async function verifyRoutedAccessForCount(count:number, proof:Reference, master:string, gds:string, lef:string, pins:string[], phase=1){
  if(count===1 && (phase===0 || phase===1)) return verifyRoutedAccessProof(proof,master,gds,lef,pins,phase);
  if(count===2) return verifyDualRoutedAccess(proof,master,gds,lef,pins,phase);
  throw Error('Unsupported routed access count');
}

export async function verifyRoutedAccessProof(proofRef:Reference,master:string,gds:string,lef:string,signalPins:string[],phase=1):Promise<void>{
    const proof=JSON.parse((await verifiedFile(proofRef)).toString());
    const signals=[...signalPins].sort();
    if (proof.master!==master || proof.physical?.sha256!==gds
        || proof.abstract?.sha256!==lef || proof.routerViolations!==0
        || JSON.stringify(proof.detectedOpenControls)!==JSON.stringify(signals)
        || JSON.stringify(Object.keys(proof.landings??{}).sort())!==JSON.stringify(signals)
        || !isReference(proof.layout) || !isReference(proof.database))
      throw new Error('Routed access evidence differs from the selected cell');
    await verifiedFile(proof.layout);
    await verifiedFile(proof.database);
    for (const pin of signals) {
      const landing=proof.landings[pin], xy=landing?.localNm;
      if (!Array.isArray(xy) || xy.length!==2 || !xy.every(Number.isSafeInteger)
          || (xy[0]-230)%460!==0 || (xy[1]-170-340*phase)%680!==0
          || JSON.stringify(landing.windowNm)!==JSON.stringify([xy[0]-160,xy[1]-130,xy[0]+160,xy[1]+130]))
        throw new Error('Routed signal lacks a landing on phase '+phase+': '+pin);
    }
}

export async function verifyWidthVariantBuffer(arrangement:Reference,sourceRef:unknown,
    cell:Pick<RetainedLayoutConfig['cell'],'gds'|'pv'|'netlist'|'master'>):Promise<void> {
  const read = async (value:unknown) => {
    if (!isReference(value)) throw Error('Missing interdigit buffer source binding');
    return JSON.parse((await verifiedFile(value)).toString());
  };
  const pads = await read(arrangement);
  const source = await read(sourceRef);
  const placement = await read(pads.placement);
  const native = await read(pads.nativeRoute);
  const final = await read(pads.finalPhysical);
  const pv = await read(cell.pv);
  const row = placement.grid?.rows?.[0];
  const fingers = (devices:{name:string,gate:string,width:number}[]) => devices
    .filter(d=>d.name!=='dummy').map(d=>[d.gate,Math.round(d.width)]);
  if (source.formalCatalogMember!==false || !isReference(source.variant) || !isReference(source.original)
      || source.original.sha256!=='c8cd6097e977cecd72699e759a62ceaacc34f1f39285f45e5ab646d26f80622b'
      || source.variant.sha256!=='18772c2870eb0deaff94cde87618b405b3cf37ce08778adb679927f0c3b0487f'
      || native.inputs?.[3]?.sha256!==source.variant.sha256 || native.inputs?.[4]?.sha256!==pads.placement.sha256
      || native.returnCode!==0 || native.routedGds?.stream?.sha256!==pads.preWindowGds?.sha256
      || final.route?.sha256!==pads.nativeRoute.sha256 || !final.physicalPass || final.gds?.sha256!==cell.gds.sha256
      || final.summary?.sha256!==cell.pv.sha256 || pv.gds_hash!=='sha256:'+cell.gds.sha256
      || pv.source_netlist_hash!=='sha256:'+cell.netlist.sha256 || !pv.lvs?.pass
      || JSON.stringify(pv.drc?.decks?.map((d:{marker_count:number})=>d.marker_count))!=='[0,0]'
      || placement.grid?.rows?.length!==1 || !Array.isArray(row?.pmos) || !Array.isArray(row?.nmos)
      || JSON.stringify(fingers(row.pmos))!=='[["net_1",420],["A",420],["net_1",420],["A",420]]'
      || JSON.stringify(fingers(row.nmos))!=='[["net_1",520],["A",520]]')
    throw Error('Interdigit buffer source or physical proof differs');
  const variant=(await verifiedFile(source.variant)).toString();
  const renamed=variant.replace(/^(\.(?:subckt|ends)\s+)research_buf_2inv_v1\b/gim,'$1'+cell.master);
  if (renamed!==(await verifiedFile(cell.netlist)).toString())
    throw Error('Interdigit buffer schematic differs from width variant');
}

async function verifyNandDerivedInverter(cfg:RetainedLayoutConfig,count:number,phase:number) {
  const read = async (value:unknown) => {
    if (!isReference(value)) throw Error('Missing NAND-derived inverter source');
    return JSON.parse((await verifiedFile(value)).toString());
  };
  const route=await read(cfg.provenance);
  const final=await read(route.inverterPhysical);
  const parent=await read(final.route);
  const donor=await read(route.nandCatalogConfig);
  const donorRoute=await read(donor.provenance);
  const pads=await read(donorRoute.arrangementReadback);
  const pv=await read(cfg.cell.pv);
  const abstract=await read(cfg.cell.lefEvidence);
  if (donor.cell.master!=='m02_interdigit_nand2_2' || donor.cell.height!==cfg.cell.height
      || donor.cell.gds.sha256!==parent.gds.sha256 || donor.cell.pv.sha256!==parent.pv.sha256
      || donor.cell.netlist.sha256!==final.source.sha256 || pads.gdsSha256!==parent.gds.sha256
      || pads.pvSha256!==parent.pv.sha256 || JSON.stringify(pads.orders)!=='["ABAB","AABBAABB"]'
      || pads.lvs!==true || JSON.stringify(pads.markerCounts)!=='[0,0]'
      || final.physicalPass!==true || final.gds.sha256!==cfg.cell.gds.sha256 || final.summary.sha256!==cfg.cell.pv.sha256
      || final.reference.sha256!==cfg.cell.netlist.sha256 || pv.gds_hash!=='sha256:'+cfg.cell.gds.sha256
      || pv.source_netlist_hash!=='sha256:'+cfg.cell.netlist.sha256 || !pv.lvs?.pin_bindings?.pass
      || pv.pass!==true || pv.drc?.marker_count!==0 || abstract.siteHeightNm!==300*cfg.cell.height
      || abstract.compositeBoundary?.sourceGdsSha256!==cfg.cell.gds.sha256)
    throw Error('NAND-derived inverter differs from its verified source');
  await verifyRoutedAccess(donor,true,['A','B','Y'],count,phase);
  for (const pin of ['A','Y']) {
    const points=count===2?route.coveredCentersNm[pin]:route.landings[pin].localNm;
    if (JSON.stringify(points)!==JSON.stringify(pads.centersNm[pin]))
      throw Error('Inverter contacts differ from verified NAND contacts');
  }
  const devices=(data:Buffer)=>data.toString().split(/\r?\n/).filter(line=>line.startsWith('X')).map(line=>line.trim().split(/\s+/));
  const expected=devices(await verifiedFile(donor.cell.netlist)).map(fields=>
    fields.map((v,i)=>i>=1 && i<=4 && v==='B'?'VDD':v));
  if (expected.length!==8 || JSON.stringify(expected)!==JSON.stringify(devices(await verifiedFile(cfg.cell.netlist))))
    throw Error('Inverter transistor connections differ from the rail-strapped NAND');
}

/** Verify the sampled trigger against both routed primitives and the actual 168-device source. */
export async function verifySampledSequentialSource(proof:Reference, cell:Pick<RetainedLayoutConfig['cell'],'master'|'height'|'netlist'|'gds'|'pv'>, functionName:string, count:number, phase:number) {
  const read = async (ref:unknown) => {
    if (!isReference(ref)) throw Error('Missing sampled trigger source');
    return JSON.parse((await verifiedFile(ref)).toString());
  };
  const record=await read(proof);
  const schematic=await read(record.schematic);
  const latch=functionName==='LATCH_N';
  const composed=functionName==='DFF_SET' && cell.height===9 && schematic.master==='m02_dual_inversion_dff_set';
  const core=composed?await read(schematic.resetSource):schematic;
  const sample=latch?schematic:await read(schematic.source);
  const design=await read(sample.design);
  const variables=design.points.find((p:{pointId:string})=>p.pointId===schematic.point)?.variables;
  const inverter=await read(record.inverterConfig);
  const donor=await read((await read(inverter.provenance)).nandCatalogConfig);
  const physical=await read(record.physical);
  const pv=await read(cell.pv);
  if (sample.point!==schematic.point || !isDeepStrictEqual(variables,sample.variables)
      || variables?.tx_arrangement!=='interdigit' || variables.cell_height_tracks!==cell.height
      || variables.pin_access_count!==count || variables.pin_offset_phase!==phase
      || (latch?schematic.master!=='m02_interdigit_latch_n':schematic.function!==functionName) || schematic.master!==cell.master || schematic.reference.sha256!==cell.netlist.sha256
      || schematic.modelManifest.sha256!==sample.modelManifest.sha256 || schematic.mosCount!==(composed?184:latch?40:168) || core.instances.length!==(latch?5:21)
      || physical.gds.sha256!==cell.gds.sha256 || physical.source.sha256!==cell.netlist.sha256 || physical.summary.sha256!==cell.pv.sha256
      || !physical.physicalPass || !pv.pass || pv.drc.marker_count!==0 || !pv.lvs.pin_bindings.pass
      || pv.gds_hash!=='sha256:'+cell.gds.sha256 || pv.source_netlist_hash!=='sha256:'+cell.netlist.sha256)
    throw Error('Sampled trigger differs from selected coordinate, schematic or physical result');
  await verifyNandDerivedInverter(inverter,count,phase);
  const devices = async (ref:Reference) => (await verifiedFile(ref)).toString().split(/\r?\n/)
    .filter(line=>line.startsWith('X')).map(line=>line.trim().split(/\s+/));
  const primitives:Record<string,string[][]>={};
  for (const [kind,parent] of [['inv',inverter],['nand',donor]] as const) {
    const origin=sample.parents[kind];
    if (parent.cell.height!==cell.height || ['gds','netlist','pv'].some(k=>parent.cell[k].sha256!==origin[k].sha256))
      throw Error('Sampled trigger primitive differs from verified interdigit parent');
    primitives[kind]=await devices(origin.netlist);
    if (primitives[kind].length!==8) throw Error('Unexpected primitive device count');
  }
  if(latch) {
    const access=await read(record.access);
    const route=await read(access.route);
    const view=await read(route.source);
    const request=await read(access.inputs[0]);
    const geometry=await read(view.plan);
    if (!isDeepStrictEqual(view.gds,cell.gds) || !isDeepStrictEqual(view.pv,cell.pv)
        || request.sourceProvenance?.point!==schematic.point || !isDeepStrictEqual(request.sourceProvenance?.variables,variables)
        || !isDeepStrictEqual(request.sourceProvenance?.design,schematic.design) || geometry.phase!==phase || geometry.count!==count
        || !access.inputs.some((input:Reference)=>isDeepStrictEqual(input,record.physical)))
      throw Error('Latch contact evidence differs from the selected point or routed cell');
  }
  if (composed && (core.function!=='DFF_RESET' || core.master!=='m02_interdigit_dff_reset'
      || core.point!==schematic.point || core.mosCount!==168
      || !isDeepStrictEqual(core.ports,['D','CLK','RN','Q','VDD','VSS'])
      || !isDeepStrictEqual(schematic.ports,['D','CLK','SN','Q','VDD','VSS'])
      || !isDeepStrictEqual(core.model,schematic.model) || !isDeepStrictEqual(core.source,schematic.source)
      || !isDeepStrictEqual(core.modelManifest,schematic.modelManifest)
      || !isDeepStrictEqual(sample.parents.inv.netlist,schematic.inverter)))
    throw Error('Composed trigger differs from its sampled reset or inverter');
  const instances=latch?core.instances.map(([name,kind,ports]:[string,string,Record<string,string>])=>({name,kind,ports})):core.instances;
  const flat=instances.flatMap((gate:{name:string;kind:string;ports:Record<string,string>})=>
    primitives[gate.kind].map(([name,...fields])=>['X'+gate.name+'_'+name.slice(1),
      ...fields.slice(0,4).map(pin=>gate.ports[pin]??gate.name+(latch?'_':'__')+pin),...fields.slice(4)]));
  if (flat.length!==core.mosCount || !isDeepStrictEqual(flat,await devices(composed?core.reference:cell.netlist)))
    throw Error('Sampled trigger transistor connections differ from its validated primitives');
  if (composed) {
    const connect=(rows:string[][],prefix:string,ports:Record<string,string>)=>rows.map(([name,...fields])=>
      ['X'+prefix+name.slice(1),...fields.slice(0,4).map(pin=>ports[pin]??prefix+pin),...fields.slice(4)]);
    const rails={VDD:'VDD',VSS:'VSS'};
    const expected=[...connect(primitives.inv,'pre_',{...rails,A:'D',Y:'din_b'}),
      ...connect(flat,'core_',{...rails,D:'din_b',CLK:'CLK',RN:'SN',Q:'q_b'}),
      ...connect(primitives.inv,'post_',{...rails,A:'q_b',Y:'Q'})];
    if (!isDeepStrictEqual(expected,await devices(cell.netlist)))
      throw Error('Composed trigger connections differ from the reset and inverter sources');
  }
}

export const verifySampledTriggerSource = verifySampledSequentialSource;

async function verifyInverterPairBuffer(cfg:RetainedLayoutConfig,count:number,phase:number) {
  const read = async (value:unknown) => {
    if (!isReference(value)) throw Error('Missing inverter pair reference');
    return JSON.parse((await verifiedFile(value)).toString());
  };
  const proof=await read(cfg.provenance);
  const pair=await read(proof.bufferPair);
  const assembly=await read(proof.assembly);
  const donor=await read(proof.inverterCatalogConfig);
  const parentRoute=await read(pair.route);
  const parent=await read(parentRoute.source);
  const parentProof=await read(donor.provenance);
  const pv=await read(cfg.cell.pv);
  const abstract=await read(cfg.cell.lefEvidence);
  const donorAbstract=await read(donor.cell.lefEvidence);
  const pitch=assembly.pitchDbu;
  const size=donorAbstract.compositeBoundary.sizeDbu;
  if (donor.cell.height!==7 || donor.cell.master!=='m02_interdigit_nand2_2_inv'
      || donor.cell.gds.sha256!==parent.gds.sha256 || donor.cell.pv.sha256!==parent.pv.sha256
      || pair.source.sha256!==donor.cell.netlist.sha256 || assembly.inverter.sha256!==parentProof.inverterPhysical.sha256
      || assembly.gds.sha256!==parent.gds.sha256 || assembly.route.sha256!==pair.route.sha256
      || pair.physicalPass!==true || pair.gds.sha256!==cfg.cell.gds.sha256 || pair.summary.sha256!==cfg.cell.pv.sha256
      || pair.reference.sha256!==cfg.cell.netlist.sha256 || pv.gds_hash!=='sha256:'+cfg.cell.gds.sha256
      || pv.source_netlist_hash!=='sha256:'+cfg.cell.netlist.sha256 || !pv.lvs?.pin_bindings?.pass
      || !pv.pass || pv.drc?.marker_count!==0 || abstract.siteHeightNm!==2100
      || abstract.compositeBoundary?.sourceGdsSha256!==cfg.cell.gds.sha256
      || !Number.isSafeInteger(pitch) || pitch<size[0] || abstract.dbuUm!==donorAbstract.dbuUm
      || JSON.stringify(abstract.compositeBoundary.sizeDbu)!==JSON.stringify([pitch+size[0],size[1]]))
    throw Error('Buffer geometry differs from its inverter pair');
  await verifyNandDerivedInverter(donor,count,phase);
  await verifyRoutedAccess(donor,true,['A','Y'],count,phase);
  for (const pin of ['A','Y']) {
    const centers=(r:typeof proof):number[][]=>count===2?r.coveredCentersNm[pin]:[r.landings[pin].localNm];
    const dx=pin==='Y'?Math.round(pitch*Number(abstract.dbuUm)*1000):0;
    const expected=centers(parentProof).map(([x,y])=>[x+dx,y]);
    if (JSON.stringify(centers(proof))!==JSON.stringify(expected)) throw Error('Buffer pair contacts differ');
  }
  const devices=(data:Buffer)=>data.toString().split(/\r?\n/).filter(line=>line.startsWith('X')).map(line=>line.trim().split(/\s+/));
  const inverter=devices(await verifiedFile(donor.cell.netlist));
  const expected=[0,1].flatMap(stage=>{
    const nets:Record<string,string>={VDD:'VDD',VSS:'VSS',A:stage===0?'A':'link',Y:stage===0?'link':'Y'};
    return inverter.map(([name,...fields])=>[name+'_'+stage,...fields.slice(0,4).map(n=>nets[n]??('s'+stage+'_'+n)),...fields.slice(4)]);
  });
  if (expected.length!==16 || JSON.stringify(expected)!==JSON.stringify(devices(await verifiedFile(cfg.cell.netlist))))
    throw Error('Buffer transistor connections differ from two cascaded inverters');
}

async function verifyInterdigitConstant(cfg:RetainedLayoutConfig, pin:string, count:number, phase:number) {
  const read = async (value:unknown) => {
    if (!isReference(value)) throw Error('Missing interdigit constant source');
    return JSON.parse((await verifiedFile(value)).toString());
  };
  const proof = await read(cfg.provenance);
  const final = await read(proof.constantPhysical);
  const donor = await read(proof.bufferCatalogConfig);
  const parent = await read(final.route);
  const source = await read(donor.provenance);
  const pv = await read(cfg.cell.pv);
  const pair=cfg.cell.height===7;
  const master=pair?'m02_interdigit_buf_2inv':'research_buf_2inv_v1_placement_replay';
  if (donor.cell.height!==cfg.cell.height || donor.cell.master!==master || parent.gds.sha256!==donor.cell.gds.sha256
      || final.source.sha256!==donor.cell.netlist.sha256 || final.reference.sha256!==cfg.cell.netlist.sha256
      || final.gds.sha256!==cfg.cell.gds.sha256 || final.summary.sha256!==cfg.cell.pv.sha256 || final.physicalPass!==true
      || pv.gds_hash!=='sha256:'+cfg.cell.gds.sha256 || pv.source_netlist_hash!=='sha256:'+cfg.cell.netlist.sha256
      || pv.pass!==true || pv.lvs?.pin_bindings?.pass!==true || pv.drc?.marker_count!==0)
    throw Error('Interdigit constant layout differs from verified source');
  if (pair) {
    await verifyInverterPairBuffer(donor,count,phase);
    await verifyRoutedAccess(donor,true,['A','Y'],count,phase);
  } else {
    await verifyWidthVariantBuffer(source.arrangementReadback,source.alternativeSource,donor.cell);
  }
  const parentPlan=await read(parent.plan);
  const centers=count===2?proof.coveredCentersNm[pin]:[proof.landings[pin].localNm];
  const donorCenters=count===2?source.coveredCentersNm.Y:[source.landings.Y.localNm];
  if (parentPlan.count!==count || parentPlan.phase!==phase || JSON.stringify(centers)!==JSON.stringify(donorCenters))
    throw Error('Constant output windows differ from the sampled buffer');
  const devices = (data:string) => data.split(/\r?\n/).filter(line=>line.startsWith('X')).map(line=>line.trim().split(/\s+/));
  const expected = devices((await verifiedFile(donor.cell.netlist)).toString())
    .map(fields=>fields.map((v,i)=>i>=1 && i<=4 ? (v==='A' ? (pin==='HI'?'VDD':'VSS') : v==='Y'?pin:v) : v));
  if (expected.length!==(pair?16:4) || JSON.stringify(devices((await verifiedFile(cfg.cell.netlist)).toString()))!==JSON.stringify(expected))
    throw Error('Interdigit constant transistor connections differ from verified buffer');
}

export async function loadAcgExperimentalCatalog(ref:Reference,podmanPath:string):Promise<AcgExperimentalCatalog> {
  const catalog:unknown=JSON.parse((await verifiedFile(ref)).toString('utf8'));
  if(!catalog || typeof catalog!=='object' || Array.isArray(catalog))throw new Error('Invalid experimental catalog');
  const c=catalog as Record<string,unknown>;
  const schemaVersion=String(c.schemaVersion),v3=schemaVersion==='acg.experimental-catalog.v3';
  const singleHeight = schemaVersion === SINGLE_HEIGHT_SCHEMA;
  if(singleHeight && Object.keys(c).sort().join(',') !== 'entries,schemaVersion,scope')throw new Error('Invalid single-height catalog');
  if(!CATALOG_KEY_SETS.includes(Object.keys(c).sort().join(',')) || !CATALOG_SCHEMAS.includes(schemaVersion) || (schemaVersion==='acg.experimental-catalog.v1' && c.cells!==undefined) || ((schemaVersion==='acg.experimental-catalog.v2'||v3) && !Array.isArray(c.cells)) || c.scope!=='research-diagnostic-only' || !Array.isArray(c.entries) || c.entries.length!==(singleHeight ? 1 : 2))throw new Error('Invalid experimental catalog');
  const entries=new Map<7|9,{ref:Reference;config:DiagnosticConfig;accessCombinations?:[number,number][]}>();
  for(const item of c.entries){
    if(!item || typeof item!=='object' || Array.isArray(item) || Object.keys(item).sort().join(',')!=='config,tracks')throw new Error('Invalid catalog entry');
    const entry=item as {tracks:unknown;config:Reference};
    if((entry.tracks!==7 && entry.tracks!==9) || entries.has(entry.tracks))throw new Error('Invalid catalog height');
    const config=await loadAcgDiagnosticConfig(entry.config,podmanPath);
    if(!config.charRuntime || !config.assets.lefProfile)throw new Error('Experimental catalog requires complete diagnostic stages');
    const generation=JSON.parse((await verifiedFile(config.generation.config)).toString('utf8'));
    const lef=JSON.parse((await verifiedFile(config.assets.lefProfile)).toString('utf8'));
    if(generation.track_num!==entry.tracks || lef.siteHeightNm!==entry.tracks*300 || typeof lef.scope!=='string' || !lef.scope.startsWith('provisional research SITE'))throw new Error('Catalog height does not match frozen inputs');
    entries.set(entry.tracks,{ref:entry.config,config});
  }
  for(const [height,entry] of entries){const g=entry.config.generation;if(Boolean(g.nativeAccessProfile)!==Boolean(g.nativeAccessSource))throw new Error('Incomplete native access binding');if(g.nativeAccessProfile && g.nativeAccessSource){const id={profile:'sky130-legacy',cellName:'sky130_inverter',imageDigest:entry.config.imageDigest,variables:{cell_height_tracks:height,pin_access_count:1,pin_offset_phase:0},sourceHashes:{nativeAccessSource:g.nativeAccessSource.sha256}} as unknown as AcgCellgenIdentity;entry.accessCombinations=parseNativeAccessProfile(await verifiedFile(g.nativeAccessProfile,65536),id).allowed;}}
  if(singleHeight)return {catalogSha256:ref.sha256,entries};
  const a=entries.get(7)!.config,b=entries.get(9)!.config;
  if(((a.imageId!==b.imageId || a.imageDigest!==b.imageDigest) && !a.generation.nativeAccessProfile && !b.generation.nativeAccessProfile) || a.generation.rules.sha256!==b.generation.rules.sha256 || a.generation.netlist.sha256!==b.generation.netlist.sha256)throw new Error('Catalog profiles do not share frozen source and image');
  const config7=JSON.parse((await verifiedFile(a.generation.config)).toString('utf8')),config9=JSON.parse((await verifiedFile(b.generation.config)).toString('utf8'));
  delete config7.track_num;delete config9.track_num;
  const canonical=(x:unknown):string=>Array.isArray(x)?`[${x.map(canonical).join(',')}]`:x && typeof x==='object'?`{${Object.keys(x).sort().map(k=>`${JSON.stringify(k)}:${canonical((x as Record<string,unknown>)[k])}`).join(',')}}`:JSON.stringify(x);
  if(canonical(config7)!==canonical(config9))throw new Error('Catalog generation inputs differ beyond height');
  const assetHashes=(cfg:DiagnosticConfig)=>Object.fromEntries(Object.entries(cfg.assets).filter(([name])=>name!=='lefProfile').map(([name,value])=>[name,value.sha256]));
  if(canonical(assetHashes(a))!==canonical(assetHashes(b)) || canonical(a.charRuntime)!==canonical(b.charRuntime) || a.referenceScale!==b.referenceScale || a.substrate!==b.substrate || a.pdkInventory?.sha256!==b.pdkInventory?.sha256)throw new Error('Catalog physical or characterization sources differ');
  let arrangementEntry: {ref:Reference;config:DiagnosticConfig}|undefined;
  if(c.arrangement){
    const item=c.arrangement as {config:Reference};
    if(!item || typeof item!=='object' || Object.keys(item).join(',')!=='config')throw new Error('Invalid arrangement catalog entry');
    const config=await loadAcgDiagnosticConfig(item.config,podmanPath),base=config.generation.arrangementBase;
    if(!base || !config.charRuntime || !config.assets.lefProfile)throw new Error('Arrangement catalog requires bound base and complete stages');
    const source=await verifiedFile(base,65536), nativeConfig=JSON.parse((await verifiedFile(config.generation.config)).toString('utf8'));
    if(nativeConfig.track_num!==9 || nativeConfig.tech!=='sky130')throw new Error('Unsupported arrangement native profile');
    const identity={profile:'sky130-legacy',cellName:'sky130_fd_sc_hd__nand2_2',variables:{cell_height_tracks:9,tx_arrangement:'fold'}} as AcgCellgenIdentity;
    await deriveArrangementReplay(identity,source);
    await deriveArrangementReplay({...identity,variables:{...identity.variables,tx_arrangement:'interdigit'}},source);
    arrangementEntry={ref:item.config,config};
  }
  const cells=new Map<string,CatalogCell>();
  if(Array.isArray(c.cells)) for(const value of c.cells){
    if(!value || typeof value!=='object' || Array.isArray(value))throw new Error('Invalid cell catalog entry');
    const x=value as Record<string,unknown>;
    const charCategory=v3?x.charCategory:('combinational' as CatalogCellClass);
    if(!isCellClass(charCategory))throw new Error('Unsupported cell catalog entry');
    const allowed=V3_CELL_KEYS[charCategory],optionalKeys=charCategory==='combinational'?(v3?['generationSource']:[]):['derivative','sourceAbsenceReason'],required=allowed.filter(key=>!optionalKeys.includes(key));
    const declaredAccess=(x.controls as Record<string,unknown>|null)?.accessCombinations;
    const withAccess=v3 && charCategory==='combinational' && x.generationSource===undefined &&
      x.function==='INV' && x.subckt==='sky130_inverter' && x.height===9 && JSON.stringify(declaredAccess)!=='[[1,0]]';
    const dualFunction=typeof x.function==='string' && (x.function!=='INV' || (x.generationSource==='retained-layout' && x.subckt==='sky130_inverter' && JSON.stringify(declaredAccess)==='[[2,0]]')) && CELL_CLASS[x.function]===charCategory;
    const routedPhase=['[[2,0]]','[[1,0]]'].includes(JSON.stringify(declaredAccess))?0:1;
    const folded7tAccess = x.height===7 && charCategory==='combinational' && x.generationSource==='retained-layout'
      && ((x.function==='INV' && x.subckt==='sky130_inverter')
        || (x.function==='NAND2' && x.subckt==='sky130_fd_sc_hd__nand2_1_placement_replay')
        || (x.function==='BUF' && x.subckt==='research_buf_2inv_v1'));
    const folded7tTie=x.height===7 && charCategory==='static-tie' && x.generationSource==='retained-layout'
      && ((x.function==='TIEHI' && x.subckt==='seven_t_tiehi_inv_v1') || (x.function==='TIELO' && x.subckt==='seven_t_tielo_inv_v1'));
    const folded7tStorage=x.height===7 && x.generationSource==='retained-layout'
      && ((charCategory==='transparent-latch' && x.function==='LATCH_N' && x.subckt==='research_7t_latch_n_v1')
        || (charCategory==='sequential' && x.function==='DFF_RESET' && x.subckt==='research_7t_dff_reset_segmented_v2')
        || (charCategory==='sequential' && x.function==='DFF_SET' && x.subckt==='research_7t_dff_set_segmented_v3'));
    const interdigitNand = x.generationSource==='retained-layout' && charCategory==='combinational'
      && x.function==='NAND2' && x.master==='m02_interdigit_nand2_2' && x.subckt===x.master && (x.height===7 || x.height===9);
    const derivedInverter = x.generationSource==='retained-layout' && charCategory==='combinational'
      && x.function==='INV' && x.master==='m02_interdigit_nand2_2_inv' && x.subckt===x.master;
    const pairBuffer = x.height===7 && charCategory==='combinational' && x.generationSource==='retained-layout'
      && x.function==='BUF' && x.master==='m02_interdigit_buf_2inv' && x.subckt===x.master
      && [1,2].some(count=>x.id==='ibex_buffer_7t_interdigit_'+count+'_'+routedPhase
        && JSON.stringify(declaredAccess)===JSON.stringify([[count,routedPhase]]));
    const interdigitTie=v3 && (x.height===7 || x.height===9) && charCategory==='static-tie' && x.generationSource==='retained-layout'
      && (x.function==='TIEHI' || x.function==='TIELO') && x.master===(x.height===7?'m02_interdigit_buf_2inv':'research_buf_2inv_v1_placement_replay')+'_'+x.function.toLowerCase()
      && x.subckt===x.master && [1,2].some(n=>x.id==='ibex_'+String(x.function).toLowerCase()+'_'+x.height+'t_interdigit_'+n+'_'+routedPhase
        && JSON.stringify(declaredAccess)===JSON.stringify([[n,routedPhase]]));
    const interdigitDff=v3 && x.generationSource==='retained-layout' && charCategory==='sequential'
      && (x.function==='DFF_RESET' || x.function==='DFF_SET') && (x.master==='m02_interdigit_'+x.function.toLowerCase()
        || (x.height===9 && x.function==='DFF_SET' && x.master==='m02_dual_inversion_dff_set'))
      && x.subckt===x.master && [1,2].some(n=>x.id==='ibex_'+String(x.function).toLowerCase()+'_'+x.height+'t_interdigit_'+n+'_'+routedPhase
        && JSON.stringify(declaredAccess)===JSON.stringify([[n,routedPhase]]));
    const interdigitLatch=v3 && x.generationSource==='retained-layout' && charCategory==='transparent-latch'
      && x.function==='LATCH_N' && x.master==='m02_interdigit_latch_n' && x.subckt===x.master
      && [1,2].some(n=>x.id==='ibex_latch_n_'+x.height+'t_interdigit_'+n+'_'+routedPhase
        && JSON.stringify(declaredAccess)===JSON.stringify([[n,routedPhase]]));
    const dualAccess=v3 && ((x.height===9 && dualFunction) || interdigitNand || derivedInverter || pairBuffer || interdigitTie || interdigitDff || interdigitLatch || folded7tAccess || folded7tTie || folded7tStorage)
      && JSON.stringify(declaredAccess)===JSON.stringify([[2,routedPhase]]);
    const widthVariantBuffer = x.function==='BUF' && x.master==='research_buf_2inv_v1_placement_replay'
      && [1,2].some(count => x.id === `ibex_buffer_9t_interdigit_${count}_${routedPhase}_w084`
        && JSON.stringify(declaredAccess) === JSON.stringify([[count,routedPhase]]));
    const interdigit = interdigitTie || interdigitDff || interdigitLatch || v3 && x.generationSource==='retained-layout' && charCategory==='combinational'
      && ((x.height===9 && widthVariantBuffer) || interdigitNand || derivedInverter || pairBuffer)
      && x.subckt===x.master && ['[[1,0]]','[[1,1]]','[[2,0]]','[[2,1]]'].includes(JSON.stringify(declaredAccess));
    const routedAccess=v3 && x.generationSource==='retained-layout' && (interdigit || dualAccess || JSON.stringify(declaredAccess)==='[[1,1]]');
    if(!hasKeys(x,required,optionalKeys) || (!v3 && x.charCategory!=='combinational') || !['id','function'].every(k=>typeof x[k]==='string' && /^[A-Za-z_][A-Za-z0-9_-]{0,63}$/.test(x[k] as string)) || !['master','subckt'].every(k=>typeof x[k]==='string' && /^[A-Za-z_][A-Za-z0-9_$]*$/.test(x[k] as string)) || ['inverter','nand2','unsupported'].includes(String(x.id)) || ![7,9].includes(x.height as number) || (!x.controls || typeof x.controls!=='object' || Array.isArray(x.controls) || Object.keys(x.controls).sort().join(',')!==CONTROL_KEYS[0] || JSON.stringify((x.controls as Record<string,unknown>).arrangements)!==JSON.stringify([interdigit?'interdigit':'fold']) || (!withAccess && !routedAccess && JSON.stringify(declaredAccess)!=='[[1,0]]')) || cells.has(x.id as string))throw new Error('Unsupported cell catalog entry');
    const height=x.height as 7|9,functionName=x.function as string;
    if(charCategory==='combinational'){
      if (v3 && x.generationSource === 'retained-layout') {
        if (!isReference(x.config)) throw new Error('Missing retained combinational config');
        const cfg = await loadAcgRetainedLayoutConfig(x.config,podmanPath);
        if (cfg.cell.charCategory !== charCategory || cfg.cell.master !== x.master || cfg.cell.subckt !== x.subckt || cfg.cell.height !== height)
          throw new Error('Retained combinational cell differs from catalog');
        const bridge = JSON.parse((await verifiedFile(cfg.charRuntime.bridgeTemplate)).toString());
        const cell = bridge.scanLibcharConfig.cells[0];
        const tables: Record<string,number[]> = {INV:[1,0], BUF:[0,1], NAND2:[1,1,1,0]};
        const table = tables[functionName];
        const pins = [...cell.inputs,cell.output,cell.power,cell.ground];
        if (!table || !pins.every(isPin) || new Set(pins).size !== pins.length || 2 ** cell.inputs.length !== table.length
            || Object.keys(cell.truthTable).length !== table.length
            || !table.every((v,i) => cell.truthTable[i.toString(2).padStart(cell.inputs.length,'0')] === v))
          throw new Error('Retained combinational truth table differs from requested function');
        await verifyRoutedAccess(cfg,routedAccess,[...cell.inputs,cell.output],dualAccess?2:1,routedPhase);
        if (interdigit && derivedInverter) {
          await verifyNandDerivedInverter(cfg,dualAccess?2:1,routedPhase);
        } else if (pairBuffer) {
          await verifyInverterPairBuffer(cfg,dualAccess?2:1,routedPhase);
        } else if (interdigit) {
          const profile = JSON.parse((await verifiedFile(cfg.nativeProfile)).toString());
          const routed = JSON.parse((await verifiedFile(profile.routedAccess)).toString());
          if (!isReference(routed.arrangementReadback)) throw Error('Missing interdigit layout readback');
          const pads = JSON.parse((await verifiedFile(routed.arrangementReadback)).toString());
          if (interdigitNand && height===7) {
            const lef = JSON.parse((await verifiedFile(cfg.cell.lefEvidence)).toString());
            if (lef.siteHeightNm!==2100 || lef.compositeBoundary?.sizeDbu?.[1]!==8400
                || lef.compositeBoundary?.sourceGdsSha256!==cfg.cell.gds.sha256)
              throw Error('7T interdigit NAND2 row height or GDS differs from LEF evidence');
          }
          if (widthVariantBuffer) {
            await verifyWidthVariantBuffer(routed.arrangementReadback,routed.alternativeSource,cfg.cell);
          } else if (pads.gdsSha256!==cfg.cell.gds.sha256 || pads.pvSha256!==cfg.cell.pv.sha256 || pads.lvs!==true
              || JSON.stringify(pads.orders)!=='["ABAB","AABBAABB"]' || JSON.stringify(pads.markerCounts)!=='[0,0]'
              || ['A','B','Y'].some(pin=>JSON.stringify(pads.centersNm?.[pin])!==JSON.stringify(dualAccess?routed.coveredCentersNm[pin]:routed.landings[pin].localNm)))
            throw Error('Interdigit arrangement differs from routed geometry');
        }
        cells.set(x.id as string,{id:x.id as string,master:cfg.cell.master,subckt:cfg.cell.subckt,function:functionName,height,
          ref:x.config,charCategory,generationSource:'retained-layout',retainedLayout:cfg,...(interdigit?{arrangement:'interdigit' as const}:{}),...(routedAccess?{accessCombinations:[[dualAccess?2:1,routedPhase]] as [number,number][]}:{})});
        continue;
      }
      if(x.generationSource!==undefined)throw new Error('Unsupported cell catalog entry');
      const config=await loadAcgDiagnosticConfig(x.config as Reference,podmanPath);
      await loadCombinationalSources(config,x,height,withAccess);
      let accessCombinations:[number,number][]|undefined;
      if(withAccess){
        const generation=config.generation;
        const identity={profile:'sky130-legacy',cellName:'sky130_inverter',imageDigest:config.imageDigest,
          variables:{cell_height_tracks:height,pin_access_count:1,pin_offset_phase:0},
          sourceHashes:{nativeAccessSource:generation.nativeAccessSource!.sha256}} as unknown as AcgCellgenIdentity;
        const profile=parseNativeAccessProfile(await verifiedFile(generation.nativeAccessProfile!,65536),identity);
        if(!Array.isArray(declaredAccess) || !declaredAccess.length || new Set(declaredAccess.map(v=>JSON.stringify(v))).size!==declaredAccess.length
            || declaredAccess.some(pair=>!profile.allowed.some(v=>JSON.stringify(pair)===JSON.stringify(v))))
          throw new Error('Catalog access controls differ from native profile');
        accessCombinations=declaredAccess as [number,number][];
      }
      cells.set(x.id as string,{id:x.id as string,master:x.master as string,subckt:x.subckt as string,function:functionName,height,ref:x.config as Reference,config,charCategory,...(accessCombinations?{accessCombinations}:{})});
      continue;
    }
    const category=CELL_CLASS[functionName];
    if(category!==charCategory || !isGenerationSource(x.generationSource))throw new Error('Unsupported cell catalog entry');
    if(x.derivative!==undefined && (x.generationSource!=='retained-derivative' || x.config===null))throw new Error('Source derivative binding requires a retained-derivative catalog entry with a bound configuration');
    const {semantics,pins}=validateCharSemantics(charCategory,functionName,x.charSemantics);
    if(x.generationSource==='native-mr' || x.generationSource==='native-derivative'){
      const configRef=x.config;
      if(!isReference(configRef))throw new Error('Invalid cell catalog entry config reference');
      const config=await loadAcgDiagnosticConfig(configRef,podmanPath);
      await loadNativeNonCombinationalSources(config,x,height,charCategory,semantics,pins);
      let derivativeBinding:CatalogCell['derivativeBinding'];
      if(x.generationSource==='native-derivative'){
        if(!config.derivative)throw new Error('Native derivative catalog entry requires a bound derivative configuration');
        derivativeBinding=await loadDerivativeBinding(config.derivative);
      }else if(config.derivative)throw new Error('Native MR catalog entry must not bind a derivative configuration');
      cells.set(x.id as string,{id:x.id as string,master:x.master as string,subckt:x.subckt as string,function:functionName,height,ref:configRef,config,charCategory,charSemantics:semantics as CatalogCellSemantics,generationSource:x.generationSource,...(derivativeBinding?{derivativeBinding}:{})});
      continue;
    }
    if(x.config===null){
      if(x.generationSource!=='retained-input' || typeof x.sourceAbsenceReason!=='string' || !x.sourceAbsenceReason.trim())throw new Error('Invalid retained catalog entry');
      cells.set(x.id as string,{id:x.id as string,master:x.master as string,subckt:x.subckt as string,function:functionName,height,ref,charCategory,charSemantics:semantics as CatalogCellSemantics,generationSource:x.generationSource,sourceAbsenceReason:x.sourceAbsenceReason as string});
      continue;
    }
    const retainedRef=x.config;
    if(!isReference(retainedRef))throw new Error('Invalid retained catalog entry');
    const retainedSchema=JSON.parse((await verifiedFile(retainedRef)).toString('utf8')) as {schemaVersion?:unknown};
    if(retainedSchema.schemaVersion==='acg.retained-layout-config.v1'){
      if(x.generationSource!=='retained-layout')throw new Error('Declared retained-layout runtime configuration requires generationSource retained-layout');
      const layoutConfig=await loadAcgRetainedLayoutConfig(retainedRef,podmanPath);
      if(layoutConfig.cell.master!==(x.master as string) || layoutConfig.cell.subckt!==(x.subckt as string) || layoutConfig.cell.height!==height || layoutConfig.cell.charCategory!==charCategory)throw new Error('Retained layout runtime configuration cell differs');
      const producerKey=PRODUCER_RUNTIME_KEY[charCategory];
      const layoutProducer=producerKey?layoutConfig.charRuntime[producerKey as 'staticChar'|'latchProducer'|'sequentialProducer']:undefined;
      if(!layoutProducer || (semantics as {producer?:{sha256?:string}}).producer?.sha256!==layoutProducer.sha256)throw new Error('Retained layout characterization producer binding differs');
      if(charCategory==='static-tie' && routedAccess)verifyStaticTieBridge(await verifiedFile(layoutConfig.charRuntime.bridgeTemplate),semantics);
      const signalPins=Object.keys(pins).filter(pin=>pins[pin]==='INPUT' || pins[pin]==='OUTPUT');
      await verifyRoutedAccess(layoutConfig,routedAccess,signalPins,dualAccess?2:1,routedPhase);
      if(interdigitDff || interdigitLatch) {
        const proof=JSON.parse((await verifiedFile(layoutConfig.provenance)).toString());
        const source=interdigitLatch?proof.sampledLatch:proof.sampledTrigger;
        await verifySampledSequentialSource(source,layoutConfig.cell,functionName,dualAccess?2:1,routedPhase);
        const bridge=JSON.parse((await verifiedFile(layoutConfig.charRuntime.bridgeTemplate)).toString());
        const origin=JSON.parse((await verifiedFile(source)).toString());
        const schematic=JSON.parse((await verifiedFile(origin.schematic)).toString());
        if (bridge.sourceProvenance?.point!==schematic.point || bridge.sourceProvenance?.thresholdVariant?.platformManifest?.sha256!==schematic.modelManifest.sha256
            || bridge.sourceProvenance?.routedAccess?.sha256!==origin.access.sha256 || (interdigitLatch?bridge.cellName!==schematic.master:bridge.function!==functionName))
          throw Error('Sampled trigger measurements belong to another point or contact layout');
      }
      if(interdigitTie) await verifyInterdigitConstant(layoutConfig,functionName.slice(3),dualAccess?2:1,routedPhase);
      let measuredThresholds:number[]|undefined;
      if(routedAccess && (charCategory==='sequential' || charCategory==='transparent-latch')){
        const bridge=JSON.parse((await verifiedFile(layoutConfig.charRuntime.bridgeTemplate)).toString());
        measuredThresholds=Object.keys(layoutConfig.charRuntime.coordinateTemplates??{}).map(Number);
        if(!bridge.sourceProvenance?.thresholdVariant)measuredThresholds.push(1);
      }
      cells.set(x.id as string,{id:x.id as string,master:x.master as string,subckt:x.subckt as string,function:functionName,height,ref:retainedRef,charCategory,charSemantics:semantics as CatalogCellSemantics,generationSource:x.generationSource,retainedLayout:layoutConfig,...((interdigitTie || interdigitDff || interdigitLatch)?{arrangement:'interdigit' as const}:{}),...(measuredThresholds?{measuredThresholds}:{}),...(routedAccess?{accessCombinations:[[dualAccess?2:1,routedPhase]] as [number,number][]}:{})});
      continue;
    }
    if(routedAccess)throw new Error('Routed access requires a verified retained layout configuration');
    const kept=await loadAcgRetainedCellConfig(retainedRef,{master:x.master as string,subckt:x.subckt as string,height,function:functionName,charCategory,charSemantics:semantics});
    if(x.generationSource==='retained-layout' && !kept.config.layoutGeneration)throw new Error('retained-layout catalog entry requires a bound declared layout generation producer');
    if(x.generationSource!=='retained-layout' && kept.config.layoutGeneration)throw new Error('Declared layout generation binding requires generationSource retained-layout');
    let derivative:CatalogSourceDerivative|undefined;
    if(x.derivative!==undefined){
      derivative=await loadSourceDerivativeBinding(x.derivative);
      const requestBytes=await verifiedFile(derivative.request,64*1024);
      const requestCells=(JSON.parse(requestBytes.toString('utf8')) as {cells:Array<{name:string;netlist:Reference}>}).cells;
      const requestCell=requestCells.find(cell=>cell.name===kept.config.cell.master);
      if(!requestCell || requestCell.netlist.sha256!==kept.config.cell.netlist.sha256)throw new Error('Source derivative request does not match the retained cell netlist');
    }
    cells.set(x.id as string,{id:x.id as string,master:x.master as string,subckt:x.subckt as string,function:functionName,height,ref:retainedRef,charCategory,charSemantics:semantics as CatalogCellSemantics,generationSource:x.generationSource,retained:kept,...(derivative?{derivative}:{})});
  }
  return {catalogSha256:ref.sha256,entries,...(arrangementEntry?{arrangementEntry}:{}),...(cells.size?{cells}:{})};
}

/** Server constructs the entire immutable identity; callers never supply paths or claims. */
export function experimentalIdentity(catalog:AcgExperimentalCatalog,height:7|9,scale:number,cellName:'sky130_inverter'|'sky130_fd_sc_hd__nand2_2'='sky130_inverter',arrangement:'fold'|'interdigit'='fold',count:1|2=1,phase:0|1=0):AcgCellgenIdentity {
 const entry=cellName==='sky130_inverter'?catalog.entries.get(height):height===9?catalog.arrangementEntry:undefined;if(!entry || !validNfetVth0Scale(scale))throw new Error('Unsupported experimental setting');
 const cfg=entry.config;
 if(cellName==='sky130_inverter' && arrangement!=='fold')throw new Error('Unsupported arrangement');
 if((count!==1 || phase!==0) && (cellName!=='sky130_inverter' || !catalog.entries.get(height)?.accessCombinations?.some(v=>v[0]===count && v[1]===phase)))throw new Error('Unsupported native access combination');
 return nativeGenerationIdentity(cfg,height,scale,cellName,arrangement,count,phase);
}

function nativeGenerationIdentity(cfg:DiagnosticConfig,height:7|9,scale:number,cellName:'sky130_inverter'|'sky130_fd_sc_hd__nand2_2',arrangement:'fold'|'interdigit',count:1|2,phase:0|1):AcgCellgenIdentity {
 const {assets,generation}=cfg;
 return {profile:'sky130-legacy',cellName,variables:{cell_height_tracks:height,pin_access_count:count,pin_offset_phase:phase,tx_arrangement:arrangement,vth0Scale:scale},controls:{cell_height_tracks:'unavailable',pin_access_count:cellName==='sky130_inverter' && generation.nativeAccessProfile?'supported':'unavailable',pin_offset_phase:cellName==='sky130_inverter' && generation.nativeAccessProfile?'supported':'unavailable',tx_arrangement:cellName==='sky130_inverter'?'unavailable':'supported',vth0Scale:'unavailable'},imageDigest:cfg.imageDigest,nativeProfileSha256:cfg.nativeProfile.sha256,sourceHashes:{pdkInventory:cfg.pdkInventory.sha256,pvDriver:assets.pvDriver.sha256,pvTopCheck:assets.pvTopCheck.sha256,pvFeolDeck:assets.pvFeolDeck.sha256,lefWriter:assets.lefWriter.sha256,lefLayerMap:assets.lefLayerMap.sha256,lefProfile:assets.lefProfile.sha256,modelSourceInventory:assets.modelInventory.sha256,modelVariantWriter:assets.modelVariant.sha256,generationConfig:generation.config.sha256,generationRules:generation.rules.sha256,netlist:generation.netlist.sha256,...(generation.nativeAccessProfile && generation.nativeAccessSource?{nativeAccessProfile:generation.nativeAccessProfile.sha256,nativeAccessSource:generation.nativeAccessSource.sha256}:{}),...(cellName!=='sky130_inverter'?{arrangementBase:generation.arrangementBase!.sha256}:{})}};
}

/** Generation provenance of a catalog cell; v1/v2 and v3 combinational cells behave as native-MR. */
export function catalogCellGenerationSource(catalog:AcgExperimentalCatalog,id:string):CatalogGenerationSource { const entry=catalog.cells?.get(id);
 if(!entry)throw Error('Unknown catalog cell');
 return entry.generationSource??'native-mr';
}

/** Bound source-derivative generation producer of a catalog cell, or null when none is declared. */
export function catalogCellDerivative(catalog:AcgExperimentalCatalog,id:string):CatalogSourceDerivative|null {
 const entry=catalog.cells?.get(id);
 if(!entry)throw Error('Unknown catalog cell');
 return entry.derivative??null;
}

/** Native-derivative generation binding of a catalog cell, or null when the cell is not derivative-sourced. */
export function catalogCellDerivativeBinding(catalog:AcgExperimentalCatalog,id:string):{binding:DerivativeBinding;parsed:ParsedDerivativeRequest}|null {
 const entry=catalog.cells?.get(id);
 if(!entry)throw Error('Unknown catalog cell');
 return entry.derivativeBinding??null;
}

/** Select an administrator-frozen catalog cell; no user-provided paths or controls. */
export function supportsCatalogGeometry(entry:CatalogCell,height:7|9,arrangement:'fold'|'interdigit',count:1|2,phase:0|1):boolean {
 return entry.height===height && arrangement===(entry.arrangement??'fold') && (entry.accessCombinations
   ? entry.accessCombinations.some(([n,p])=>n===count && p===phase) : count===1 && phase===0);
}

export function catalogCellIdentity(catalog:AcgExperimentalCatalog,id:string,height:7|9,scale:number,arrangement:'fold'|'interdigit',count:1|2,phase:0|1):{entry:CatalogCell;identity:AcgCellgenIdentity & {retained?:true;generationSource?:CatalogGenerationSource}} {
 const entry=catalog.cells?.get(id);if(!entry || !supportsCatalogGeometry(entry,height,arrangement,count,phase) || !validNfetVth0Scale(scale))throw Error('Unsupported catalog cell setting');
 if(entry.measuredThresholds && !entry.measuredThresholds.includes(scale))throw Error('Missing measured characterization request for threshold scale '+scale);
 if (![.95,1,1.05].includes(scale) && (entry.charCategory==='sequential' || entry.charCategory==='transparent-latch') && !entry.retainedLayout?.charRuntime.coordinateTemplates?.[String(scale)]) throw Error('Missing measured characterization request for threshold scale '+scale);
 const variables={cell_height_tracks:height,pin_access_count:count,pin_offset_phase:phase,tx_arrangement:arrangement,vth0Scale:scale},controls={cell_height_tracks:'unavailable',pin_access_count:'unavailable',pin_offset_phase:'unavailable',tx_arrangement:'unavailable',vth0Scale:'unavailable'} as const;
 if(entry.retainedLayout){
  /** Declared retained-layout diagnostic identity: real toolchain/asset bindings plus declared generation sources. */
  const cfg=entry.retainedLayout;
  return {entry,identity:{profile:'sky130-legacy',cellName:cfg.cell.master,variables,controls:{...controls},imageDigest:cfg.imageDigest,nativeProfileSha256:cfg.nativeProfile.sha256,sourceHashes:{pdkInventory:cfg.pdkInventory.sha256,pvDriver:cfg.assets.pvDriver.sha256,pvTopCheck:cfg.assets.pvTopCheck.sha256,pvFeolDeck:cfg.assets.pvFeolDeck.sha256,lefWriter:cfg.assets.lefWriter.sha256,lefLayerMap:cfg.assets.lefLayerMap.sha256,lefProfile:cfg.assets.lefProfile.sha256,...(cfg.assets.pvParallelLvsDeck?{pvParallelLvsDeck:cfg.assets.pvParallelLvsDeck.sha256}:{}),...(cfg.assets.lefCompositeBoundary?{lefCompositeBoundary:cfg.assets.lefCompositeBoundary.sha256}:{}),modelSourceInventory:cfg.assets.modelInventory.sha256,modelVariantWriter:cfg.assets.modelVariant.sha256,generationRules:cfg.layoutGeneration.request.sha256,netlist:cfg.cell.netlist.sha256,gds:cfg.cell.gds.sha256,lef:cfg.cell.lef.sha256,lefEvidence:cfg.cell.lefEvidence.sha256,pv:cfg.cell.pv.sha256,pex:cfg.cell.pex.sha256,extractionEvidence:cfg.cell.extractionEvidence.sha256,...(cfg.cell.liberty?{liberty:cfg.cell.liberty.sha256}:{}),retainedLayoutProducer:cfg.layoutGeneration.producer.sha256,retainedLayoutRequest:cfg.layoutGeneration.request.sha256}}};
 }
 if(entry.retained){
  /** Retained content-addressed identity; not a native MR profile. */
  const configSha256=entry.retained.ref.sha256;
  return {entry,identity:{profile:'sky130-legacy',cellName:entry.subckt,variables,controls:{...controls},imageDigest:configSha256,nativeProfileSha256:configSha256,sourceHashes:{...entry.retained.sourceHashes},retained:true,generationSource:entry.generationSource}};
 }
 if(!entry.config)throw Error('Retained input has no bound configuration');
 const cfg=entry.config,{assets,generation}=cfg;
 if(entry.accessCombinations)return {entry,identity:nativeGenerationIdentity(cfg,height,scale,'sky130_inverter',arrangement,count,phase)};
 const derivative=entry.derivativeBinding;
 return {entry,identity:{profile:'sky130-legacy',cellName:entry.subckt,variables,controls:{...controls},imageDigest:cfg.imageDigest,nativeProfileSha256:cfg.nativeProfile.sha256,sourceHashes:{pdkInventory:cfg.pdkInventory.sha256,pvDriver:assets.pvDriver.sha256,pvTopCheck:assets.pvTopCheck.sha256,pvFeolDeck:assets.pvFeolDeck.sha256,lefWriter:assets.lefWriter.sha256,lefLayerMap:assets.lefLayerMap.sha256,lefProfile:assets.lefProfile.sha256,modelSourceInventory:assets.modelInventory.sha256,modelVariantWriter:assets.modelVariant.sha256,generationConfig:generation.config.sha256,generationRules:generation.rules.sha256,netlist:generation.netlist.sha256,...(derivative?{derivativeProducer:derivative.binding.producer.sha256,derivativeRequest:derivative.binding.request.sha256,parentGds:derivative.parsed.parent.gds.sha256,parentNetlist:derivative.parsed.parent.source.sha256,parentLef:derivative.parsed.parent.lef.sha256,layerMapSource:derivative.parsed.layerMapSource.sha256}:{})}}};
}
