import path from 'node:path';
import { createHash } from 'node:crypto';
import { readBoundedPreviewFile } from '../dtco/previewRoutes.ts';
import type {AcgCellInteraction,AcgCellInteractionCatalog,AcgCellInteractionMetric} from '../../../shared/contracts/acgCellInteraction.ts';
export interface InteractionRef {path:string;sha256:string}
export interface InteractionEntry {id:string;allowedOwnerIds:string[];receipt:InteractionRef}
const check=(x:unknown):void=>{if(!x)throw new Error('Cell interaction evidence unavailable');};
const hash=(s:string|Buffer)=>createHash('sha256').update(s).digest('hex');
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
const units:Record<string,'s'|'J'|'F'|'W'>={cell_fall:'s',cell_rise:'s',fall_transition:'s',rise_transition:'s',fall_power:'J',rise_power:'J',fall_capacitance:'F',rise_capacitance:'F',leakage:'W'};
export const pointRelativeDifference=(a:number,b:number)=>Math.max(Math.abs(a),Math.abs(b))===0?0:Math.abs(a-b)/Math.max(Math.abs(a),Math.abs(b));
export const independentRelativeDifference=(a:number,b:number)=>b===0?(a===0?0:Infinity):Math.abs(a-b)/Math.abs(b);
/** Recompute from the native result snapshots, never from claimed interaction PASS flags. */
export function interactionMetrics(points:any[]):{metrics:AcgCellInteractionMetric[];max:number;maxIndependent:number} {
  check(points.length===8);
  const identities=new Set<string>();let max=0,maxIndependent=0;
  for(const p of points){check(/^(7|9)t-vth-(095|105)$/.test(p.id)&&[0,1].includes(p.repeat));const identity=p.id+':'+p.repeat;check(!identities.has(identity));identities.add(identity);}
  const keys=Object.keys(points[0].direct).sort();check(keys.length===10);
  const names=new Set<string>();
  const metrics=keys.map(key=>{
    const [cell,state,metric,slew,load]=JSON.parse(key);const unit=units[metric];
    check(cell==='sky130_inverter_placement_replay'&&unit);
    check(metric==='leakage'?same(Object.keys(state),['state'])&&['0','1'].includes(state.state)&&slew===null&&load===null:slew===1.2e-11&&load===8.716644520785195e-15&&state.input==='A'&&(metric.includes('capacitance')?same(Object.keys(state),['input']):same(Object.keys(state).sort(),['fixed','input'])&&same(state.fixed,{})));
    names.add(metric+':'+(state.state??'A'));
    const values=points.map(p=>{check(same(Object.keys(p.direct).sort(),keys)&&same(Object.keys(p.independent).sort(),keys));const a=p.direct[key],b=p.independent[key];check(Number.isFinite(a)&&Number.isFinite(b));const delta=pointRelativeDifference(a,b);const independentDelta=independentRelativeDifference(a,b);check(delta<=.05&&independentDelta<=.05);maxIndependent=Math.max(maxIndependent,independentDelta);max=Math.max(max,delta);return {height:Number(p.id[0]) as 7|9,nfetVth0Scale:(p.id.endsWith('095')?.95:1.05) as .95|1.05,repeat:p.repeat as 0|1,direct:a,independent:b};});
    const at=(repeat:number,height:number,vth:number,field:'direct'|'independent')=>values.find(x=>x.repeat===repeat&&x.height===height&&x.nfetVth0Scale===vth)![field];
    const contrasts=([0,1] as const).map(repeat=>{const contrast=(field:'direct'|'independent')=>(at(repeat,9,1.05,field)-at(repeat,9,.95,field))-(at(repeat,7,1.05,field)-at(repeat,7,.95,field));const direct=contrast('direct'),independent=contrast('independent');return {repeat,direct,independent,relativeDisagreement:pointRelativeDifference(direct,independent),oppositeSigns:direct*independent<0};});
    const exactRepeat=values.filter(x=>x.repeat===0).every(x=>{const y=values.find(y=>y.repeat===1&&y.height===x.height&&y.nfetVth0Scale===x.nfetVth0Scale)!;return x.direct===y.direct&&x.independent===y.independent;});check(exactRepeat);
    return {metric,state:state.state??'A → Y',unit,points:values,contrasts,exactRepeat};
  });check(names.size===10);return {metrics,max,maxIndependent};
}
export async function verifiedCellInteraction(entry:InteractionEntry):Promise<{view:AcgCellInteraction;files:Record<string,InteractionRef>}> {
  check(/^[a-z0-9][a-z0-9-]{0,79}$/.test(entry.id)&&Array.isArray(entry.allowedOwnerIds)&&entry.allowedOwnerIds.length>0&&entry.allowedOwnerIds.every(x=>typeof x==='string'&&x.length>0));
  const seen=new Map<string,InteractionRef>();
  const read=async(ref:InteractionRef,json=true):Promise<any>=>{check(ref&&path.isAbsolute(ref.path)&&/^[a-f0-9]{64}$/.test(ref.sha256));const key=ref.path+':'+ref.sha256;const bytes=await readBoundedPreviewFile(ref.path,16*1024*1024,undefined,ref.sha256);seen.set(key,ref);return json?JSON.parse(bytes.toString('utf8')):bytes;};
  const receipt=await read(entry.receipt);check(receipt.schemaVersion==='acg.matched-height-vth-cross.receipt.v2'&&receipt.status==='eight_fresh_points_accepted'&&same(receipt.remainingOwnedProcessGroupMembers,[]));
  const summary=await read(receipt.summary);await read(receipt.report,false);await read(receipt.artifactManifest);
  check(summary.schemaVersion==='acg.matched-height-vth-cross.replicated.v2'&&summary.points?.length===8);
  const points:any[]=[];let conditions:any;
  const layouts=new Map<string,InteractionRef>();
  const heightSources=new Map<string,string>(), modelSources=new Map<string,string>();
  for(const p of summary.points){
    check(p.accepted===true&&p.status==='passed'&&p.exitCode===0);
    const request=await read(p.request),result=await read(p.result);check(result.schemaVersion==='acg.char-bridge-result.v1'&&result.accepted===true&&result.code==='PASS');
    const a=result.artifacts,c=JSON.parse(a.characterizationConditionsCanonicalJson);check(hash(a.characterizationConditionsCanonicalJson)===a.conditionsSha256&&a.conditionsSha256===p.conditionsSha256);
    check(c.supplyVolts===1.8&&c.temperatureC===25&&same(c.slewSeconds,[1.2e-11])&&same(c.loadFarads,[8.716644520785195e-15])&&c.modelSection==='tt'&&same(c.thresholds,{delayPercent:50,slewLowerPercent:20,slewUpperPercent:80})&&same(c.directMeasurementExport,{method:'native-meas-stdout',precision:17,version:2}));
    const cfg=request.scanLibcharConfig;check(request.requiredExtractionScope==='parasitic-rc'&&a.extractionScope==='parasitic-rc'&&a.parasiticsIncluded===true&&same(request.gds,a.gds)&&same(request.extractedNetlist,a.extractedNetlist)&&same(cfg.slewSeconds,c.slewSeconds)&&same(cfg.loadFarads,c.loadFarads)&&cfg.modelEntry.sha256===c.modelEntrySha256&&same(cfg.models.map((r:InteractionRef)=>r.sha256).sort(),c.models));
    const extraction=await read(request.extractionEvidence);check(extraction.schemaVersion==='acg.extracted-spice.v1'&&extraction.status==='PASS'&&extraction.engine==='KPEX analytical 2.5D distributed RC'&&extraction.gdsSha256===request.gds.sha256&&extraction.extractedNetlistSha256===request.extractedNetlist.sha256&&same(extraction.ports,['A','Y','VDD','VSS']));
    const height=p.id[0],scale=p.id.slice(-3),shapeIdentity=JSON.stringify([request.gds,request.extractedNetlist,cfg.lef]),modelIdentity=JSON.stringify(cfg.models);
    layouts.set(height,request.gds);
    if(heightSources.has(height))check(heightSources.get(height)===shapeIdentity);else heightSources.set(height,shapeIdentity);
    if(modelSources.has(scale))check(modelSources.get(scale)===modelIdentity);else modelSources.set(scale,modelIdentity);
    for(const ref of [request.gds,request.extractedNetlist,cfg.lef,cfg.modelEntry,...cfg.models,cfg.ngspiceStartup])await read(ref,false);
    // Source snapshots underlying the two numeric exports are authenticated too.
    for(const role of ['directPathLiberty','scanLibcharLiberty','scanLibcharManifest'])await read(a[role],false);
    const common={...c};delete common.modelEntrySha256;delete common.models;conditions??=common;check(same(common,conditions));
    const direct=result.kpi_snapshot.directMetrics,independent=result.kpi_snapshot.libcharxMetrics;
    check(Object.keys(direct).every(k=>direct[k]===p.perPointValues.direct[k]&&independent[k]===p.perPointValues.libcharx[k]));points.push({id:p.id,repeat:p.repeat,direct,independent});
  }
  check(heightSources.size===2&&new Set(heightSources.values()).size===2&&modelSources.size===2&&new Set(modelSources.values()).size===2);
  const computed=interactionMetrics(points);check(computed.max===receipt.maxPerPointSymmetricDifference);
  // A final byte fence prevents a changed earlier source from surviving later awaits.
  for(const ref of seen.values())await readBoundedPreviewFile(ref.path,16*1024*1024,undefined,ref.sha256);
  const base='/api/acg-cellgen/cell-interactions/'+entry.id+'/artifacts/';
  const files:Record<string,InteractionRef>={receipt:entry.receipt,summary:receipt.summary,report:receipt.report,'gds-7t':layouts.get('7')!,'gds-9t':layouts.get('9')!};
  return {files,view:{id:entry.id,title:'Inverter vth0 × cell height',scope:'single-inverter-analytical-distributed-rc',receiptSha256:entry.receipt.sha256,supplyVolts:1.8,temperatureC:25,inputSlewSeconds:1.2e-11,outputLoadFarads:8.716644520785195e-15,pointComparisons:80,maxPointRelativeDifference:computed.max,maxPointIndependentRelativeDifference:computed.maxIndependent,layouts:([7,9] as const).map(height=>({height,sha256:layouts.get(String(height))!.sha256,downloadUrl:base+'gds-'+height+'t',previewUrl:'/api/acg-cellgen/cell-interactions/'+entry.id+'/layouts/'+height+'/preview'})),metrics:computed.metrics,repeatStatus:'exact-numerical-repeat',interactionValidation:'unresolved',wholeChipInteraction:'pending',notice:'Single inverter with analytical distributed RC: 7T/9T × nominal NFET vth0 scales 0.95/1.05, two exact numerical repeats. Point agreement does not validate small interaction contrasts. Energy, capacitance and tiny slew contrasts remain unresolved; no statistical significance, physical uncertainty or Ibex PPA claim.',artifacts:(['receipt','summary','report'] as const).map(role=>({role,sha256:files[role].sha256,downloadUrl:base+role}))}};
}
async function configured():Promise<InteractionEntry[]> {
  const filename=process.env.EDA_ACG_CELL_INTERACTIONS_PATH,digest=process.env.EDA_ACG_CELL_INTERACTIONS_SHA256;if(!filename||!digest)return [];
  check(path.isAbsolute(filename)&&/^[a-f0-9]{64}$/.test(digest));const c=JSON.parse((await readBoundedPreviewFile(filename,256*1024,undefined,digest)).toString('utf8'));check(c.schemaVersion==='acg.cell-interaction.catalog.v1'&&Array.isArray(c.entries)&&c.entries.length<=4&&new Set(c.entries.map((x:InteractionEntry)=>x.id)).size===c.entries.length);return c.entries;
}
export async function cellInteractions(ownerId:string):Promise<AcgCellInteractionCatalog>{try{const entries=[];const initial=await configured();for(const e of initial)if(e.allowedOwnerIds?.includes(ownerId))entries.push((await verifiedCellInteraction(e)).view);check(same(initial,await configured()));return {available:entries.length>0,entries};}catch{return {available:false,entries:[],reason:'Cell interaction evidence unavailable or unverified.'};}}
export async function cellInteractionFile(ownerId:string,id:string,role:string):Promise<Buffer>{const entry=(await configured()).find(x=>x.id===id&&x.allowedOwnerIds?.includes(ownerId));check(entry&&['receipt','summary','report','gds-7t','gds-9t'].includes(role));const verified=await verifiedCellInteraction(entry!);check(same(entry,(await configured()).find(x=>x.id===id&&x.allowedOwnerIds?.includes(ownerId))));const ref=verified.files[role]!;return readBoundedPreviewFile(ref.path,16*1024*1024,undefined,ref.sha256);}
