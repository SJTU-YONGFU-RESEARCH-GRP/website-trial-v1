import { describe, expect, it } from "vitest";
import { existsSync } from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { TOOL_CATALOG_BY_ID } from "../../shared/toolCatalog.ts";
import { ToolHealthService } from "../../server/app/tools/health.ts";
import { SafeProcessRunner } from "../../server/app/process/safeProcess.ts";
import type { ToolConfigurationV1, ToolHealthCheckV1 } from "../../shared/contracts/v1.ts";

const repoRoot = path.resolve(".");
const python = "/home/duhaochen/LibCharX/.venv/bin/python";
const astRoot = "/home/duhaochen/SPICE-Model-AST";
const ngspice = "/usr/local/bin/ngspice";
const now = new Date().toISOString();
function tool(toolId: string, moduleId: string, options: Partial<ToolConfigurationV1> = {}): ToolConfigurationV1 {
  const catalog = TOOL_CATALOG_BY_ID[toolId];
  if (!catalog || catalog.moduleId !== moduleId) throw new Error(`catalog binding missing for ${toolId}`);
  return {id:toolId,toolId,moduleId:catalog.moduleId,revision:1,enabled:true,rootPath:null,entryPoint:null,interpreterPath:null,executablePath:null,workingDirectory:null,timeoutSeconds:90,maxConcurrency:1,environment:{},environmentNames:[],...options,versionProbeArgv:[...catalog.versionProbeArgv],adapterId:catalog.adapterId,adapterVersion:catalog.adapterVersion,capturedAt:now,createdAt:now,updatedAt:now} as ToolConfigurationV1;
}
describe("scan tool executable self-tests", () => {
  it("registers unique scan tools under the admin module bindings", () => {
    const modules = { "scan-iv-ngspice":"spice-iv-scan", "scan-iv-helper":"spice-iv-scan", "scan-substitute-helper":"cell-substitute", "scan-libchar-ngspice":"libcharx-lite", "scan-libchar-python":"libcharx-lite", "scan-ibex-python":"ibex-flow", "scan-make":"ibex-flow", "scan-klayout":"ibex-flow", "scan-yosys":"ibex-flow", "scan-openroad":"ibex-flow", "scan-opensta":"ibex-flow" };
    for (const [id, moduleId] of Object.entries(modules)) expect(TOOL_CATALOG_BY_ID[id]).toMatchObject({toolId:id,moduleId});
  });
  it.skipIf(![python,astRoot,ngspice,"/home/duhaochen/OpenROAD-flow-scripts/.venv/bin/python","/usr/bin/python3","/usr/bin/make","/usr/bin/klayout","/usr/local/bin/yosys","/usr/local/bin/sta","/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad"].every(existsSync))("runs the real helper and native tool checks via health service", async () => {
    const root=await fsp.mkdtemp(path.join(os.tmpdir(),"scan-health-"));
    const ng=tool("scan-iv-ngspice","spice-iv-scan",{executablePath:ngspice,versionProbeArgv:["-v"]});
    const checks=new Map<string,ToolHealthCheckV1>();
    const repo={active:(module:string)=>module==="spice-iv-scan"?[ng]:[],latestHealth:(id:string)=>checks.get(id),addHealth:(record:ToolHealthCheckV1)=>checks.set(record.toolConfigurationId,record)};
    const service=new ToolHealthService(repo as never,new SafeProcessRunner(),root);
    const entries=[
      ng,
      tool("scan-libchar-ngspice","libcharx-lite",{executablePath:ngspice,versionProbeArgv:["-v"]}),
      tool("scan-yosys","ibex-flow",{executablePath:"/usr/local/bin/yosys",versionProbeArgv:["-V"]}),
      tool("scan-openroad","ibex-flow",{executablePath:"/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad",versionProbeArgv:["-version"]}),
      tool("scan-opensta","ibex-flow",{executablePath:"/usr/local/bin/sta",versionProbeArgv:["-version"]}),
      tool("scan-iv-helper","spice-iv-scan",{interpreterPath:"/home/duhaochen/OpenROAD-flow-scripts/.venv/bin/python",rootPath:repoRoot,entryPoint:"scripts/dtco/scan_iv.py"}),
      tool("scan-substitute-helper","cell-substitute",{interpreterPath:python,rootPath:astRoot,entryPoint:path.join(repoRoot,"scripts/dtco/scan_substitute.py")}),
      tool("scan-libchar-python","libcharx-lite",{executablePath:python,versionProbeArgv:["--version"]}),
      tool("scan-ibex-python","ibex-flow",{executablePath:"/usr/bin/python3",versionProbeArgv:["--version"]}),
      tool("scan-make","ibex-flow",{executablePath:"/usr/bin/make",versionProbeArgv:["--version"]}),
      tool("scan-klayout","ibex-flow",{executablePath:"/usr/bin/klayout",versionProbeArgv:["-v"]}),
    ];
    try {
      for (const entry of entries) {
        const probe=await service.probe(entry);
        expect(probe,entry.toolId+" version probe").toMatchObject({status:"healthy"});
        const result=await service.selfTest(entry);
        expect(result,entry.toolId+" executable self-test: "+result.message).toMatchObject({status:"healthy",selfTestPassed:true});
      }
      const bad=await service.selfTest({...entries.find(x=>x.toolId==="scan-substitute-helper")!,rootPath:"/no/such/ast"});
      expect(bad.selfTestPassed).toBe(false);
      const wrongModule=await service.selfTest({...entries.find(x=>x.toolId==="scan-make")!,moduleId:"benchmark"});
      expect(wrongModule.selfTestPassed).toBe(false);
    } finally { await fsp.rm(root,{recursive:true,force:true}); }
  }, 120_000);
});
