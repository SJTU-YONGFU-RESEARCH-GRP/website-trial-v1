import type { JobPlanV1, PlannedStepV1 } from '../../../shared/contracts/v1.ts';
import type { AcgCellgenIdentity } from '../../../shared/contracts/acgCellgen.ts';
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { verifiedFile, type ContainerStorage } from './diagnosticConfig.ts';

/** Exact host-side binding for one retained source-derivative generation producer. */
export type DerivativeBinding = {
  producer:{path:string;sha256:string};
  request:{path:string;sha256:string};
  /** relative workspace input name (under `input/`) -> real host file bound byte-for-byte. */
  files:Record<string,{path:string;sha256:string}>;
};
type Ref={path:string;sha256:string};
export type ParsedDerivativeRequest = {
  requestSha256:string;
  requestedMaster:string;
  cells:Array<{name:string;output:'HI'|'LO';function:'0'|'1';gateSupply:'VDD'|'VSS';netlist:Ref;bridgeBoxNm:number[]}>;
  parent:{gds:Ref;source:Ref;lef:Ref};
  layerMapSource:Ref;lefWriter:Ref;
  /** container path (/work/input/...) -> bound relative input name */
  inputs:Array<{containerPath:string;relativePath:string;ref:Ref}>;
};
const sha=(b:Buffer|string)=>createHash('sha256').update(b).digest('hex');
const isObject=(v:unknown):v is Record<string,unknown>=>!!v && typeof v==='object' && !Array.isArray(v);
const isRef=(v:unknown):v is Ref=>isObject(v) && Object.keys(v).sort().join(',')==='path,sha256' && typeof v.path==='string' && typeof v.sha256==='string' && /^[a-f0-9]{64}$/.test(v.sha256);
const REQUEST_KEYS='bridgeLayer,cells,derivedLayerMap,frame,layerMapSource,lefWriter,mode,parent,schemaVersion';
const CONTAINER_PREFIX='/work/input/';
const shaRegex=/^[a-f0-9]{64}$/;

async function readBound(ref:Ref,label:string,maxBytes=64*1024*1024):Promise<Buffer>{
  const bytes=await verifiedFile(ref,maxBytes);
  if(sha(bytes)!==ref.sha256)throw new Error('Bound derivative file changed: '+label);
  return bytes;
}

/**
 * Validate a declared source-derivative generation producer and its bound inputs.
 *
 * The request is authored with container paths (`/work/input/<relative>`); every referenced file must
 * also be bound host-side with the identical sha256 so the server can materialise it as a frozen job
 * input. The catalog/identity binds `producer` and `request` hashes; this loader binds the input bytes.
 */
