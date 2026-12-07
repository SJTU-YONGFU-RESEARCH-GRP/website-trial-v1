import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { expect,it } from "vitest";
import { createEdaApp } from "../../server/app/app.ts";
import { loadConfig } from "../../server/app/config.ts";
import { createDefaultModuleRegistry } from "../../server/app/modules/defaultRegistry.ts";
import { ScanRepository } from "../../server/modules/dtco/scanRepository.ts";
it("protects bound scan children even with direct module permission and cancels only the owned batch",async()=>{
 const root=await fsp.mkdtemp(path.join(os.tmpdir(),"m0-scan-guards-"));
 const app=await createEdaApp({config:loadConfig({NODE_ENV:"test",EDA_STORAGE_ROOT:root}),registry:createDefaultModuleRegistry(),startWorkers:false,serveFrontend:false,logger:false});
 try {
  await app.inject({method:"GET",url:"/api/dtco/scans"});
  const owner=app.eda.repositories.users.findByUsername("public-runner")!;
  app.eda.repositories.users.patch(owner.id,{allowedModules:[...owner.allowedModules,"spice-iv-scan"]});
  const lock={version:1,source:{ref:"fixture",hash:"a".repeat(64)},bounds:{widthUm:{min:.42,max:5},lengthUm:{min:.42,max:3}},defaultAxes:{widthsUm:Array.from({length:11},(_,i)=>(i+1)*.42),lengthsUm:Array.from({length:5},(_,i)=>(i+1)*.42)},normalizedClockPeriodNs:10,variables:[{name:"W_nmos",parameterSource:"geometry"},{name:"L_nmos",parameterSource:"geometry"}]};
  const scans=new ScanRepository(app.eda.database), batch=scans.reserve(owner.id,"guard",lock,{seeds:[0,1,2]},{model:"b".repeat(64)});
  const stage=scans.readyStages(batch.id)[0]!;
  expect(scans.claim(batch.id,stage.id,1)).toBe(true);
  const jobId=scans.createBoundJob(app.eda.repositories,batch.id,stage.id)!;
  for(const action of ["start","retry","clone","cancel"]) {
   const response=await app.inject({method:"POST",url:`/api/jobs/${jobId}/${action}`});
   expect(response.statusCode,action).toBe(409); expect(response.json().error.code).toBe("DTCO_ROUTE_REQUIRED");
  }
  const draft=await app.inject({method:"PATCH",url:`/api/jobs/${jobId}/draft`,payload:{parameters:{}}});
  expect(draft.statusCode).toBe(409); expect(draft.json().error.code).toBe("DTCO_ROUTE_REQUIRED");
  const foreign=app.eda.repositories.users.create({username:"foreign-scan-guard",password:"valid test password"});
  const foreignBatch=scans.reserve(foreign.id,"foreign",lock,{seeds:[0,1,2]},{model:"b".repeat(64)});
  expect((await app.inject({method:"POST",url:`/api/dtco/scans/${foreignBatch.id}/cancel`})).statusCode).toBe(404);
  expect((await app.inject({method:"POST",url:`/api/dtco/scans/${batch.id}/cancel`})).statusCode).toBe(200);
  expect(scans.get(batch.id)?.status).toBe("cancelled");
  expect(scans.get(foreignBatch.id)?.status).toBe("queued");
  expect((await app.inject({method:"POST",url:`/api/dtco/scans/${batch.id}/cancel`})).statusCode).toBe(409);
 } finally {await app.close(); await fsp.rm(root,{recursive:true,force:true});}
});
