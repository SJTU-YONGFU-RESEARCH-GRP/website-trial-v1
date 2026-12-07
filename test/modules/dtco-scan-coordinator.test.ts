import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { afterEach, describe, expect, it } from "vitest";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { StorageService } from "../../server/app/storage/storage.ts";
import { ModuleRegistry } from "../../server/app/modules/registry.ts";
import { ScanCoordinator, type ScanRuntime } from "../../server/modules/dtco/scanCoordinator.ts";
import { sha256 } from "../../server/modules/dtco/preparedModuleJob.ts";
import { SCAN_MODULE_IDS, type JobPlanV1, type ModuleAdapterV1, type ResultRecordV1 } from "../../shared/contracts/v1.ts";
const lock={version:1,source:{ref:"lock",hash:"a".repeat(64)},bounds:{widthUm:{min:0.42,max:5},lengthUm:{min:0.42,max:3}},defaultAxes:{widthsUm:Array.from({length:11},(_,i)=>(i+1)*0.42),lengthsUm:Array.from({length:5},(_,i)=>(i+1)*0.42)},normalizedClockPeriodNs:10,variables:[{name:"W_nmos",parameterSource:"geometry"},{name:"L_nmos",parameterSource:"geometry"}]};
const plan:JobPlanV1={schemaVersion:"eda.job-plan.v1",capabilityVersion:"test",steps:[{id:"x",name:"test",description:"fixture",required:true,weight:1,process:null,inputRoles:[],outputRoles:[]}],sweep:null,warnings:[]};
const good=async()=>({valid:true,errors:[],warnings:[]});
const roots:string[]=[],dbs:EdaDatabase[]=[];
afterEach(async()=>{dbs.splice(0).forEach(db=>db.close());await Promise.all(roots.splice(0).map(root=>fs.rm(root,{recursive:true,force:true})));});
async function setup(runtime:ScanRuntime|null={prepare:async()=>({inputs:[],parameters:{}})}) {
 const root=await fs.mkdtemp(path.join(os.tmpdir(),"scan-coord-"));roots.push(root);const db=new EdaDatabase(path.join(root,"db"));db.migrate();dbs.push(db);
 const repos=makeRepositories(db),owner=repos.users.create({username:"scan-user",password:"valid password 123",allowedModules:["dtco"]});const storage=new StorageService(path.join(root,"storage"));await storage.initialize();const registry=new ModuleRegistry();
 for(const moduleId of SCAN_MODULE_IDS) registry.register({moduleId,validate:good,validateDraft:good,buildPlan:async()=>plan} as unknown as ModuleAdapterV1);
 const coordinator=new ScanCoordinator(repos,storage,registry,runtime,1);const {id}=coordinator.scans.reserve(owner.id,"fixture",lock,{seeds:[1,2,3]},{source:"b".repeat(64)});return {repos,storage,registry,owner,coordinator,id};
}
async function publish(f:Awaited<ReturnType<typeof setup>>,jobId:string) {
 const job=f.repos.jobs.get(jobId)!, id=randomUUID(),artifactId=randomUUID(),relativePath=`results/${job.moduleId}/${id}/data`,bytes=Buffer.from("valid");
 await fs.writeFile(await f.storage.safeDestination(relativePath),bytes); const at=new Date().toISOString();
 const result:ResultRecordV1={schemaVersion:"eda.result.v1",id,moduleId:job.moduleId,ownerId:job.ownerId,lifecycle:"private",title:"test",summary:{},data:{},provenance:{origin:"computed",jobId,ownerId:job.ownerId,inputManifestSha256:"",parameters:{},capabilityVersion:"test",toolConfigurations:[],toolVersions:{},parserId:"test",parserVersion:"1",createdAt:at},artifactIds:[artifactId],createdAt:at,updatedAt:at,publishedAt:null};
 f.repos.results.insert(result);f.repos.artifacts.insert({id:artifactId,ownerId:job.ownerId,jobId,resultId:id,moduleId:job.moduleId,stepId:null,role:"data",relativePath,mediaType:"text/plain",sizeBytes:bytes.length,sha256:sha256(bytes),visibility:"private",createdAt:at});f.repos.jobs.transition(jobId,"succeeded",{resultId:id});return relativePath;
}
describe("scan coordinator with synthetic scheduling fixtures",()=>{
 it("no-ops without runtime, bounds duplicate ticks, and reuses queued work after exclusive restart",async()=>{
  const f=await setup(null);await f.coordinator.tick();expect(f.repos.jobs.list()).toHaveLength(0);expect(f.coordinator.ready()).toBe(false);
  const c=new ScanCoordinator(f.repos,f.storage,f.registry,{prepare:async()=>({inputs:[],parameters:{}})},1);
  await Promise.all([c.tick(),c.tick()]);expect(f.repos.jobs.list()).toHaveLength(1);expect(f.repos.jobs.list({status:"queued"})).toHaveLength(1);
  expect(c.recoverExclusive()).toBe(0);await c.tick();expect(f.repos.jobs.list()).toHaveLength(1);
  expect(c.scans.stages(f.id).filter(s=>s.kind==="S1")).toHaveLength(55);expect(c.scans.runs(f.id)).toHaveLength(165);
 });
 it("interrupts a bound draft after exclusive restart without creating another job",async()=>{
  const f=await setup();const node=f.coordinator.scans.readyStages(f.id)[0]!;
  expect(f.coordinator.scans.claim(f.id,node.id,1)).toBe(true);
  const job=f.coordinator.scans.createBoundJob(f.repos,f.id,node.id)!;
  expect(f.coordinator.recoverExclusive()).toBe(1);await f.coordinator.tick();
  expect(f.coordinator.scans.get(f.id)?.status).toBe("interrupted");
  expect(f.repos.jobs.list()).toHaveLength(1);expect(f.repos.jobs.get(job)?.status).toBe("interrupted");
 });
 it("fences cancellation during async preparation",async()=>{
  let release!:()=>void,entered!:()=>void;const wait=new Promise<void>(r=>release=r),start=new Promise<void>(r=>entered=r);
  const f=await setup({prepare:async()=>{entered();await wait;return {inputs:[],parameters:{}};}});const work=f.coordinator.tick();await start;expect(f.coordinator.scans.cancel(f.id)).toBe(true);release();await work;
  expect(f.repos.jobs.list({status:"queued"})).toHaveLength(0);expect(f.repos.jobs.list()[0]?.status).toBe("cancelled");
 });
 it("cannot enqueue when its worker generation is superseded during preparation",async()=>{
  let release!:()=>void,entered!:()=>void;const wait=new Promise<void>(r=>release=r),start=new Promise<void>(r=>entered=r);
  const f=await setup(null);let valid=true;
  const c=new ScanCoordinator(f.repos,f.storage,f.registry,{prepare:async()=>{entered();await wait;return {inputs:[],parameters:{}};}},1,undefined,()=>valid);
  const work=c.tick();await start;valid=false;release();await work;
  expect(f.repos.jobs.list({status:"queued"})).toHaveLength(0);
  expect(c.scans.get(f.id)?.status).toBe("running");
 });
 it("rejects tampered artifacts and terminates pending descendants",async()=>{
  const f=await setup();await f.coordinator.tick();const job=f.repos.jobs.claim("spice-iv-scan")!;const rel=await publish(f,job.id);await fs.writeFile(f.storage.resolve(rel),"wrong");await f.coordinator.tick();
  expect(f.coordinator.scans.get(f.id)?.status).toBe("failed");expect(f.coordinator.scans.stages(f.id).some(s=>s.status==="pending")).toBe(false);
 });
});
