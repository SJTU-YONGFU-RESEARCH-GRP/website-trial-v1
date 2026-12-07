import { createHash, randomUUID } from "node:crypto";
import { validateDtcoScan } from "../../../shared/contracts/dtcoScan.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import { RESULT_TABLES } from "../../app/db/repositories.ts";
import type { ModuleId, ResultRecordV1 } from "../../../shared/contracts/v1.ts";
import type { EdaDatabase } from "../../app/db/database.ts";

type Row = Record<string, unknown>;
export type ScanStageKind = "S1" | "S2" | "benchmark-gate" | "S3" | "S4";
export type ScanArtifactRef = { artifactId: string; sourceJobId: string; resultId: string; relativePath: string; sha256: string; sizeBytes: number };
export type ScanStage = { id: string; batchId: string; pointIndex: number; runId: string | null; kind: ScanStageKind; status: string; jobId: string | null; artifacts: ScanArtifactRef[]; error: unknown; createdAt: string; startedAt: string | null; finishedAt: string | null };
const now = () => new Date().toISOString();
const digest = (s: string) => createHash("sha256").update(s).digest("hex");
const stage = (r: Row): ScanStage => ({ id: String(r.id), batchId: String(r.batch_id), pointIndex: Number(r.point_index), runId: r.run_id === null ? null : String(r.run_id), kind: r.kind as ScanStageKind, status: String(r.status), jobId: r.job_id === null ? null : String(r.job_id), artifacts: JSON.parse(String(r.artifacts_json)) as ScanArtifactRef[], error: r.error_json ? JSON.parse(String(r.error_json)) : null, createdAt: String(r.created_at), startedAt: r.started_at === null ? null : String(r.started_at), finishedAt: r.finished_at === null ? null : String(r.finished_at) });
export const scanModuleFor: Record<ScanStageKind, ModuleId> = { S1: "spice-iv-scan", S2: "cell-substitute", "benchmark-gate": "benchmark", S3: "libcharx-lite", S4: "ibex-flow" };
export class ScanValidationError extends Error {
 readonly code = 4001;
 constructor(readonly issues: { path: string; message: string }[]) { super("Invalid DTCO scan input"); }
}
/** Durable graph only. Coordinators must verify artifact file bytes before calling finish. */
export class ScanRepository {
 constructor(readonly db: EdaDatabase) {}
 reserve(ownerId: string, requestId: string, lock: unknown, request: unknown, inputHashes: Record<string, string>): { id: string; snapshotHash: string } {
  const validation = validateDtcoScan(lock, request);
  if (!validation.ok) throw new ScanValidationError(validation.error.issues);
  if (!ownerId || !requestId || requestId.length > 200 || !inputHashes || typeof inputHashes !== "object" || Array.isArray(inputHashes) || !Object.keys(inputHashes).length || Object.entries(inputHashes).some(([name, hash]) => !name || typeof hash !== "string" || !/^[a-f0-9]{64}$/.test(hash))) throw new ScanValidationError([{ path: "inputHashes", message: "owner, request ID and named SHA-256 input hashes are required" }]);
  const sortedHashes = Object.fromEntries(Object.entries(inputHashes).sort(([a], [b]) => a.localeCompare(b)));
  const snapshot = JSON.stringify({ ...validation.value, inputHashes: sortedHashes }); const snapshotHash = digest(snapshot);
  return this.db.transaction(() => {
   const old = this.db.sqlite.prepare("SELECT id,snapshot_hash FROM dtco_scan_batches WHERE owner_id=? AND request_id=?").get(ownerId, requestId) as Row | undefined;
   if (old) { if (old.snapshot_hash !== snapshotHash) throw new Error("Scan request ID reused with a different snapshot"); return { id: String(old.id), snapshotHash }; }
   const id = randomUUID(), at = now();
   this.db.sqlite.prepare("INSERT INTO dtco_scan_batches(id,owner_id,request_id,snapshot_json,snapshot_hash,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run(id, ownerId, requestId, snapshot, snapshotHash, at);
   const addRun = this.db.sqlite.prepare("INSERT INTO dtco_scan_runs(id,batch_id,point_index,width_um,length_um,seed) VALUES(?,?,?,?,?,?)");
   const addStage = this.db.sqlite.prepare("INSERT INTO dtco_scan_stages(id,batch_id,point_index,run_id,kind,status,created_at) VALUES(?,?,?,?,?,'pending',?)");
   const dep = this.db.sqlite.prepare("INSERT INTO dtco_scan_dependencies(stage_id,prerequisite_id) VALUES(?,?)");
   let index = 0;
   for (const width of validation.value.widthsUm) for (const length of validation.value.lengthsUm) {
    let previous: string | null = null;
    for (const kind of ["S1", "S2", "benchmark-gate", "S3"] as const) { const node = randomUUID(); addStage.run(node,id,index,null,kind,at); if (previous) dep.run(node,previous); previous = node; }
    for (const seed of validation.value.seeds) { const run = randomUUID(), node = randomUUID(); addRun.run(run,id,index,width,length,seed); addStage.run(node,id,index,run,"S4",at); dep.run(node,previous!); }
    index++;
   }
   return { id, snapshotHash };
  });
 }
 get(id: string): Row | null { return (this.db.sqlite.prepare("SELECT * FROM dtco_scan_batches WHERE id=?").get(id) as Row | undefined) ?? null; }
 list(ownerId: string): Row[] { return this.db.sqlite.prepare("SELECT * FROM dtco_scan_batches WHERE owner_id=? ORDER BY created_at DESC,id DESC").all(ownerId) as Row[]; }
 runs(id: string): Row[] { return this.db.sqlite.prepare("SELECT * FROM dtco_scan_runs WHERE batch_id=? ORDER BY point_index,seed").all(id) as Row[]; }
 stages(id: string): ScanStage[] { return (this.db.sqlite.prepare("SELECT * FROM dtco_scan_stages WHERE batch_id=? ORDER BY point_index,created_at,rowid").all(id) as Row[]).map(stage); }
 dependencies(id: string): Row[] { return this.db.sqlite.prepare("SELECT d.* FROM dtco_scan_dependencies d JOIN dtco_scan_stages s ON s.id=d.stage_id WHERE s.batch_id=?").all(id) as Row[]; }
 readyStages(id: string): ScanStage[] { return (this.db.sqlite.prepare(`SELECT s.* FROM dtco_scan_stages s JOIN dtco_scan_batches b ON b.id=s.batch_id
  WHERE s.batch_id=? AND b.status IN ('queued','running') AND b.cancel_requested=0 AND s.status='pending'
  AND NOT EXISTS (SELECT 1 FROM dtco_scan_dependencies d JOIN dtco_scan_stages p ON p.id=d.prerequisite_id WHERE d.stage_id=s.id AND p.status<>'succeeded') ORDER BY s.point_index,s.rowid`).all(id) as Row[]).map(stage); }
 /** Atomic bounded claim. A replay cannot claim the same immutable stage again. */
 claim(id: string, stageId: string, maxActive: number): boolean {
  if (!Number.isSafeInteger(maxActive) || maxActive < 1) throw new Error("maxActive must be positive");
  return this.db.transaction(() => {
   if (!this.readyStages(id).some(s => s.id === stageId)) return false;
   const active = this.db.sqlite.prepare("SELECT COUNT(*) n FROM dtco_scan_stages WHERE batch_id=? AND status IN ('preparing','queued','running')").get(id) as Row;
   if (Number(active.n) >= maxActive) return false;
   const at = now();
   const changed = this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='preparing',started_at=? WHERE id=? AND batch_id=? AND status='pending'").run(at,stageId,id).changes === 1;
   if (changed) this.db.sqlite.prepare("UPDATE dtco_scan_batches SET status='running',started_at=COALESCE(started_at,?) WHERE id=? AND cancel_requested=0").run(at,id);
   return changed;
  });
 }
 /** Binding is fenced by batch cancellation and ownership, and is idempotent only for the same job. */
 attachJob(id: string, stageId: string, jobId: string): boolean {
  return this.db.transaction(() => {
   const r = this.db.sqlite.prepare("SELECT s.*,b.owner_id,b.status batch_status,b.cancel_requested,j.owner_id job_owner,j.module_id,j.status job_status FROM dtco_scan_stages s JOIN dtco_scan_batches b ON b.id=s.batch_id JOIN jobs j ON j.id=? WHERE s.id=? AND s.batch_id=?").get(jobId,stageId,id) as Row | undefined;
   if (!r || r.kind === "benchmark-gate" || Number(r.cancel_requested) || r.batch_status !== "running" || r.owner_id !== r.job_owner || r.module_id !== scanModuleFor[r.kind as ScanStageKind]) return false;
   if (r.job_id !== null) return r.job_id === jobId && ["preparing","queued","running"].includes(String(r.status));
   if (r.status !== "preparing" || r.job_status !== "draft") return false;
   return this.db.sqlite.prepare("UPDATE dtco_scan_stages SET job_id=? WHERE id=? AND status='preparing' AND job_id IS NULL").run(jobId,stageId).changes === 1;
  });
 }
 /** Create and bind the one draft in one transaction, so a crash cannot duplicate it. */
 createBoundJob(repositories: Repositories, id: string, stageId: string): string | null {
  return this.db.transaction(() => {
   const r=this.db.sqlite.prepare("SELECT s.*,b.owner_id,b.status batch_status,b.cancel_requested FROM dtco_scan_stages s JOIN dtco_scan_batches b ON b.id=s.batch_id WHERE s.id=? AND s.batch_id=?").get(stageId,id) as Row | undefined;
   if(!r || r.kind==="benchmark-gate" || r.status!=="preparing" || r.batch_status!=="running" || r.cancel_requested) return null;
   const owner=repositories.users.get(String(r.owner_id));
   if(!owner?.enabled || owner.deletedAt || !owner.allowedModules.includes("dtco")) return null;
   if(r.job_id) return String(r.job_id);
   const at=now(), jobId=randomUUID(), manifest={schemaVersion:"eda.input-manifest.v1" as const,files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:at};
   repositories.jobs.createDraft(owner.id,scanModuleFor[r.kind as ScanStageKind],"run","dtco-scan",manifest,jobId);
   this.db.sqlite.prepare("UPDATE dtco_scan_stages SET job_id=? WHERE id=? AND job_id IS NULL").run(jobId,stageId);
   return jobId;
  });
 }
 /** Reflect a real bound platform job transition. */
 syncJob(id: string, stageId: string): boolean {
  return this.db.transaction(() => {
   const r = this.db.sqlite.prepare("SELECT s.status,s.job_id,b.cancel_requested,b.status batch_status,j.status job_status FROM dtco_scan_stages s JOIN dtco_scan_batches b ON b.id=s.batch_id JOIN jobs j ON j.id=s.job_id WHERE s.id=? AND s.batch_id=?").get(stageId,id) as Row | undefined;
   if (!r || r.cancel_requested || r.batch_status !== "running" || !["preparing","queued","running"].includes(String(r.status)) || !["queued","running"].includes(String(r.job_status))) return false;
   return this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status=? WHERE id=?").run(String(r.job_status),stageId).changes === 1;
  });
 }
 /** Complete the benchmark gate as a pass-through after the coordinator verifies S2 artifact bytes. */
 finishPassThrough(id: string, stageId: string): boolean {
  return this.db.transaction(() => {
   const r = this.db.sqlite.prepare(`SELECT s.status,s.kind,b.status batch_status,b.cancel_requested,p.kind previous_kind,p.status previous_status,p.artifacts_json
    FROM dtco_scan_stages s JOIN dtco_scan_batches b ON b.id=s.batch_id
    JOIN dtco_scan_dependencies d ON d.stage_id=s.id JOIN dtco_scan_stages p ON p.id=d.prerequisite_id
    WHERE s.id=? AND s.batch_id=?`).get(stageId,id) as Row | undefined;
   if (!r || r.kind!=="benchmark-gate" || r.status!=="preparing" || r.batch_status!=="running" || r.cancel_requested || r.previous_kind!=="S2" || r.previous_status!=="succeeded") return false;
   const refs=JSON.parse(String(r.artifacts_json)) as ScanArtifactRef[];
   if (!Array.isArray(refs) || !refs.length) throw new Error("Pass-through requires verified S2 artifacts");
   return this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='succeeded',artifacts_json=?,finished_at=? WHERE id=? AND status='preparing'").run(JSON.stringify(refs),now(),stageId).changes===1;
  });
 }
 /** Require actual successful job and matching persisted artifact identities/hashes; caller verifies bytes. */
 finish(id: string, stageId: string, refs: ScanArtifactRef[]): boolean {
  if (!Array.isArray(refs) || !refs.length || new Set(refs.map(r => r.artifactId)).size !== refs.length) throw new Error("Verified artifact references required");
  return this.db.transaction(() => {
   const r = this.db.sqlite.prepare("SELECT s.*,b.owner_id,b.cancel_requested,b.status batch_status,j.status job_status,j.result_id FROM dtco_scan_stages s JOIN dtco_scan_batches b ON b.id=s.batch_id JOIN jobs j ON j.id=s.job_id WHERE s.id=? AND s.batch_id=?").get(stageId,id) as Row | undefined;
   if (!r || r.kind === "benchmark-gate" || r.cancel_requested || r.batch_status !== "running" || !["preparing","queued","running"].includes(String(r.status)) || r.job_status !== "succeeded" || !r.result_id) return false;
   const table = RESULT_TABLES[scanModuleFor[r.kind as ScanStageKind]];
   const row = this.db.sqlite.prepare(`SELECT record_json FROM ${table} WHERE id=? AND owner_id=?`).get(String(r.result_id),String(r.owner_id)) as Row | undefined;
   const result = row ? JSON.parse(String(row.record_json)) as ResultRecordV1 : null;
   if (!result || result.provenance?.origin !== "computed" || result.provenance.jobId !== r.job_id || !Array.isArray(result.artifactIds)) throw new Error("Scan result provenance is invalid");
   for (const ref of refs) {
    if (!result.artifactIds.includes(ref.artifactId)) throw new Error("Scan artifact absent from result provenance");
    const a = this.db.sqlite.prepare("SELECT owner_id,job_id,result_id,relative_path,sha256,size_bytes FROM artifacts WHERE id=?").get(ref.artifactId) as Row | undefined;
    if (!a || a.owner_id !== r.owner_id || a.job_id !== r.job_id || ref.sourceJobId !== r.job_id || a.result_id !== r.result_id || ref.resultId !== r.result_id || a.relative_path !== ref.relativePath || a.sha256 !== ref.sha256 || a.size_bytes !== ref.sizeBytes || !/^[a-f0-9]{64}$/.test(ref.sha256)) throw new Error("Scan artifact identity or hash mismatch");
   }
   const at=now(); this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='succeeded',artifacts_json=?,finished_at=? WHERE id=?").run(JSON.stringify(refs),at,stageId);
   const counts=this.db.sqlite.prepare("SELECT COUNT(*) total, SUM(CASE WHEN kind='S4' AND status='succeeded' THEN 1 ELSE 0 END) done, SUM(CASE WHEN status<>'succeeded' THEN 1 ELSE 0 END) incomplete FROM dtco_scan_stages WHERE batch_id=?").get(id) as Row;
   if (Number(counts.total)===385 && Number(counts.done)===165 && Number(counts.incomplete)===0) this.db.sqlite.prepare("UPDATE dtco_scan_batches SET status='succeeded',finished_at=? WHERE id=? AND cancel_requested=0 AND status='running'").run(at,id);
   return true;
  });
 }
 fail(id: string, stageId: string, error: unknown): boolean { return this.terminate(id,stageId,"failed",error); }
 private terminate(id: string, stageId: string, status: "failed" | "interrupted", error: unknown): boolean {
  return this.db.transaction(() => {
   const at=now(), changed=this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status=?,error_json=?,finished_at=? WHERE id=? AND batch_id=? AND status IN ('preparing','queued','running') AND EXISTS(SELECT 1 FROM dtco_scan_batches WHERE id=? AND status='running' AND cancel_requested=0)").run(status,JSON.stringify(error ?? null),at,stageId,id,id).changes===1;
   if(changed) {
    this.db.sqlite.prepare("UPDATE dtco_scan_batches SET status=?,finished_at=? WHERE id=? AND status='running'").run(status,at,id);
    this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status=?,error_json=?,finished_at=? WHERE batch_id=? AND status='pending'").run(status,JSON.stringify({code:"SCAN_UPSTREAM_TERMINATED"}),at,id);
   }
   return changed;
  });
 }
 cancel(id: string): boolean { return this.db.transaction(() => {
  const at=now(), changed=this.db.sqlite.prepare("UPDATE dtco_scan_batches SET status='cancelled',cancel_requested=1,finished_at=? WHERE id=? AND status IN ('queued','running')").run(at,id).changes===1;
  if(changed) this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='cancelled',finished_at=? WHERE batch_id=? AND status='pending'").run(at,id);
  return changed;
 }); }
 /** In-flight preparation is uncertain after restart: interrupt it, never invent success. */
 recover(id: string): number {
  return this.db.transaction(() => {
   const batch=this.get(id); if(!batch || batch.status!=="running" || batch.cancel_requested) return 0;
   const at=now();
   const changed=Number(this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='interrupted',error_json=?,finished_at=? WHERE batch_id=? AND status='preparing' AND (job_id IS NULL OR EXISTS (SELECT 1 FROM jobs j WHERE j.id=job_id AND j.status IN ('draft','validating','ready')))").run(JSON.stringify({code:"SCAN_PREPARATION_INTERRUPTED"}),at,id).changes);
   if(changed) {
    this.db.sqlite.prepare("UPDATE dtco_scan_batches SET status='interrupted',finished_at=? WHERE id=? AND status='running'").run(at,id);
    this.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='interrupted',error_json=?,finished_at=? WHERE batch_id=? AND status='pending'").run(JSON.stringify({code:"SCAN_UPSTREAM_TERMINATED"}),at,id);
   }
   return changed;
  });
 }
}
