import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import fs from 'node:fs/promises';
import type { AcgCharacterizationSummary, AcgCharacterizationMetric, AcgCharacterizationConditions } from '../../../shared/contracts/acgCellgen.ts';
import type { ArtifactRecordV1 } from '../../../shared/contracts/v1.ts';
import type { StorageService } from '../../app/storage/storage.ts';

const units:Record<string,AcgCharacterizationMetric['unit']>={cell_rise:'s',cell_fall:'s',rise_transition:'s',fall_transition:'s',rise_capacitance:'F',fall_capacitance:'F',leakage:'W',rise_power:'J',fall_power:'J'};
const isNumber=(v:unknown):v is number=>typeof v==='number' && Number.isFinite(v);
const name=(v:unknown):v is string=>typeof v==='string' && /^[A-Za-z_][A-Za-z0-9_$]*$/.test(v);
function parseConditions(report:any):AcgCharacterizationConditions|undefined {
 const raw=report.artifacts?.characterizationConditionsCanonicalJson,hash=report.artifacts?.conditionsSha256;
 if(typeof raw!=='string' || typeof hash!=='string' || !/^[a-f0-9]{64}$/.test(hash) || createHash('sha256').update(raw).digest('hex')!==hash)return;
 let c:any;try{c=JSON.parse(raw);}catch{return;}
 if(!c || typeof c!=='object' || !Array.isArray(c.cells) || !c.cells.length || !c.cells.every((cell:unknown)=>!!cell && typeof cell==='object' && name((cell as {name:unknown}).name)) || new Set(c.cells.map((cell:{name:string})=>cell.name)).size!==c.cells.length || !Array.isArray(c.models) || !c.models.length || !c.models.every((h:unknown)=>typeof h==='string' && /^[a-f0-9]{64}$/.test(h)) || new Set(c.models).size!==c.models.length || !(c.spiceScale===null || c.spiceScale===undefined || c.spiceScale==='1u') || !/^[a-f0-9]{64}$/.test(c.modelEntrySha256) || typeof c.modelSection!=='string' || !/^[A-Za-z0-9_.-]{1,80}$/.test(c.modelSection) || !isNumber(c.supplyVolts) || c.supplyVolts<=0 || !isNumber(c.temperatureC))return;
 if(!Array.isArray(c.slewSeconds) || !c.slewSeconds.length || !c.slewSeconds.every((v:unknown)=>isNumber(v) && v>0) || !Array.isArray(c.loadFarads) || !c.loadFarads.length || !c.loadFarads.every((v:unknown)=>isNumber(v) && v>0))return;
 const optional=(v:unknown):number|null|undefined=>v===undefined?null:isNumber(v) && v>0?v:undefined;
 const pre=optional(c.powerPretransitionSeconds),window=optional(c.powerWindowSeconds),fine=optional(c.powerTimeStepSeconds),plateau=optional(c.powerPlateauTimeStepSeconds);
 if([pre,window,fine,plateau].includes(undefined))return;
 const positiveInteger=(v:unknown)=>Number.isSafeInteger(v) && (v as number)>0;
 if(c.powerReplicaBatchSize!==undefined && !positiveInteger(c.powerReplicaBatchSize))return;
 if(c.ngspiceThreads!==undefined && !positiveInteger(c.ngspiceThreads))return;
 if(c.ngspiceStartupSha256!==undefined && (typeof c.ngspiceStartupSha256!=='string' || !/^[a-f0-9]{64}$/.test(c.ngspiceStartupSha256)))return;
 const t=c.thresholds;if(t!==undefined && (!t || typeof t!=='object' || ![t.delayPercent,t.slewLowerPercent,t.slewUpperPercent].every((v:unknown)=>isNumber(v) && v>=0 && v<=100)))return;
 return {conditionsSha256:hash,modelEntrySha256:c.modelEntrySha256,modelSha256:[...c.models].sort(),modelSection:c.modelSection,spiceScale:c.spiceScale??null,supplyVolts:c.supplyVolts,temperatureC:c.temperatureC,slewSeconds:c.slewSeconds,loadFarads:c.loadFarads,powerPretransitionSeconds:pre!,powerWindowSeconds:window!,powerTimeStepSeconds:fine!,powerPlateauTimeStepSeconds:plateau!,powerReplicaBatchSize:c.powerReplicaBatchSize??null,ngspiceStartupSha256:c.ngspiceStartupSha256??null,ngspiceThreads:c.ngspiceThreads??null,thresholds:t?{delayPercent:t.delayPercent,slewLowerPercent:t.slewLowerPercent,slewUpperPercent:t.slewUpperPercent}:null};
}
function parseMetrics(keys:string[],direct:Record<string,number>,libcharx:Record<string,number>,conditions:AcgCharacterizationConditions,cellNames:Set<string>):AcgCharacterizationMetric[]|undefined {
 const out:AcgCharacterizationMetric[]=[],seen=new Set<string>();
 for(const raw of keys){
  let k:any;try{k=JSON.parse(raw);}catch{return;}
  if(!Array.isArray(k) || k.length!==5 || !name(k[0]) || !cellNames.has(k[0]) || !k[1] || typeof k[1]!=='object' || Array.isArray(k[1]) || typeof k[2]!=='string' || !Object.hasOwn(units,k[2]))return;
  const arc=k[1],isLeak=k[2]==='leakage',input=arc.input??null,state=arc.state??null,rawFixed=arc.fixed??{};
  if(Object.keys(arc).some(x=>!['input','fixed','state'].includes(x)) || !rawFixed || typeof rawFixed!=='object' || Array.isArray(rawFixed) || Object.keys(rawFixed).some(x=>!name(x) || ![0,1].includes(rawFixed[x])))return;
  if(isLeak ? (input!==null || typeof state!=='string' || !/^[01]+$/.test(state) || k[3]!==null || k[4]!==null || Object.keys(rawFixed).length>0) : (!name(input) || state!==null || !isNumber(k[3]) || !conditions.slewSeconds.includes(k[3]) || !isNumber(k[4]) || !conditions.loadFarads.includes(k[4])))return;
  const fixed=Object.fromEntries(Object.keys(rawFixed).sort().map(x=>[x,rawFixed[x]])) as Record<string,0|1>;
  const key=JSON.stringify([input,fixed,state,k[2],k[3],k[4]]);if(seen.has(key))return;seen.add(key);
  out.push({key,cellName:k[0],metric:k[2],unit:units[k[2]],direct:direct[raw],libcharx:libcharx[raw],input,fixed,state,slewSeconds:k[3],loadFarads:k[4]});
 }
 return out.sort((a,b)=>a.key.localeCompare(b.key));
}

