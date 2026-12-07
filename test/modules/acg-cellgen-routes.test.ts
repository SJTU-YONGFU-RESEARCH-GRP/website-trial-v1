import { describe, expect, it } from "vitest";
import Fastify from "fastify";
import { mkdtemp,rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { StorageService } from "../../server/app/storage/storage.ts";
import { AcgWorkflowRepository } from "../../server/modules/acgCellgen/workflowRepository.ts";
import { AcgCellRegistry } from "../../server/modules/acgCellgen/registry.ts";
import { registerAcgCellgenRoutes } from "../../server/modules/acgCellgen/routes.ts";
import type { AcgCellgenIdentity } from "../../shared/contracts/acgCellgen.ts";
const hash=(c:string)=>c.repeat(64);
const identity:AcgCellgenIdentity={profile:"sky130-legacy",cellName:"inv",variables:{cell_height_tracks:7,pin_access_count:1,pin_offset_phase:0,tx_arrangement:"fold",vth0Scale:1},controls:{cell_height_tracks:"unavailable",pin_access_count:"unavailable",pin_offset_phase:"unavailable",tx_arrangement:"unavailable",vth0Scale:"unavailable"},imageDigest:hash("a"),nativeProfileSha256:hash("b"),sourceHashes:{netlist:hash("c")}};
describe("cell generation inspection routes",()=>{
 it("reports unavailable and isolates rejected attempts without exposing paths",async()=>{
  const dir=await mkdtemp(path.join(os.tmpdir(),"acg-api-")), db=new EdaDatabase(":memory:");db.migrate();
  const repositories=makeRepositories(db),storage=new StorageService(dir);await storage.initialize();
  const owner=repositories.users.create({username:"owner",password:"test password",allowedModules:["acg"]}),other=repositories.users.create({username:"other",password:"test password",allowedModules:["acg"]});
  const registry=new AcgCellRegistry(db,repositories,storage);
  const row=registry.reject(owner.id,identity,{schemaVersion:"acg.char-bridge-result.v1",accepted:false,code:"TOOL_CRASH",artifacts:{path:"/private"},kpi_snapshot:{directMetrics:{},libcharxMetrics:{},diagnosis:{issues:[{reason:"/private/diagnostic"}],mismatches:[],metricCount:0,comparedMetrics:[]}}});
  const workflows=new AcgWorkflowRepository(repositories),workflowId=workflows.reserve(owner.id,"workflow-token-01234",identity,hash("d")),child=workflows.claim(owner.id,workflowId)!;workflows.failPreparation(owner.id,workflowId,child.stageId,"/private/input failed");
  const session=repositories.sessions.create(owner.id,1),resolved=repositories.sessions.resolve(session.sessionId)!;
  const app=Fastify();app.decorateRequest("edaUser",null);app.addHook("onRequest",async request=>{request.edaUser=request.headers["x-owner"]==="other"?other:owner;request.edaCsrfHash=resolved.csrfTokenHash;});registerAcgCellgenRoutes(app,repositories);
  try{
   const history=await app.inject({method:"GET",url:"/api/acg-cellgen/workflows"});expect(history.json().data[0]).toMatchObject({id:workflowId,status:"failed"});expect(history.json().data[0].stages[0]).toMatchObject({kind:"generate",errorCode:"ACG_PREPARATION_FAILED"});expect(history.body).not.toContain("/private");
   const pendingId=workflows.reserve(owner.id,"verification-token-01234",identity,hash("d")),pendingChild=workflows.claim(owner.id,pendingId)!;
   db.sqlite.prepare("UPDATE jobs SET status='running' WHERE id=?").run(pendingChild.jobId);
   const running=await app.inject({method:"GET",url:`/api/acg-cellgen/workflows/${pendingId}`});expect(running.json().data.stages[0].status).toBe("running");
   db.sqlite.prepare("UPDATE jobs SET status='succeeded' WHERE id=?").run(pendingChild.jobId);
   const verifying=await app.inject({method:"GET",url:`/api/acg-cellgen/workflows/${pendingId}`});expect(verifying.json().data.stages[0].status).toBe("preparing");
   const foreignWorkflow=await app.inject({method:"GET",url:`/api/acg-cellgen/workflows/${workflowId}`,headers:{"x-owner":"other"}});expect(foreignWorkflow.statusCode).toBe(404);
   const experimental=await app.inject({method:"GET",url:"/api/acg-cellgen/experimental-options"});expect(experimental.json().data.available).toBe(false);
   const denied=await app.inject({method:"POST",url:"/api/acg-cellgen/experimental-workflows",headers:{"x-csrf-token":session.csrfToken},payload:{cellHeightTracks:7,nfetVth0Scale:1,idempotencyKey:"request-token-123456"}});expect(denied.statusCode).toBe(403);
   const forged=await app.inject({method:"POST",url:"/api/acg-cellgen/experimental-workflows",headers:{"x-csrf-token":session.csrfToken},payload:{cellHeightTracks:7,nfetVth0Scale:1,idempotencyKey:"request-token-123456",path:"/tmp"}});expect(forged.statusCode).toBe(400);
   const options=await app.inject({method:"GET",url:"/api/acg-cellgen/options"});expect(options.json().data).toMatchObject({available:false,controls:{tx_arrangement:"unavailable"}});
   const list=await app.inject({method:"GET",url:"/api/acg-cellgen/attempts"});expect(list.json().data).toMatchObject([{id:row.id,status:"rejected",diagnosis:{issueCount:1}}]);expect(list.body).not.toContain("/private");
   const foreign=await app.inject({method:"GET",url:`/api/acg-cellgen/attempts/${row.id}`,headers:{"x-owner":"other"}});expect(foreign.statusCode).toBe(404);
   const own=await app.inject({method:"GET",url:`/api/acg-cellgen/attempts/${row.id}`});expect(own.json().data.id).toBe(row.id);
  }finally{await app.close();db.close();await rm(dir,{recursive:true,force:true});}
 });
});
