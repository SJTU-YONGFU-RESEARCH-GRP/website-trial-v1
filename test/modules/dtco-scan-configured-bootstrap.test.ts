import { describe, expect, it, vi } from "vitest";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import os from "node:os";
import path from "node:path";
const mocks=vi.hoisted(()=>({load:vi.fn(), bootstrap:vi.fn()}));
vi.mock("../../server/modules/dtco/scanLock.ts",()=>({loadScanLock:mocks.load}));
vi.mock("../../server/modules/dtco/scanBootstrap.ts",()=>({createScanNativeBootstrap:mocks.bootstrap}));
import { createConfiguredScanBootstrap } from "../../server/modules/dtco/scanConfiguredBootstrap.ts";

describe("configured scan startup",()=>{
  it("requires locked configuration and healthy tools and tracks later degradation",async()=>{
    const dir=await mkdtemp(path.join(os.tmpdir(),"scan-config-"));
    try {
      const early={iv:{pythonToolId:"python",ngspiceToolId:"ng",scriptPath:"/iv.py"},substitute:{pythonToolId:"python",scriptPath:"/sub.py"}};
      const lib={pythonToolId:"python",ngspiceToolId:"ng",pointPhysicalLayouts:{w1_l1:{provenanceAsset:"point.json"}}},ibex={pythonToolId:"python",nativeToolIds:["make"],pointPhysicalLayouts:{w1_l1:{provenanceAsset:"point.json"}}};
      const assets=[];
      for(const [name,config] of Object.entries({early,lib,ibex})) {
        const raw=JSON.stringify(config),filename=path.join(dir,name);
        await writeFile(filename,raw);
        assets.push({role:"other",path:name,absolutePath:filename,sha256:createHash("sha256").update(raw).digest("hex")});
      }
      const loaded={digest:"a".repeat(64),manifest:{lock:{defaultAxes:{widthsUm:[.42],lengthsUm:[.42]}}},assets,tools:["python","ng","make"].map(name=>({name,path:"/"+name,absolutePath:"/"+name}))};
      mocks.load.mockResolvedValue({available:true,value:loaded});
      mocks.bootstrap.mockImplementation(async()=>({adapters:[],runtime:{prepare:async()=>({})}}));
      const health={status:"healthy",selfTestPassed:true};
      const repos={tools:{active:(module:string)=>["python","ng","make"].map(id=>({id:module+id,toolId:id,enabled:true,timeoutSeconds:30,executablePath:"/"+id,interpreterPath:id==="python"&&["spice-iv-scan","cell-substitute"].includes(module)?"/python":null,entryPoint:id==="python"&&module==="spice-iv-scan"?"/iv.py":id==="python"&&module==="cell-substitute"?"/sub.py":null})),latestHealth:()=>health}};
      const env={EDA_DTCO_SCAN_LOCK:"manifest",EDA_DTCO_SCAN_EARLY_CONFIG:"early",EDA_DTCO_SCAN_LIBCHAR_CONFIG:"lib",EDA_DTCO_SCAN_IBEX_CONFIG:"ibex"};
      const bootstrap=await createConfiguredScanBootstrap(repos as never,env);
      expect(bootstrap?.runtime.lockDigest).toBe(loaded.digest);
      expect(bootstrap?.runtime.ready?.()).toBe(true);
      expect(bootstrap?.runtime.coversGeometry?.([.42],[.42])).toBe(true);
      expect(bootstrap?.runtime.coversGeometry?.([.84],[.42])).toBe(false);
      health.status="unavailable"; expect(bootstrap?.runtime.ready?.()).toBe(false);
      expect(await createConfiguredScanBootstrap(repos as never,env)).toBeNull();
      health.status="healthy"; await writeFile(path.join(dir,"early"),"tampered");
      expect(await createConfiguredScanBootstrap(repos as never,env)).toBeNull();
    } finally {await rm(dir,{recursive:true,force:true});}
  });
});

