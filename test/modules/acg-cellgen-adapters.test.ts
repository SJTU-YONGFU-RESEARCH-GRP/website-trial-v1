import { describe,it,expect } from "vitest";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { createAcgCellgenAdapters } from "../../server/modules/acgCellgen/adapters.ts";
import { AcgWorkflowRepository } from "../../server/modules/acgCellgen/workflowRepository.ts";
import type { AcgCellgenIdentity } from "../../shared/contracts/acgCellgen.ts";
import type { DraftValidationContextV1 } from "../../shared/contracts/v1.ts";
const h=(v:string)=>v.repeat(64);
const identity:AcgCellgenIdentity={profile:"sky130-legacy",cellName:"inv",variables:{cell_height_tracks:7,pin_access_count:1,pin_offset_phase:0,tx_arrangement:"fold",vth0Scale:1},controls:{cell_height_tracks:"unavailable",pin_access_count:"unavailable",pin_offset_phase:"unavailable",tx_arrangement:"unavailable",vth0Scale:"unavailable"},imageDigest:h("a"),nativeProfileSha256:h("b"),sourceHashes:{netlist:h("c")}};
describe("cell workflow adapters",()=>{
 it("rejects public drafts and unavailable controls, and fences cancelled children",async()=>{
  const db=new EdaDatabase(":memory:");db.migrate();try{
   const repos=makeRepositories(db),owner=repos.users.create({username:"adapter-owner",password:"valid test password"}).id;
   const workflows=new AcgWorkflowRepository(repos),adapters=createAcgCellgenAdapters(repos),adapter=adapters.find(a=>a.moduleId==="acg-cellgen")!;
   expect(adapters).toHaveLength(5);
   const id=workflows.reserve(owner,"0123456789abcdef",identity,h("d"));const child=workflows.claim(owner,id)!;
   const ctx={job:repos.jobs.get(child.jobId),moduleId:"acg-cellgen",files:[],technology:null,storageRoot:"/tmp",now:()=>new Date().toISOString()} as DraftValidationContextV1;
   expect((await adapter.validateDraft(ctx)).errors[0].code).toBe("ACG_CONTROLS_UNAVAILABLE");
   expect((await adapter.validateDraft({...ctx,job:{...ctx.job,id:"public-draft"}})).errors[0].code).toBe("ACG_WORKFLOW_FENCE");
   workflows.cancel(owner,id);expect((await adapter.validateDraft(ctx)).errors[0].code).toBe("ACG_WORKFLOW_FENCE");
  } finally {db.close();}
 });
});
