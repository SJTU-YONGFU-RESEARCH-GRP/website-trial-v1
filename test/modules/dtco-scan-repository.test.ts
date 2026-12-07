import { describe, expect, it } from "vitest";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { ScanRepository, ScanValidationError } from "../../server/modules/dtco/scanRepository.ts";

const lock = { version: 1, source: { ref: "lock.json", hash: "a".repeat(64) }, bounds: { widthUm: { min: 0.42, max: 5 }, lengthUm: { min: 0.42, max: 3 } }, defaultAxes: { widthsUm: Array.from({length:11},(_,i)=>(i+1)*0.42), lengthsUm: Array.from({length:5},(_,i)=>(i+1)*0.42) }, normalizedClockPeriodNs: 10, variables: [{name:"W_nmos",parameterSource:"geometry"},{name:"L_nmos",parameterSource:"geometry"}] };
const request = { seeds: [1,2,3] };
const hashes = { model: "b".repeat(64) };
function setup() { const db=new EdaDatabase(":memory:"); db.migrate(); const user=makeRepositories(db).users.create({username:"scan-user",password:"valid test password"}); return {db, repo:new ScanRepository(db), owner:user.id}; }

describe("durable DTCO scan graph", () => {
 it("validates before insertion and idempotently reserves 55 shared chains and 165 runs", () => {
  const {db,repo,owner}=setup();
  expect(() => repo.reserve(owner,"invalid",lock,{seeds:[1,1,3]},hashes)).toThrow(ScanValidationError);
  expect(db.sqlite.prepare("SELECT COUNT(*) n FROM dtco_scan_batches").get()?.n).toBe(0);
  const batch=repo.reserve(owner,"request-1",lock,request,hashes);
  expect(repo.reserve(owner,"request-1",lock,request,hashes)).toEqual(batch);
  expect(() => repo.reserve(owner,"request-1",lock,{seeds:[4,5,6]},hashes)).toThrow(/reused/);
  expect(repo.runs(batch.id)).toHaveLength(165); const stages=repo.stages(batch.id); expect(stages).toHaveLength(385);
  expect(stages.filter(s=>s.kind==="S4")).toHaveLength(165);
  for(const kind of ["S1","S2","benchmark-gate","S3"]) expect(stages.filter(s=>s.kind===kind && !s.runId)).toHaveLength(55);
  expect(repo.dependencies(batch.id)).toHaveLength(330); expect(repo.readyStages(batch.id)).toHaveLength(55);
  const saved=repo.get(batch.id)!; expect(saved.snapshot_hash).toBe(batch.snapshotHash); expect(JSON.parse(String(saved.snapshot_json)).inputHashes).toEqual(hashes);
  db.close();
 });
 it("fences claims and cancellation, and interrupts uncertain preparation on recovery", () => {
  const {db,repo,owner}=setup(); const {id}=repo.reserve(owner,"one",lock,request,hashes); const ready=repo.readyStages(id);
  expect(repo.claim(id,ready[0]!.id,1)).toBe(true); expect(repo.claim(id,ready[0]!.id,1)).toBe(false); expect(repo.claim(id,ready[1]!.id,1)).toBe(false);
  expect(repo.cancel(id)).toBe(true); expect(repo.claim(id,ready[1]!.id,2)).toBe(false); expect(repo.attachJob(id,ready[0]!.id,"missing")).toBe(false);
  expect(repo.get(id)?.status).toBe("cancelled"); expect(repo.get(id)?.finished_at).toBeTruthy();
  const next=repo.reserve(owner,"two",lock,request,hashes); const stage=repo.readyStages(next.id)[0]!; expect(repo.claim(next.id,stage.id,1)).toBe(true);
  expect(repo.recover(next.id)).toBe(1); expect(repo.get(next.id)?.status).toBe("interrupted"); expect(repo.stages(next.id).find(s=>s.id===stage.id)?.status).toBe("interrupted");
  db.close();
 });
 it("binds one owned draft and releases dependents only after matching computed provenance", () => {
  const {db,repo,owner}=setup(); const {id}=repo.reserve(owner,"three",lock,request,hashes); const first=repo.readyStages(id)[0]!;
  expect(repo.claim(id,first.id,2)).toBe(true);
  const manifest={schemaVersion:"eda.input-manifest.v1" as const,files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:new Date().toISOString()};
  const jobs=makeRepositories(db).jobs; const job=jobs.createDraft(owner,"spice-iv-scan","run","scan",manifest);
  expect(repo.attachJob(id,first.id,job.id)).toBe(true); expect(repo.attachJob(id,first.id,job.id)).toBe(true);
  const second=jobs.createDraft(owner,"spice-iv-scan","run","scan",manifest); expect(repo.attachJob(id,first.id,second.id)).toBe(false);
  const at=new Date().toISOString(), hash="c".repeat(64), artifact="artifact-1", result="result-1";
  db.sqlite.prepare("UPDATE jobs SET status='succeeded',result_id=? WHERE id=?").run(result,job.id);
  db.sqlite.prepare("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)").run(artifact,job.id,result,owner,"spice-iv-scan",null,"output","out/a.json","application/json",2,hash,"private",at);
  db.sqlite.prepare("INSERT INTO spice_iv_scan_results VALUES(?,?,?,?,?,?,?)").run(result,owner,"private",JSON.stringify({provenance:{origin:"computed",jobId:job.id},artifactIds:[artifact]}),at,at,null);
  const ref={artifactId:artifact,sourceJobId:job.id,resultId:result,relativePath:"out/a.json",sha256:hash,sizeBytes:2};
  expect(() => repo.finish(id,first.id,[{...ref,sha256:"d".repeat(64)}])).toThrow(/hash mismatch/);
  expect(repo.finish(id,first.id,[ref])).toBe(true); expect(repo.finish(id,first.id,[ref])).toBe(false);
  expect(repo.stages(id).find(s=>s.id===first.id)?.artifacts).toEqual([ref]);
  expect(repo.readyStages(id).some(s=>s.kind==="S2" && s.pointIndex===first.pointIndex)).toBe(true);
  expect(repo.get(id)?.status).toBe("running");
  const s2=repo.readyStages(id).find(s=>s.kind==="S2" && s.pointIndex===first.pointIndex)!;
  db.sqlite.prepare("UPDATE dtco_scan_stages SET status='succeeded',artifacts_json=? WHERE id=?").run(JSON.stringify([ref]),s2.id);
  const gate=repo.readyStages(id).find(s=>s.kind==="benchmark-gate" && s.pointIndex===first.pointIndex)!;
  expect(repo.claim(id,gate.id,2)).toBe(true); expect(repo.finishPassThrough(id,gate.id)).toBe(true);
  expect(repo.stages(id).find(s=>s.id===gate.id)?.artifacts).toEqual([ref]);
  expect(repo.readyStages(id).some(s=>s.kind==="S3" && s.pointIndex===first.pointIndex)).toBe(true);
  db.close();
 });

});
