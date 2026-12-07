import { describe,it,expect } from "vitest";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { validateGenerationOutput } from "../../server/modules/acgCellgen/nativeExecution.ts";
describe("native generation evidence gate",()=>{
 it("rejects a zero-exit generator when its converter omitted the GDS",async()=>{
  const root=await fs.mkdtemp(path.join(os.tmpdir(),"acg-generation-"));try{
   const route=path.join(root,"output/generation/route"),gds=path.join(root,"output/generation/gds");await fs.mkdir(route,{recursive:true});await fs.mkdir(gds,{recursive:true});
   await fs.writeFile(path.join(route,"inv_w2_0.lvs1_manifest.json"),JSON.stringify({schema_version:1,mode:"routed"}));
   await fs.writeFile(path.join(route,"inv_w2_0.verification.json"),JSON.stringify({hard_gate_pass:true}));
   await expect(validateGenerationOutput(root)).rejects.toThrow();
   const bytes=Buffer.alloc(128);bytes.writeUInt32BE(0x00060002);await fs.writeFile(path.join(gds,"inv_w2_0.gds"),bytes);
   await expect(validateGenerationOutput(root)).resolves.toBe("inv_w2_0");
   await fs.writeFile(path.join(route,"inv_w2_0.verification.json"),JSON.stringify({hard_gate_pass:false}));
   await expect(validateGenerationOutput(root)).rejects.toThrow();
  }finally{await fs.rm(root,{recursive:true,force:true});}
 });
});
