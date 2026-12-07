import {describe,it,expect} from "vitest";
import {EdaDatabase} from "../../server/app/db/database.ts";
import {makeRepositories} from "../../server/app/db/repositories.ts";
import {ModuleRegistry} from "../../server/app/modules/registry.ts";
import {AcgWorkflowRepository} from "../../server/modules/acgCellgen/workflowRepository.ts";
import {AcgWorkflowCoordinator} from "../../server/modules/acgCellgen/coordinator.ts";
import type {AcgCellgenIdentity} from "../../shared/contracts/acgCellgen.ts";
import type {StorageService} from "../../server/app/storage/storage.ts";
const h=(x:string)=>x.repeat(64);
const identity:AcgCellgenIdentity={profile:"sky130-legacy",cellName:"inv",variables:{cell_height_tracks:7,pin_access_count:1,pin_offset_phase:0,tx_arrangement:"fold",vth0Scale:1},controls:{cell_height_tracks:"unavailable",pin_access_count:"unavailable",pin_offset_phase:"unavailable",tx_arrangement:"unavailable",vth0Scale:"unavailable"},imageDigest:h("a"),nativeProfileSha256:h("b"),sourceHashes:{netlist:h("c")}};
describe("ACG coordinator verification",()=>{
 it("fails a missing artifact without rewriting success and continues the next owner",async()=>{
  const db=new EdaDatabase(":memory:");db.migrate();try{
   const repos=makeRepositories(db),a=repos.users.create({username:"owner-first",password:"valid test password"}).id,b=repos.users.create({username:"owner-second",password:"valid test password"}).id;
   const workflows=new AcgWorkflowRepository(repos),first=workflows.reserve(a,"first-owner-token",identity,h("d")),second=workflows.reserve(b,"second-owner-token",identity,h("d"));
   const child=workflows.claim(a,first)!;db.sqlite.prepare("UPDATE jobs SET status='succeeded' WHERE id=?").run(child.jobId);
   let nextPrepared=false;
   const coordinator=new AcgWorkflowCoordinator(workflows,{} as StorageService,new ModuleRegistry(),{async artifacts(){throw new Error("artifact missing or tampered");},async prepare(){nextPrepared=true;throw new Error("diagnostic preparation refused");}},()=>true);
   await coordinator.tickAll();expect(workflows.get(a,first)?.status).toBe("failed");expect(repos.jobs.get(child.jobId)?.status).toBe("succeeded");
   expect(String(workflows.stages(a,first)[0].error_json)).toContain("ACG_ARTIFACT_VERIFICATION_FAILED");expect(nextPrepared).toBe(true);expect(workflows.get(b,second)?.status).toBe("failed");
  }finally{db.close();}
 });
});
