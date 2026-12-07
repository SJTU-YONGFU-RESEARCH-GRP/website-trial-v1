import {createHash,randomUUID} from 'node:crypto';
import {open,link,unlink,mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {candidateLibertyProjection,sameCharacterizationUnits,sameSequentialConditions} from './candidateAssembly.ts';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import type {CandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {canonical} from './pairedReports.ts';
export interface WorkflowCharacterizationAuthority {
 antennaLoad?:AcgPairFile;
 parserSources:{antennaReplay?:AcgPairFile;measuredCharacterization:AcgPairFile;bridge:AcgPairFile;scanLibchar:AcgPairFile;staticChar?:AcgPairFile;staticReplay?:AcgPairFile;officialLibrary?:AcgPairFile};
 archivedProducer?:{bridge:AcgPairFile;scanLibchar:AcgPairFile};
 processCorner:string;modelSection:string;
}
export interface CharacterizationCondition {processCorner:string;temperatureC:number;vddV:number;vssV:number;}
const hash=(v:Buffer|string)=>createHash('sha256').update(v).digest('hex');
const object=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
const installed=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../../../scripts');
export function hasUnmeasuredLatchHighPulse(comparison:{eligibleForFlow?:unknown;unmeasuredLimits?:unknown}):boolean {
 return comparison.eligibleForFlow===false && Array.isArray(comparison.unmeasuredLimits)
  && comparison.unmeasuredLimits.includes('pulse_G_high');
}

/** Compare one published cell body with the actual assembled treatment library. */
async function verifySelectedCellView(selected:AcgPairFile,published:AcgPairFile,master:string,mismatch:string,independent?:AcgPairFile):Promise<void>{
 const [library,measurement]=await Promise.all([candidateLibertyProjection(selected),candidateLibertyProjection(published)]);
 if(!sameCharacterizationUnits(library.context,measurement.context))throw Error('Selected sequential measurement units differ');
 if(!sameSequentialConditions(library.context,measurement.context))throw Error('Selected sequential measurement conditions or templates differ');
 if(!Object.hasOwn(measurement.cells,master)||library.cells[master]!==measurement.cells[master])
  throw Error(mismatch);
 if(independent){
  const second=await candidateLibertyProjection(independent);
  if(Object.keys(second.cells).length!==1||!Object.hasOwn(second.cells,master))
   throw Error('Independent sequential measurement master differs');
  if(!sameCharacterizationUnits(library.context,second.context)||!sameSequentialConditions(library.context,second.context))
   throw Error('Independent sequential measurement conditions differ');
 }
}

export async function verifyWorkflowCharacterizationAuthority(a:WorkflowCharacterizationAuthority):Promise<void>{
 if(!a||Object.keys(a).sort().join(',')!==[...(a.antennaLoad?['antennaLoad']:[]),...(a.archivedProducer?['archivedProducer']:[]),'modelSection','parserSources','processCorner'].join(',')||typeof a.processCorner!=='string'||!a.processCorner||typeof a.modelSection!=='string'||!a.modelSection||!a.parserSources||Object.keys(a.parserSources).sort().join(',')!==[...(a.antennaLoad?['antennaReplay']:[]),'bridge','measuredCharacterization','scanLibchar',...(a.parserSources.staticChar?['staticChar','staticReplay']:[]),...(a.parserSources.officialLibrary?['officialLibrary']:[])].sort().join(','))throw Error('Invalid workflow characterization authority');
 for(const [key,file] of [['measuredCharacterization','acg_cellgen/measured_characterization_v1.py'],['bridge','acg_cellgen/char_bridge.py'],['scanLibchar','dtco/scan_libchar.py']] as const){const ref=a.parserSources[key];if(ref.path!==path.join(installed,file))throw Error('Workflow characterization source is not installed');await verifiedFile(ref,16*1024*1024);}
 if(a.antennaLoad){
  const parser=a.parserSources.antennaReplay;
  if(parser?.path!==path.join(installed,'acg_cellgen/m02_bind_antenna_load.py'))throw Error('Antenna load parser is not installed');
  await verifiedFile(parser);await verifiedFile(a.antennaLoad);
 }
 if(a.archivedProducer){
  if(Object.keys(a.archivedProducer).sort().join(',')!=='bridge,scanLibchar')throw Error('Invalid archived characterization producers');
  for(const ref of Object.values(a.archivedProducer))await verifiedFile(ref,16*1024*1024);
 }
 if(a.parserSources.staticChar){
  for(const [key,name] of [['staticChar','static_char.py'],['staticReplay','m02_replay_static_ties.py']] as const){
   const ref=a.parserSources[key];
   if(ref?.path!==path.join(installed,'acg_cellgen',name))throw Error('Static characterization source is not installed');
   await verifiedFile(ref,16*1024*1024);
  }
 }
 if(a.parserSources.officialLibrary){if(a.parserSources.officialLibrary.path!==path.join(installed,'acg_cellgen/official_library_source_v1.py'))throw Error('Official library parser is not installed');await verifiedFile(a.parserSources.officialLibrary,16*1024*1024);}
}
async function publish(root:string,name:string,value:unknown,active:()=>boolean):Promise<AcgPairFile>{
 const bytes=Buffer.from(canonical(value)+'\n'),ref={path:path.join(root,name+'-'+hash(bytes)+'.json'),sha256:hash(bytes)},tmp=path.join(root,'.registry-'+randomUUID());
 try{const fd=await open(tmp,'wx',0o600);try{await fd.writeFile(bytes);await fd.sync();}finally{await fd.close();}if(!active())throw Error('Qualification fence lost');try{await link(tmp,ref.path);}catch(e){if((e as NodeJS.ErrnoException).code!=='EEXIST')throw e;}const d=await open(root,'r');try{await d.sync();}finally{await d.close();}if(!(await verifiedFile(ref)).equals(bytes))throw Error('Characterization registry differs');return ref;}finally{await unlink(tmp).catch(()=>{});}
}
/** Only call with the current server resolver's authenticated selection. This constructs authority; the admission parser still replays every scientific check. */
export async function buildCandidateCharacterizationRegistry(input:{selection:CandidateWorkflowInputs;selectedLiberty:AcgPairFile;condition:CharacterizationCondition;authority:WorkflowCharacterizationAuthority;outputRoot:string;active:()=>boolean;existingRegistry?:AcgPairFile;baselineLiberty?:AcgPairFile}):Promise<{registry:AcgPairFile;workflowInputs:AcgPairFile;capability:{kind:'workflow-measured-characterization.v1';records:string[]}|null;missingWorkflowIds:string[]}>{
 const {selection,selectedLiberty,condition,authority,outputRoot,active}=input;
 await verifyWorkflowCharacterizationAuthority(authority);await verifiedFile(selectedLiberty);
 if(condition.processCorner!==authority.processCorner||!Number.isFinite(condition.temperatureC)||!Number.isFinite(condition.vddV)||!Number.isFinite(condition.vssV)||condition.vddV<=condition.vssV)throw Error('Characterization condition authority differs');
 await mkdir(outputRoot,{recursive:true,mode:0o700});
 const retained:Array<{ref:AcgPairFile;bytes:Buffer}>=[];
 const read=async(ref:AcgPairFile)=>{const bytes=await verifiedFile(ref,64*1024*1024);retained.push({ref,bytes});return bytes;};
 await read(selectedLiberty);if(input.baselineLiberty)await read(input.baselineLiberty);
 const workflowInputs=await publish(outputRoot,'measured-workflows',selection,active),records:unknown[]=[],ids:string[]=[],missingWorkflowIds:string[]=[];let officialBaselines:unknown[]|undefined;
 if(input.existingRegistry){const previous=JSON.parse((await read(input.existingRegistry)).toString('utf8'));if(previous.schemaVersion!=='acg.platform-workflow-characterization-registry.v1'||canonical(previous.parserSources)!==canonical(authority.parserSources)||!Array.isArray(previous.records))throw Error('Existing administrator characterization registry differs');records.push(...previous.records);if(previous.officialBaselines!==undefined){if(!authority.parserSources.officialLibrary||!Array.isArray(previous.officialBaselines))throw Error('Official library authority is not configured');officialBaselines=previous.officialBaselines;}}
 // Inherit only authenticated administrator records for unchanged treatment baseline cells.
 if(input.baselineLiberty&&input.existingRegistry){
  const baseline=await candidateLibertyProjection(input.baselineLiberty),selected=await candidateLibertyProjection(selectedLiberty);
  const replaced=new Set(selection.cells.map(c=>c.masterName));
  for(const raw of [...records]){
   if(!object(raw)||canonical(raw.selectedLiberty)!==canonical(input.baselineLiberty)||canonical(raw.condition)!==canonical(condition))continue;
   const snapshot=JSON.parse((await read(raw.workflowInputs as AcgPairFile)).toString('utf8'));
   if(snapshot.schemaVersion!=='acg.candidate-workflow-inputs.v1'||!Array.isArray(snapshot.cells))throw Error('Administrator workflow snapshot differs');
   const matches=snapshot.cells.filter((c:{workflowId:string})=>c.workflowId===raw.workflowId);
   if(matches.length!==1)throw Error('Administrator workflow identity differs');
   const master=matches[0].masterName;
   if(typeof master!=='string'||replaced.has(master)||!Object.hasOwn(baseline.cells,master)||selected.cells[master]!==baseline.cells[master]||baseline.context!==selected.context)continue;
   const id='baseline-'+String(raw.id)+'-'+hash(canonical(selectedLiberty)).slice(0,16);
   records.push({...raw,id,selectedLiberty});ids.push(id);
  }
 }
 const existingIds=new Set((records as Array<{id:string}>).map(r=>r.id));if(existingIds.size!==records.length)throw Error('Duplicate administrator characterization records');
 for(const cell of selection.cells){
  const e=cell.evidence;
  if(!e.directLiberty||!e.charManifest||!e.extractedNetlist||!e.extractionEvidence||!e.modelFiles?.length){missingWorkflowIds.push(cell.workflowId);continue;}
  const report=JSON.parse((await read(e.characterization)).toString('utf8')),a=report.artifacts;
  if(cell.pairedEventPower && report.schemaVersion==='acg.dff-char-result.v1' && report.pairedViews===true && e.pathComparison && e.independentLiberty){
   const request=JSON.parse((await read(report.request)).toString('utf8'));
   const variant=JSON.parse((await read(e.modelVariant)).toString('utf8'));
   const threshold=request.sourceProvenance?.thresholdVariant;
   if(request.master!==cell.masterName||report.master!==request.master||request.function!==report.function||
      canonical(report.conditions)!==canonical(request.conditions)||request.conditions?.corner!==condition.processCorner||
      request.conditions.temperatureC!==condition.temperatureC||request.conditions.vddV!==condition.vddV||condition.vssV!==0)
    throw Error('Selected DFF measurement conditions differ from qualification');
   if(variant.schemaVersion!=='acg.sky130.nfet-vth0-variant.v1'||threshold?.platformManifest?.sha256!==e.modelVariant.sha256||
      threshold.scale!==variant.scale||Number(variant.scale)!==cell.identity.variables.vth0Scale||
      threshold.validatedBinCount!==variant.binCount||
      !Array.isArray(request.models)||!request.models.some((model:AcgPairFile)=>canonical(model)===canonical(threshold.selectedOrdinaryNfet)))
    throw Error('Selected DFF threshold model differs from qualification');
   if(request.extractedNetlist?.sha256!==e.extractedNetlist.sha256||request.extractionEvidence?.sha256!==e.extractionEvidence.sha256)
    throw Error('Selected DFF measurement extraction differs from workflow');
   await read(threshold.selectedOrdinaryNfet);
   if(report.measurement?.selectedEventPower)await verifySelectedCellView(selectedLiberty,e.directLiberty,cell.masterName,'Selected DFF event-power view differs',e.independentLiberty);
   missingWorkflowIds.push(cell.workflowId);continue;
  }
  if(report.schemaVersion==='acg.latch-char-result.v1' && report.pairedViews===true && e.pathComparison && e.independentLiberty){
   const comparison=JSON.parse((await read(e.pathComparison)).toString('utf8'));
   await verifySelectedCellView(selectedLiberty,cell.liberty,cell.masterName,'Selected latch publication differs',e.independentLiberty);
   if(!hasUnmeasuredLatchHighPulse(comparison)){
    const request=JSON.parse((await read(report.request)).toString('utf8'));
    if(!object(request.measuredHighPulse)||canonical(comparison.measuredHighPulse)!==canonical(request.measuredHighPulse)
      ||comparison.eligibleForFlow!==false||!Array.isArray(comparison.unmeasuredLimits)||comparison.unmeasuredLimits.length
      ||Object.keys(comparison.relativeDifferences??{}).length!==44)throw Error('Unexpected paired latch qualification scope');
    await read(request.measuredHighPulse);
   }
   missingWorkflowIds.push(cell.workflowId);continue;
  }
  if(report.schemaVersion!=='acg.char-bridge-result.v1'||report.accepted!==true||report.code!=='PASS'||!object(a))throw Error('Workflow characterization did not complete');
  const raw=a.characterizationConditionsCanonicalJson;if(typeof raw!=='string'||hash(raw)!==a.conditionsSha256)throw Error('Workflow characterization conditions digest differs');
  const conditions=JSON.parse(raw);
  if(conditions.modelSection!==authority.modelSection||conditions.temperatureC!==condition.temperatureC||conditions.supplyVolts!==condition.vddV-condition.vssV||!Array.isArray(conditions.models)||!conditions.models.length||!conditions.models.every((h:unknown)=>typeof h==='string')||!Array.isArray(conditions.cells)||conditions.cells.length!==1||conditions.cells[0].name!==cell.masterName)throw Error('Workflow characterization domain differs');
  const variant=JSON.parse((await read(e.modelVariant)).toString('utf8'));
  const modelHashes=e.modelFiles.map(r=>r.sha256).sort();
  if(variant.schemaVersion!=='acg.sky130.nfet-vth0-variant.v1'||!Array.isArray(variant.files)||variant.files.map((r:{sha256:string})=>r.sha256).sort().join(',')!==modelHashes.join(',')||[...conditions.models].sort().join(',')!==[...new Set(modelHashes)].sort().join(',')||!modelHashes.includes(conditions.modelEntrySha256))throw Error('Workflow characterization model closure differs');
  const kernels=[authority.parserSources,authority.archivedProducer];
  const kernel=kernels.find(pair=>pair&&pair.bridge.sha256===a.charBridgeKernelSha256&&pair.scanLibchar.sha256===a.scanLibcharScriptSha256);
  const producer=conditions.characterizationKind==='static-tie'
   ? kernel&&authority.parserSources.staticChar?.sha256===a.bridgeScriptSha256&&authority.parserSources.staticChar
      ? {bridge:authority.parserSources.staticChar,scanLibchar:kernel.scanLibchar}:undefined
   : kernels.find(pair=>pair&&pair.bridge.sha256===a.bridgeScriptSha256&&pair.scanLibchar.sha256===a.scanLibcharScriptSha256);
  if(!producer){
   if(authority.archivedProducer){missingWorkflowIds.push(cell.workflowId);continue;}
   throw Error('Workflow characterization producer differs');
  }
  for(const [key,published] of [['gds',cell.gds],['scanLibcharLiberty',cell.liberty],['directPathLiberty',e.directLiberty],['scanLibcharManifest',e.charManifest],['extractedNetlist',e.extractedNetlist],['extractionEvidence',e.extractionEvidence]] as const){const source=a[key] as AcgPairFile;if(!source||source.sha256!==published.sha256||!(await read(source)).equals(await read(published)))throw Error('Workflow characterization published copy differs');}
  for(const ref of e.modelFiles)await read(ref);
  const extraction=JSON.parse((await read(e.extractionEvidence)).toString('utf8'));
  if(extraction.schemaVersion!=='acg.extracted-spice.v1'||extraction.status!=='PASS'||extraction.extractionScope!=='parasitic-rc'||extraction.parasiticsIncluded!==true||extraction.gdsSha256!==cell.gds.sha256||extraction.extractedNetlistSha256!==e.extractedNetlist.sha256)throw Error('Workflow extraction evidence differs');
  const id='workflow-'+cell.workflowId+'-'+hash(canonical({selectedLiberty,report:e.characterization})).slice(0,16);if(existingIds.has(id))throw Error('Duplicate workflow characterization record');existingIds.add(id);ids.push(id);
  records.push({id,workflowInputs,workflowId:cell.workflowId,selectedLiberty,condition,result:e.characterization,expected:{conditions,gds:a.gds,extractedNetlist:a.extractedNetlist,producerSources:{bridge:producer.bridge,scanLibchar:producer.scanLibchar}}});
 }
 for(const {ref,bytes} of retained)if(!(await verifiedFile(ref,64*1024*1024)).equals(bytes))throw Error('Workflow characterization changed');
 await verifyWorkflowCharacterizationAuthority(authority);if(!active())throw Error('Qualification fence lost');
 const registry=await publish(outputRoot,'characterization-registry',{schemaVersion:'acg.platform-workflow-characterization-registry.v1',parserSources:authority.parserSources,workflowInputs,records,...(authority.archivedProducer?{archivedProducer:authority.archivedProducer}:{}),...(authority.antennaLoad?{antennaLoad:authority.antennaLoad}:{}),...(officialBaselines?{officialBaselines}:{})},active);
 return {registry,workflowInputs,capability:ids.length?{kind:'workflow-measured-characterization.v1',records:ids}:null,missingWorkflowIds};
}