export async function loadDerivativeBinding(value:unknown):Promise<{binding:DerivativeBinding;parsed:ParsedDerivativeRequest}>{
  if(!isObject(value) || Object.keys(value).sort().join(',')!=='files,producer,request')throw new Error('Invalid derivative binding');
  const producer=value.producer,request=value.request,files=value.files;
  if(!isRef(producer) || !isRef(request) || !isObject(files) || !Object.keys(files).length || Object.keys(files).length>16)throw new Error('Invalid derivative binding references');
  if(!producer.path.endsWith('/scripts/acg_cellgen/source_derivative.py'))throw new Error('Derivative producer is not the installed producer');
  await readBound(producer,'producer');
  const requestBytes=await readBound(request,'request',1024*1024);
  const raw:unknown=JSON.parse(requestBytes.toString('utf8'));
  if(!isObject(raw) || Object.keys(raw).sort().join(',')!==REQUEST_KEYS || raw.schemaVersion!=='acg.source-derivative.v1' || raw.mode!=='parent-gate-bridge')throw new Error('Invalid derivative request');
  const inputs:Array<{containerPath:string;relativePath:string;ref:Ref}>=[];
  const bind=(containerPath:unknown,ref:unknown,label:string)=>{
    if(!isRef(ref) || typeof containerPath!=='string' || !containerPath.startsWith(CONTAINER_PREFIX))throw new Error('Invalid derivative request reference: '+label);
    const relativePath=containerPath.slice(CONTAINER_PREFIX.length);
    if(!relativePath || relativePath.split('/').some(part=>!part || part==='.' || part==='..') || relativePath.startsWith('/'))throw new Error('Unsafe derivative input path: '+label);
    const bound=files[relativePath];
    if(!isRef(bound) || bound.sha256!==ref.sha256)throw new Error('Derivative request reference is not bound identically: '+label);
    inputs.push({containerPath,relativePath,ref:bound});
  };
  const parent=raw.parent;
  if(!isObject(parent) || Object.keys(parent).sort().join(',')!=='gds,lef,source')throw new Error('Invalid derivative parent');
  const parentGds=parent.gds,parentSource=parent.source,parentLef=parent.lef;
  if(!isRef(parentGds) || !isRef(parentSource) || !isRef(parentLef))throw new Error('Invalid derivative parent references');
  bind(parentGds.path,parentGds,'parent.gds');
  bind(parentSource.path,parentSource,'parent.source');
  bind(parentLef.path,parentLef,'parent.lef');
  const layerMapSource=raw.layerMapSource,lefWriter=raw.lefWriter as Ref;
  if(!isRef(layerMapSource) || !isRef(raw.lefWriter))throw new Error('Invalid derivative tool references');
  bind(layerMapSource.path,layerMapSource,'layerMapSource');
  bind(lefWriter.path,lefWriter,'lefWriter');
  const frame=raw.frame;
  if(!isObject(frame) || Object.keys(frame).sort().join(',')!=='dbuUm,nominalSizeNm,rowCount,siteHeightNm,siteWidthNm' || frame.dbuUm!==0.00025 || frame.siteWidthNm!==30 || frame.siteHeightNm!==2700 || frame.rowCount!==1 || JSON.stringify(frame.nominalSizeNm)!=='[9390,2700]')throw new Error('Invalid derivative frame');
  if(JSON.stringify(raw.bridgeLayer)!=='[68,20]')throw new Error('Invalid derivative bridge layer');
  const layerMap=raw.derivedLayerMap;
  if(!isObject(layerMap) || Object.keys(layerMap).sort().join(',')!=='name,schemaVersion,scope' || layerMap.schemaVersion!=='acg.lef.layer-map.v3' || typeof layerMap.name!=='string' || !layerMap.name.trim() || typeof layerMap.scope!=='string' || !layerMap.scope.trim())throw new Error('Invalid derivative layer map');
  const rawCells=raw.cells;
  if(!Array.isArray(rawCells) || rawCells.length!==2)throw new Error('Invalid derivative cells');
  const cells:ParsedDerivativeRequest['cells']=[];
  for(const cell of rawCells){
    if(!isObject(cell) || Object.keys(cell).sort().join(',')!=='bridgeBoxNm,function,gateSupply,name,netlist,output')throw new Error('Invalid derivative cell');
    const name=cell.name,output=cell.output,fn=cell.function,supply=cell.gateSupply,box=cell.bridgeBoxNm;
    if(typeof name!=='string' || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(name) || (output!=='HI' && output!=='LO') || (fn!=='0' && fn!=='1') || (supply!=='VDD' && supply!=='VSS'))throw new Error('Invalid derivative cell identity');
    if(fn!==(output==='HI'?'1':'0') || !((output==='HI' && supply==='VSS') || (output==='LO' && supply==='VDD')))throw new Error('Derivative cell function/polarity differs');
    if(!Array.isArray(box) || box.length!==4 || box.some(v=>!Number.isSafeInteger(v)) || box[0]>=box[2] || box[1]>=box[3])throw new Error('Invalid derivative bridge box');
    if(!isRef(cell.netlist))throw new Error('Invalid derivative cell netlist');
    bind(cell.netlist.path,cell.netlist,'cell netlist '+name);
    cells.push({name,output,function:fn,gateSupply:supply,netlist:cell.netlist,bridgeBoxNm:box});
  }
  if(new Set(cells.map(c=>c.output)).size!==2 || new Set(cells.map(c=>c.name)).size!==2)throw new Error('Invalid derivative output coverage');
  const fileNames=new Set<string>();
  for(const entry of inputs){const ref=files[entry.relativePath];if(!isRef(ref) || !shaRegex.test(ref.sha256))throw new Error('Invalid derivative input binding');if(fileNames.has(entry.relativePath))continue;fileNames.add(entry.relativePath);await readBound(ref,entry.relativePath);}
  const byRel=new Map(inputs.map(i=>[i.relativePath,i]));
  if(!byRel.has('parent/candidate.gds'))throw new Error('Derivative binding lacks the retained parent GDS');
  return {binding:{producer,request,files:files as DerivativeBinding['files']},parsed:{requestSha256:request.sha256,requestedMaster:cells[0]!.name,cells,parent:{gds:parentGds,source:parentSource,lef:parentLef},layerMapSource,lefWriter,inputs}};
}

