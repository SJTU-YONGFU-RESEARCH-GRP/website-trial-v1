import { describe, expect, it } from "vitest";
import { spawn } from "node:child_process";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { StorageService } from "../../server/app/storage/storage.ts";
import { AcgCellRegistry } from "../../server/modules/acgCellgen/registry.ts";
import { ACG_BRIDGE_REPORT, AcgBridgeOutcomeService } from "../../server/modules/acgCellgen/bridgeOutcome.ts";
import { executeAcgCharacterizationBridge } from "../../server/modules/acgCellgen/bridgeExecution.ts";
import type { AcgCellgenIdentity } from "../../shared/contracts/acgCellgen.ts";
const h=(c:string)=>c.repeat(64);
const identity:AcgCellgenIdentity={profile:"sky130-legacy",cellName:"inv",variables:{cell_height_tracks:7,pin_access_count:1,pin_offset_phase:0,tx_arrangement:"fold",vth0Scale:1},controls:{cell_height_tracks:"supported",pin_access_count:"supported",pin_offset_phase:"supported",tx_arrangement:"supported",vth0Scale:"supported"},imageDigest:h("a"),nativeProfileSha256:h("b"),sourceHashes:{netlist:h("c")}};
async function setup(){
 const dir=await mkdtemp(path.join(os.tmpdir(),"bridge-outcome-")), db=new EdaDatabase(":memory:");db.migrate();const repositories=makeRepositories(db),storage=new StorageService(dir);await storage.initialize();
 const owner=repositories.users.create({username:"owner",password:"valid test password"}).id, other=repositories.users.create({username:"other",password:"valid test password"}).id;
 const job=repositories.jobs.createDraft(owner,"acg","run","test",{schemaVersion:"eda.input-manifest.v1",files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:new Date().toISOString()});
 const child=spawn(process.execPath,["-e","process.exit(1)"],{detached:true,stdio:"ignore"});const pid=child.pid!;const exit=await new Promise<number>(resolve=>child.once("exit",code=>resolve(code!)));
 const stepId="step-"+job.id, now=new Date().toISOString();
 db.sqlite.prepare("UPDATE jobs SET status='running',parameters_json=?,current_step_id=? WHERE id=?").run(JSON.stringify({acgCellgenIdentity:identity}),stepId,job.id);
 db.sqlite.prepare("INSERT INTO job_steps(id,job_id,ordinal,step_key,name,status,progress,process_id,process_group_id,exit_code,started_at,finished_at,error_json) VALUES(?,?,0,'char-bridge','char-bridge','running',0,?,?,NULL,?,NULL,NULL)").run(stepId,job.id,pid,pid,now);
 const workspace=await storage.createWorkspace(job.id); await mkdir(path.dirname(path.join(workspace,ACG_BRIDGE_REPORT)),{recursive:true});
 const report=await readFile(path.resolve("test/fixtures/acg/bridge-required-rc.json"));await writeFile(path.join(workspace,ACG_BRIDGE_REPORT),report);
 const service=new AcgBridgeOutcomeService(repositories,storage,new AcgCellRegistry(db,repositories,storage));
 return {dir,db,repositories,storage,owner,other,job,stepId,service,workspace,report,process:{exitCode:exit,signal:null,processId:pid,processGroupId:pid,timedOut:false,outputLimitExceeded:false} as const};
}
async function close(s:Awaited<ReturnType<typeof setup>>){s.db.close();await rm(s.dir,{recursive:true,force:true});}
describe("native bridge outcome",()=>{
 it("atomically retains a real RC-required failure and private report, replaying idempotently",async()=>{const s=await setup();try{
  const [result,duplicate]=await Promise.all([s.service.record(s.owner,s.job.id,s.stepId,identity,s.process),s.service.record(s.owner,s.job.id,s.stepId,identity,s.process)]);expect(result.kind).toBe("rejected");expect(duplicate.kind).toBe("rejected");if(result.kind!=="rejected" || duplicate.kind!=="rejected")throw Error();expect(duplicate.record.id).toBe(result.record.id);
  expect(result.record.kpi_snapshot.diagnosis.issues).toEqual([{reason:"RC parasitic extraction required; device-only is diagnostic only",exceptionType:"ValueError"}]);expect(s.repositories.jobs.get(s.job.id)?.error?.code).toBe("TOOL_CRASH");expect(s.repositories.jobs.get(s.job.id)?.status).toBe("failed");expect(s.repositories.jobs.steps(s.job.id)[0]?.status).toBe("failed");const a=s.repositories.artifacts.get(result.artifactId)!;expect(a.visibility).toBe("private");expect(await readFile(await s.storage.resolveExisting(a.relativePath))).toEqual(s.report);expect(a.sha256).toBe(result.sha256);expect((await s.service.record(s.owner,s.job.id,s.stepId,identity,s.process)).kind).toBe("rejected");expect(s.db.sqlite.prepare("SELECT count(*) n FROM acg_cell_registry").get()?.n).toBe(1);
 }finally{await close(s)}});
 it("records a native process failure before returning control to the worker",async()=>{const s=await setup();try{
  let ran=false;const context={job:s.repositories.jobs.get(s.job.id),step:s.repositories.jobs.steps(s.job.id)[0],runPlannedProcess:async()=>{ran=true;return s.process;}};
  await expect(executeAcgCharacterizationBridge(context as never,s.service)).rejects.toMatchObject({code:"TOOL_CRASH"});
  expect(ran).toBe(true);expect(s.repositories.jobs.get(s.job.id)?.status).toBe("failed");expect(s.db.sqlite.prepare("SELECT count(*) n FROM acg_cell_registry").get()?.n).toBe(1);
 }finally{await close(s)}});
 it("retains a greater-than-five-percent characterization mismatch and never selects either path",async()=>{const s=await setup();try{
  const snapshot={directMetrics:{delay:2},libcharxMetrics:{delay:1},diagnosis:{issues:[],mismatches:[{metric:"delay",direct:2,libcharx:1,relativeDifference:0.5}],comparedMetrics:["delay"],metricCount:1}};
  const bytes=Buffer.from(JSON.stringify({schemaVersion:"acg.char-bridge-result.v1",accepted:false,code:"TOOL_CRASH",artifacts:{},kpi_snapshot:snapshot}));
  await writeFile(path.join(s.workspace,ACG_BRIDGE_REPORT),bytes);
  const context={job:s.repositories.jobs.get(s.job.id),step:s.repositories.jobs.steps(s.job.id)[0],runPlannedProcess:async()=>s.process};
  await expect(executeAcgCharacterizationBridge(context as never,s.service)).rejects.toMatchObject({code:"TOOL_CRASH"});
  const row=s.db.sqlite.prepare("SELECT id FROM acg_cell_registry").get() as {id:string};
  const registry=new AcgCellRegistry(s.db,s.repositories,s.storage),record=registry.get(s.owner,row.id)!;
  expect(record.status).toBe("rejected");expect(record.kpi_snapshot).toEqual(snapshot);expect(registry.eligible(s.owner,"sky130-legacy")).toEqual([]);
  expect(s.repositories.jobs.get(s.job.id)?.error?.code).toBe("TOOL_CRASH");expect(s.repositories.jobs.get(s.job.id)?.status).toBe("failed");expect(s.repositories.jobs.steps(s.job.id)[0]?.status).toBe("failed");
  const outcome=s.db.sqlite.prepare("SELECT artifact_id FROM acg_bridge_outcomes WHERE job_id=?").get(s.job.id) as {artifact_id:string};
  const artifact=s.repositories.artifacts.get(outcome.artifact_id)!;expect(artifact.visibility).toBe("private");expect(await readFile(await s.storage.resolveExisting(artifact.relativePath))).toEqual(bytes);
 }finally{await close(s)}});
 it("fences cancellation, foreign owner, and changed identity before recording",async()=>{const s=await setup();try{
  await expect(s.service.record(s.other,s.job.id,s.stepId,identity,s.process)).rejects.toThrow(/owner/);await expect(s.service.record(s.owner,s.job.id,s.stepId,{...identity,cellName:"other"},s.process)).rejects.toThrow(/identity/);s.db.sqlite.prepare("UPDATE jobs SET cancel_requested_at=? WHERE id=?").run(new Date().toISOString(),s.job.id);await expect(s.service.record(s.owner,s.job.id,s.stepId,identity,s.process)).rejects.toThrow(/live/);expect(s.db.sqlite.prepare("SELECT count(*) n FROM acg_cell_registry").get()?.n).toBe(0);
 }finally{await close(s)}});
 it("retains malformed JSON as private evidence with an explicit diagnosis",async()=>{const s=await setup();try{
  const bytes=Buffer.from('{"schemaVersion":');await writeFile(path.join(s.workspace,ACG_BRIDGE_REPORT),bytes);const result=await s.service.record(s.owner,s.job.id,s.stepId,identity,s.process);expect(result.kind).toBe("rejected");if(result.kind!=="rejected")throw Error();expect(s.repositories.jobs.get(s.job.id)?.error?.code).toBe("TOOL_OUTPUT_INVALID");expect(result.record.kpi_snapshot.diagnosis.issues).toMatchObject([{reason:expect.stringContaining("Invalid bridge output")}]);const artifact=s.repositories.artifacts.get(result.artifactId)!;expect(await readFile(await s.storage.resolveExisting(artifact.relativePath))).toEqual(bytes);
 }finally{await close(s)}});
});
