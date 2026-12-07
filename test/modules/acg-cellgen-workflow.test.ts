import { describe,it,expect } from "vitest";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { AcgWorkflowRepository } from "../../server/modules/acgCellgen/workflowRepository.ts";
import type { AcgCellgenIdentity } from "../../shared/contracts/acgCellgen.ts";
const h=(x:string)=>x.repeat(64);
const candidate:AcgCellgenIdentity={profile:"sky130-legacy",cellName:"inv",variables:{cell_height_tracks:7,pin_access_count:1,pin_offset_phase:0,tx_arrangement:"fold",vth0Scale:1},controls:{cell_height_tracks:"unavailable",pin_access_count:"unavailable",pin_offset_phase:"unavailable",tx_arrangement:"unavailable",vth0Scale:"unavailable"},imageDigest:h("a"),nativeProfileSha256:h("b"),sourceHashes:{netlist:h("c")}};
describe("cell generation workflow journal",()=>{
 it("retains preparation failure and never claims a duplicate child",()=>{
  const db=new EdaDatabase(":memory:");db.migrate();try{
   const repos=makeRepositories(db),owner=repos.users.create({username:"failed-preparation",password:"valid test password"}).id;
   const workflows=new AcgWorkflowRepository(repos),id=workflows.reserve(owner,"abcdef0123456789",candidate,h("d"));
   const child=workflows.claim(owner,id)!;workflows.failPreparation(owner,id,child.stageId,"native input invalid");
   expect(workflows.get(owner,id)?.status).toBe("failed");expect(workflows.claim(owner,id)).toBeNull();
   expect(workflows.stages(owner,id)[0].job_id).toBe(child.jobId);expect(workflows.stages(owner,id)[0].status).toBe("failed");
  }finally{db.close();}
 });
 it("reserves a durable identity, creates one child, and fences cancellation",()=>{
  const db=new EdaDatabase(":memory:");db.migrate();try {
   const repos=makeRepositories(db),owner=repos.users.create({username:"workflow-owner",password:"valid test password"}).id,other=repos.users.create({username:"workflow-other",password:"valid test password"}).id;
   const workflows=new AcgWorkflowRepository(repos),key="0123456789abcdef",id=workflows.reserve(owner,key,candidate,h("d"));
   expect(workflows.reserve(owner,key,candidate,h("d"))).toBe(id);expect(()=>workflows.reserve(owner,key,candidate,h("e"))).toThrow(/conflict/);
   expect(workflows.get(other,id)).toBeNull();expect(workflows.stages(owner,id).map(s=>s.kind)).toEqual(["generate","model-variant","lef","pv","char-bridge"]);
   const first=workflows.claim(owner,id)!;expect(first.moduleId).toBe("acg-cellgen");expect(workflows.claim(owner,id)).toBeNull();
   expect(workflows.cancel(owner,id)).toBe(first.jobId);expect(workflows.claim(owner,id)).toBeNull();expect(workflows.get(owner,id)?.status).toBe("cancelled");expect(repos.jobs.get(first.jobId)?.status).toBe("draft");
  }finally{db.close();}
 });
});
