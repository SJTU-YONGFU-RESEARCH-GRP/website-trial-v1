import { createHash } from "node:crypto";
import type { Repositories } from "../../app/db/repositories.ts";
import { RESULT_TABLES } from "../../app/db/repositories.ts";
import { isScanScorePolicyMetadata, sameScanScorePolicy, calibratedWns } from "./scanScorePolicy.ts";
import { ScanRepository, scanModuleFor, type ScanStage } from "./scanRepository.ts";

type Row = Record<string, unknown>;
type Metrics = { schemaVersion?: unknown; wnsNs?: unknown; powerW?: unknown; areaUm2?: unknown; l1Score?: unknown; l3Score?: unknown; IdriveA?: unknown; CggF?: unknown; scorePolicy?: unknown; worstCellDelayNs?: unknown; characterizationIdentitySha256?: unknown };
export interface ScanReadArtifact { role: string; href: string; sha256: string; previewUrl?: string }
export interface ScanReadStage { kind: string; status: string; errorCode?: string }
export interface ScanReadRun {
 id: string; widthUm: number; lengthUm: number; seed: number; status: string;
 wallClockSeconds?: number; measured?: { wns?: number; power?: number; area?: number };
 physicalMode?: "geometry-matched" | "fixed-official-layout-recharacterization"; l1Score?: number; l3Score?: number; scoreEvidence?: { idriveA?: number; cggF?: number; worstCellDelayNs?: number; characterizationIdentitySha256?: string; l1Policy: unknown; l3Policy: unknown }; artifacts: ScanReadArtifact[]; stages: ScanReadStage[];
}
export interface ScanReadModel { id: string; status: string; runs: ScanReadRun[] }
const obj = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