/** Redacted projection of retained evidence; never promotes diagnostic agreement to qualification. */
export function projectCharacterization(report: any, extraction: any): AcgCharacterizationSummary | undefined {
  if (report?.schemaVersion !== 'acg.char-bridge-result.v1' || report.accepted !== true || report.code !== 'PASS') return;
  const k = report.kpi_snapshot, d = k?.diagnosis, a = k?.directMetrics, b = k?.libcharxMetrics;
  if (!a || !b || !Array.isArray(d?.issues) || d.issues.length || !Array.isArray(d?.mismatches) || d.mismatches.length) return;
  const keys = Object.keys(a);
  if (!keys.length || keys.length !== Object.keys(b).length || d.metricCount !== keys.length || !Array.isArray(d.comparedMetrics) || new Set(d.comparedMetrics).size !== keys.length || keys.some(key => !d.comparedMetrics.includes(key) || !Number.isFinite(a[key]) || !Number.isFinite(b[key]))) return;
  const maxRelativeDifference = Math.max(...keys.map(key => Math.max(Math.abs(a[key]), Math.abs(b[key])) === 0 ? 0 : Math.abs(a[key] - b[key]) / Math.max(Math.abs(a[key]), Math.abs(b[key]))));
  if (d.limit !== 0.05 || maxRelativeDifference > d.limit) return;
  if (report.artifacts?.extractionScope !== 'parasitic-rc' || report.artifacts?.parasiticsIncluded !== true || extraction?.schemaVersion !== 'acg.extracted-spice.v1' || extraction.status !== 'PASS' || extraction.extractionScope !== 'parasitic-rc' || extraction.parasiticsIncluded !== true) return;
  const { resistors, capacitors } = extraction.summary ?? {};
  if (![resistors, capacitors].every(n => Number.isSafeInteger(n) && n > 0)) return;
  const conditions=parseConditions(report);if(!conditions)return;const cells=JSON.parse(report.artifacts.characterizationConditionsCanonicalJson).cells as Array<{name:string}>;const metrics=parseMetrics(keys,a,b,conditions,new Set(cells.map(cell=>cell.name)));if(!metrics)return;
  return { metricCount: keys.length, maxRelativeDifference, relativeDifferenceLimit: 0.05, resistorCount: resistors, capacitorCount: capacitors, metrics, conditions };
}

/** Fixed allocation and handle-based checks prevent tampered files from growing readFile buffers. */
export async function readProjectionArtifact(storage: StorageService, artifact: ArtifactRecordV1): Promise<Buffer> {
  if (!Number.isSafeInteger(artifact.sizeBytes) || artifact.sizeBytes < 0 || artifact.sizeBytes > 2_000_000) throw Error('Evidence exceeds projection limit');
  const handle = await fs.open(await storage.resolveExisting(artifact.relativePath), constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const stat = await handle.stat();
    if (!stat.isFile() || stat.size !== artifact.sizeBytes) throw Error('Evidence size changed');
    const bytes = Buffer.alloc(artifact.sizeBytes);
    let offset = 0;
    while (offset < bytes.length) {
      const { bytesRead } = await handle.read(bytes, offset, bytes.length - offset, offset);
      if (!bytesRead) throw Error('Evidence truncated');
      offset += bytesRead;
    }
    const overflow = await handle.read(Buffer.alloc(1), 0, 1, offset);
    if (overflow.bytesRead || (await handle.stat()).size !== artifact.sizeBytes || createHash('sha256').update(bytes).digest('hex') !== artifact.sha256) throw Error('Evidence changed');
    return bytes;
  } finally { await handle.close(); }
}

export async function readCharacterizationSummary(storage: StorageService, artifacts: ArtifactRecordV1[]): Promise<AcgCharacterizationSummary | undefined> {
  try {
    const find = (role: string) => { const found = artifacts.filter(a => a.role === role); if (found.length !== 1) throw Error('Ambiguous evidence'); return found[0]; };
    const reportArtifact = find('characterization'), extractionArtifact = find('extractionEvidence'), netlist = find('extractedNetlist');
    const read = (artifact: ArtifactRecordV1) => readProjectionArtifact(storage, artifact);
    const reportBytes = await read(reportArtifact), extractionBytes = await read(extractionArtifact);
    await read(netlist);
    const report = JSON.parse(reportBytes.toString()), extraction = JSON.parse(extractionBytes.toString());
    if (report.artifacts?.extractionEvidence?.sha256 !== extractionArtifact.sha256 || report.artifacts?.extractedNetlist?.sha256 !== netlist.sha256 || extraction.extractedNetlistSha256 !== netlist.sha256) return;
    return projectCharacterization(report, extraction);
  } catch { return; }
}