/** Prepared workspace inputs: every bound file, the producer and the immutable request. */
export async function buildDerivativeGenerationInputs(binding:DerivativeBinding):Promise<Array<{relativePath:string;role:string;content:Buffer;sha256:string}>>{
  const requestBytes=await readBound(binding.request,'request',1024*1024);
  const producerBytes=await readBound(binding.producer,'producer',16*1024*1024);
  const requestName='derivative/request.json', producerName=PRODUCER_INPUT;
  const inputs:Array<{relativePath:string;role:string;content:Buffer;sha256:string}>=[];const seen=new Set<string>([requestName,producerName]);
  for(const [relativePath,ref] of Object.entries(binding.files)){
    if(seen.has(relativePath))continue;seen.add(relativePath);
    inputs.push({relativePath,role:'acg-derivative-input',content:await readBound(ref,relativePath),sha256:ref.sha256});
  }
  inputs.push({relativePath:producerName,role:'acg-derivative-producer',content:producerBytes,sha256:binding.producer.sha256});
  inputs.push({relativePath:requestName,role:'acg-derivative-request',content:requestBytes,sha256:binding.request.sha256});
  return inputs.sort((a,b)=>a.relativePath.localeCompare(b.relativePath));
}

const PRODUCER_INPUT='derivative/source_derivative.py';

export interface DerivativePlanRequest {
  identity:AcgCellgenIdentity;
  binding:DerivativeBinding;
  parsed:ParsedDerivativeRequest;
  workspace:string;
  containerStorage:ContainerStorage;
  imageId:string;
  toolConfigurationId:string;
  timeoutSeconds:number;
}

/**
 * Build the single frozen native step that runs the source-derivative producer inside the pinned
 * research image with the job workspace mounted at /work. Generation here is a declared derivative,
 * never a native MR synthesis: the stage records `nativeGeneration:false`.
 */
export function buildDerivativeGenerationPlan(input:DerivativePlanRequest):JobPlanV1{
  const {identity,parsed,workspace,containerStorage,imageId,toolConfigurationId,timeoutSeconds}=input;
  const cell=parsed.cells.find(c=>c.name===identity.cellName);
  if(!cell)throw new Error('Derivative request lacks the workflow cell');
  if(!Number.isInteger(timeoutSeconds) || timeoutSeconds<60 || timeoutSeconds>1800)throw new Error('Invalid derivative stage timeout');
  const argv=['--root',containerStorage.graphRoot,'--runroot',containerStorage.runRoot,'run','--rm','--read-only','--network=none','--cgroups=disabled','--userns=keep-id','--user',`${process.getuid?.() ?? -1}:${process.getgid?.() ?? -1}`,'--tmpfs','/tmp:rw,mode=1777','--env','HOME=/tmp','--env','OMP_NUM_THREADS=1','--env','ACG_DERIVATIVE_INPUT=/work/input/derivative/request.json','--env','ACG_DERIVATIVE_OUTPUT=/work/output/derived','--volume',`${workspace}:/work:rw`,'--entrypoint','/usr/bin/klayout',`sha256:${imageId}`,'-b','-r',`/work/input/${PRODUCER_INPUT}`];
  if(!argv.every(value=>typeof value==='string' && !value.includes('\n')))throw new Error('Invalid derivative argv');
  const step:PlannedStepV1={id:'generate','name':'Derive source-bound cell layout','description':'Declared source-bound layout derivative; nativeGeneration=false','required':true,weight:1,inputRoles:[],outputRoles:[],process:{toolConfigurationId,executableDisplay:'/usr/bin/podman',argv,cwdRelative:'.',environmentNames:[],timeoutSeconds,expectedOutputs:['output/derived/geometry-result.json',`output/derived/${cell.name}/candidate.gds`,`output/derived/${cell.name}/candidate.lef`,`output/derived/${cell.name}/generation-evidence.json`]}};
  return {schemaVersion:'eda.job-plan.v1',capabilityVersion:'acg.cellgen.native.v1',steps:[step],sweep:null,warnings:['Research results are not foundry signoff.','Generation source is a declared derivative of a retained qualified parent layout.']};
}