/** Read a batch without exposing its execution snapshot, absolute paths or raw errors. */
export function buildScanReadModel(repositories: Repositories, batchId: string, requestingOwnerId: string, isAdmin = false): ScanReadModel {
 const scans = new ScanRepository(repositories.database);
 const batch = scans.get(batchId);
 if (!batch || (!isAdmin && batch.owner_id !== requestingOwnerId)) throw new Error("Scan not found");
 const owner = String(batch.owner_id), stages = scans.stages(batchId);
 let snapshot: Record<string,unknown> = {};
 try { const text=String(batch.snapshot_json); const parsed=JSON.parse(text); if (createHash("sha256").update(text).digest("hex")===batch.snapshot_hash && obj(parsed)) snapshot=parsed; } catch { /* no trusted scores */ }
 const hashes=obj(snapshot.inputHashes) ? snapshot.inputHashes : {};
 const policyHashes=Object.entries(hashes).filter(([k])=>/^asset:\d+:other$/.test(k)).map(([,v])=>v);
 const bound=(stage: ScanStage | undefined) => {
  if (!stage?.jobId) return false;
  const job=repositories.jobs.get(stage.jobId), scan=job?.parameters?.scan;
  return typeof hashes.executionManifest==="string" && /^[a-f0-9]{64}$/.test(hashes.executionManifest) && obj(scan) && scan.lockDigest===hashes.executionManifest && JSON.stringify(scan.lock)===JSON.stringify(snapshot.lock);
 };
 const checked = new Map<string, { artifacts: ScanReadArtifact[]; metrics?: Metrics; provenance?: Record<string,unknown> }>();
 function evidence(stage: ScanStage): { artifacts: ScanReadArtifact[]; metrics?: Metrics; provenance?: Record<string,unknown> } {
  const cached=checked.get(stage.id); if (cached) return cached;
  const value: { artifacts: ScanReadArtifact[]; metrics?: Metrics; provenance?: Record<string,unknown> } = { artifacts: [] };
  checked.set(stage.id,value);
  if (stage.status !== "succeeded" || !stage.jobId || stage.kind === "benchmark-gate") return value;
  const moduleId=scanModuleFor[stage.kind];
  const job=repositories.database.sqlite.prepare("SELECT id, owner_id, module_id, status, result_id FROM jobs WHERE id=?").get(stage.jobId) as Row | undefined;
  if (!job || job.owner_id!==owner || job.module_id!==moduleId || job.status!=="succeeded" || typeof job.result_id!=="string") return value;
  const recordRow=repositories.database.sqlite.prepare(`SELECT record_json FROM ${RESULT_TABLES[moduleId]} WHERE id=? AND owner_id=? AND lifecycle!='deleted'`).get(job.result_id,owner) as Row | undefined;
  if (!recordRow) return value;
  let record: unknown;
  try { record=JSON.parse(String(recordRow.record_json)); } catch { return value; }
  if (!obj(record) || !obj(record.provenance) || record.provenance.origin!=="computed" || record.provenance.jobId!==stage.jobId || !Array.isArray(record.artifactIds)) return value;
  if (obj(record.data) && obj(record.data.provenance)) value.provenance=record.data.provenance;
  const data=obj(record.data) && obj(record.data.scanMetrics) ? record.data.scanMetrics as Metrics : undefined;
  if (data?.schemaVersion==="dtco.scan.metrics.v1") value.metrics=data;
  if (!Array.isArray(stage.artifacts)) return value;
  const ids = new Set<string>();
  for (const ref of stage.artifacts) {
   if (!ref || typeof ref.artifactId!=="string" || ids.has(ref.artifactId) || !record.artifactIds.includes(ref.artifactId)) continue;
   const a=repositories.artifacts.get(ref.artifactId);
   if (!a || a.ownerId!==owner || a.jobId!==stage.jobId || a.moduleId!==moduleId || a.resultId!==job.result_id || ref.sourceJobId!==stage.jobId || ref.resultId!==job.result_id || a.relativePath!==ref.relativePath || a.sha256!==ref.sha256 || a.sizeBytes!==ref.sizeBytes || !/^[a-f0-9]{64}$/.test(a.sha256)) continue;
   ids.add(a.id);
   const href=`/api/artifacts/${encodeURIComponent(a.id)}/download`;
   value.artifacts.push({role: `${stage.kind} · ${a.role}`,href,sha256:a.sha256,...(a.mediaType.toLowerCase()==="image/png" ? {previewUrl:href} : {})});
  }
  return value;
 }
 const runs: ScanReadRun[]=scans.runs(batchId).map(row=>{
  const relevant=stages.filter(s=>s.pointIndex===Number(row.point_index) && (s.runId===null || s.runId===row.id));
  const ordered=(['S1','S2','benchmark-gate','S3','S4'] as const).map(kind=>relevant.find(s=>s.kind===kind && (kind==='S4' ? s.runId===row.id : s.runId===null)));
  const statuses=ordered.map(s=>s?.status ?? 'pending');
  const status=statuses.every(s=>s==='succeeded') ? 'succeeded' : (['failed','interrupted','cancelled','running','preparing','queued'].find(s=>statuses.includes(s)) ?? 'pending');
  const first=ordered[0], last=ordered[4];
  const run: ScanReadRun={id:String(row.id),widthUm:Number(row.width_um),lengthUm:Number(row.length_um),seed:Number(row.seed),status,artifacts:[],stages:ordered.map((s,i)=>{
   const result: ScanReadStage={kind:['S1','S2','benchmark-gate','S3','S4'][i]!,status:s?.status ?? 'pending'};
   if (obj(s?.error) && typeof s.error.code==='string' && /^[A-Z][A-Z0-9_]{0,79}$/.test(s.error.code)) result.errorCode = s.error.code === 'SCAN_JOB_TERMINATED' && obj(s.error.error) && s.error.error.code === 'DRC_LVS_FAIL' ? 'DRC_LVS_FAIL' : s.error.code;
   return result;
  })};
  for (const s of ordered) if (s) run.artifacts.push(...evidence(s).artifacts);
  if (status==='succeeded' && first?.startedAt && last?.finishedAt) {
   const start=Date.parse(first.startedAt), end=Date.parse(last.finishedAt);
   if (Number.isFinite(start) && Number.isFinite(end) && end>=start) run.wallClockSeconds=(end-start)/1000;
  }
  const l3=last ? evidence(last).metrics : undefined;
  const cellStage=ordered[3], cellMetrics=cellStage ? evidence(cellStage).metrics : undefined;
  if (isScanScorePolicyMetadata(cellMetrics?.scorePolicy) && cellMetrics.scorePolicy.l1Formula === "calibrated-cell-delay-wns-v1" && sameScanScorePolicy(l3?.scorePolicy,cellMetrics.scorePolicy) && [cellMetrics.scorePolicy.sha256,cellMetrics.scorePolicy.baselineAssetSha256,cellMetrics.scorePolicy.referenceAssetSha256].every(x=>policyHashes.includes(x)) && bound(cellStage) && bound(last) && finite(cellMetrics.worstCellDelayNs) && cellMetrics.worstCellDelayNs>0 && cellMetrics.characterizationIdentitySha256===cellMetrics.scorePolicy.characterizationIdentitySha256 && finite(cellMetrics.l1Score) && cellMetrics.l1Score===calibratedWns(cellMetrics.scorePolicy,cellMetrics.worstCellDelayNs) && finite(l3?.wnsNs) && finite(l3.l3Score) && l3.l3Score===l3.wnsNs) {
   run.l1Score=cellMetrics.l1Score; run.l3Score=l3.l3Score;
   run.scoreEvidence={worstCellDelayNs:cellMetrics.worstCellDelayNs,characterizationIdentitySha256:cellMetrics.characterizationIdentitySha256,l1Policy:cellMetrics.scorePolicy,l3Policy:l3.scorePolicy};
  }
  const s3=ordered[3] ? evidence(ordered[3]).provenance : undefined, s4=last ? evidence(last).provenance : undefined;
  if (s3 && s4 && bound(ordered[3]) && bound(last) && (s3.physicalMode === "geometry-matched" || s3.physicalMode === "fixed-official-layout-recharacterization") && s4.physicalMode === s3.physicalMode && s3.physicalProvenanceSha256 === s4.physicalProvenanceSha256 && policyHashes.includes(s3.physicalProvenanceSha256) && s3.s2NetlistSha256 === s4.s2NetlistSha256 && (s3.physicalMode !== "fixed-official-layout-recharacterization" || (typeof s3.referenceNetlistSha256 === "string" && s3.referenceNetlistSha256 === s4.referenceNetlistSha256 && Object.entries(hashes).some(([k,v])=>/^asset:\d+:teaching-cells$/.test(k) && v===s3.referenceNetlistSha256)))) run.physicalMode=s3.physicalMode;
  if (l3) {
   const measured: NonNullable<ScanReadRun['measured']>={};
   if (finite(l3.wnsNs)) measured.wns=l3.wnsNs;
   if (finite(l3.powerW)) measured.power=l3.powerW;
   if (finite(l3.areaUm2)) measured.area=l3.areaUm2;
   if (Object.keys(measured).length) run.measured=measured;
  }
  return run;
 });
 return { id:batchId,status:String(batch.status),runs };
}