export interface DerivativeGenerationOutput {
  evidence:Buffer; evidenceSha256:string;
  manifest:Buffer; manifestSha256:string;
  verification:Buffer; verificationSha256:string;
  gdsPath:string; gdsSha256:string;
  lefPath:string;
  geometryResult:Record<string,unknown>;
  cell:{name:string;output:'HI'|'LO';function:'0'|'1'};
}

/**
 * Parse and independently verify the producer output inside the finished workspace.
 * The generation-evidence file must bind this exact cell and GDS hash, and must not claim a native
 * generation, PV or simulation run.
 */
export async function parseDerivativeGenerationOutput(workspace:string,identity:AcgCellgenIdentity):Promise<DerivativeGenerationOutput>{
  if(!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(identity.cellName))throw new Error('Invalid derivative cell identity');
  const resultPath=path.join(workspace,'output/derived/geometry-result.json');
  if(await fs.realpath(resultPath)!==resultPath)throw new Error('Missing derivative geometry result');
  const resultBytes=await fs.readFile(resultPath);if(resultBytes.length>16*1024*1024)throw new Error('Derivative result too large');
  const result=JSON.parse(resultBytes.toString('utf8')) as Record<string,unknown>;
  if(result.schemaVersion!=='acg.source-derivative-result.v1' || result.status!=='GEOMETRY_PASS' || result.nativeGeneration!==false || result.nativePvRun!==false || result.nativeSimulationRun!==false)throw new Error('Derivative generation did not report an honest geometry-only pass');
  if(!Array.isArray(result.cells) || result.cells.length!==2)throw new Error('Derivative result cell inventory differs');
  const cell=(result.cells as Array<Record<string,unknown>>).find(entry=>entry.name===identity.cellName);
  if(!cell || (cell.output!=='HI' && cell.output!=='LO') || (cell.function!=='0' && cell.function!=='1'))throw new Error('Derivative result lacks the workflow cell');
  const gdsPath=path.join(workspace,'output/derived',identity.cellName,'candidate.gds');
  const lefPath=path.join(workspace,'output/derived',identity.cellName,'candidate.lef');
  const evidencePath=path.join(workspace,'output/derived',identity.cellName,'generation-evidence.json');
  for(const file of [gdsPath,lefPath,evidencePath])if(await fs.realpath(file)!==file)throw new Error('Missing derivative output file: '+path.basename(file));
  const gdsBytes=await fs.readFile(gdsPath);if(gdsBytes.length<100 || gdsBytes.readUInt32BE(0)!==0x00060002)throw new Error('Malformed derivative GDS');
  const gdsSha256=sha(gdsBytes);
  const gateSupply=cell.output==='HI'?'VSS':'VDD';
  const lefBytes=await fs.readFile(lefPath);
  if(!lefBytes.includes(Buffer.from('\n  PIN '+String(cell.output)+'\n')) || !lefBytes.includes(Buffer.from('\n  PIN '+gateSupply+'\n')) || lefBytes.includes(Buffer.from('\n  PIN A\n')) || lefBytes.includes(Buffer.from('SYMMETRY X')))throw new Error('Derivative LEF pin inventory differs');
  const evidenceBytes=await fs.readFile(evidencePath);if(evidenceBytes.length>1024*1024)throw new Error('Derivative evidence too large');
  const evidence=JSON.parse(evidenceBytes.toString('utf8')) as Record<string,unknown>;
  if(evidence.schemaVersion!=='acg.source-derivative-generation.v1' || evidence.master!==identity.cellName || evidence.nativeGeneration!==false || evidence.nativePvRun!==false || evidence.nativeSimulationRun!==false)throw new Error('Derivative generation evidence differs');
  const gds=evidence.gds as Record<string,unknown>|undefined,producer=evidence.producer as Record<string,unknown>|undefined,request=evidence.request as Record<string,unknown>|undefined;
  if(!gds || gds.sha256!==gdsSha256 || !producer || producer.sha256!==identity.sourceHashes.derivativeProducer || !request || request.sha256!==identity.sourceHashes.derivativeRequest)throw new Error('Derivative generation evidence is not bound to the frozen identity');
  const audits=evidence.audits as Record<string,unknown>|undefined;
  if(!audits || audits.exactParentPlusBridge!==true || audits.intendedAAndSupplyM1Joined!==true || audits.outputAndOppositeSupplyDisjoint!==true || audits.serializedRecordParity!==true)throw new Error('Derivative generation audit evidence differs');
  const manifestPath=path.join(workspace,'output/derived',identity.cellName,'manifest.json');
  const verificationPath=path.join(workspace,'output/derived',identity.cellName,'generation-verification.json');
  for(const file of [manifestPath,verificationPath])if(await fs.realpath(file)!==file)throw new Error('Missing derivative generation file: '+path.basename(file));
  const manifestBytes=await fs.readFile(manifestPath);if(manifestBytes.length>1024*1024)throw new Error('Derivative manifest too large');
  const manifest=JSON.parse(manifestBytes.toString('utf8')) as Record<string,unknown>;
  const provenance=manifest.provenance as Record<string,unknown>|undefined;
  if(manifest.schema_version!==1 || manifest.mode!=='routed' || manifest.technology!=='sky130' || manifest.topcell!==identity.cellName)throw new Error('Derivative routed manifest differs');
  if(!provenance || provenance.nativeGeneration!==false || provenance.producerSchema!=='acg.source-derivative.v1' || provenance.parentGdsSha256!==identity.sourceHashes.parentGds)throw new Error('Derivative manifest provenance differs');
  const verificationBytes=await fs.readFile(verificationPath);if(verificationBytes.length>1024*1024)throw new Error('Derivative verification too large');
  const verification=JSON.parse(verificationBytes.toString('utf8')) as Record<string,unknown>;
  const verificationAudits=verification.audits as Record<string,unknown>|undefined;
  if(verification.schemaVersion!=='acg.source-derivative-verification.v1' || verification.hard_gate_pass!==true || verification.mode!=='source-derivative' || verification.master!==identity.cellName || verification.nativeGeneration!==false || verification.nativePvRun!==false || verification.nativeSimulationRun!==false || verification.gdsRecordSha256!==cell['gdsRecordSha256'])throw new Error('Derivative generation verification differs');
  if(!verificationAudits || verificationAudits.exactParentPlusBridge!==true || verificationAudits.intendedAAndSupplyM1Joined!==true || verificationAudits.outputAndOppositeSupplyDisjoint!==true || verificationAudits.serializedRecordParity!==true)throw new Error('Derivative generation verification audits differ');
  return {evidence:evidenceBytes,evidenceSha256:sha(evidenceBytes),manifest:manifestBytes,manifestSha256:sha(manifestBytes),verification:verificationBytes,verificationSha256:sha(verificationBytes),gdsPath,gdsSha256,lefPath,geometryResult:result,cell:{name:String(cell.name),output:cell.output,function:cell.function}};
}

/** Artifact roles for the derivative generation stage; no native-MR generation manifest is claimed. */
export function derivativeGenerationArtifacts(identity:AcgCellgenIdentity):Array<{role:string;relativePath:string;mediaType:string;required:boolean;publish:boolean}>{
  return [
    {role:'generation',relativePath:`output/derived/${identity.cellName}/manifest.json`,mediaType:'application/json',required:true,publish:false},
    {role:'generation-verification',relativePath:`output/derived/${identity.cellName}/generation-verification.json`,mediaType:'application/json',required:true,publish:false},
    {role:'gds',relativePath:`output/derived/${identity.cellName}/candidate.gds`,mediaType:'application/octet-stream',required:true,publish:false},
  ];
}
