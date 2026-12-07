import { describe, it, expect, afterEach } from "vitest";
import { createHash } from "node:crypto";
import { mkdtemp, readFile, realpath, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { createScanLibcharRuntime, scanLibcharSourceDigest, probeScanLibcharConfig, type ScanLibcharConfig } from "../../server/modules/dtco/scanLibcharRuntime.ts";
import type { LoadedScanLock } from "../../server/modules/dtco/scanLock.ts";
import type { DraftValidationContextV1 } from "../../shared/contracts/v1.ts";
const sha = (value: Buffer | string) => createHash("sha256").update(value).digest("hex");
const dirs: string[] = [];
afterEach(async () => { await Promise.all(dirs.splice(0).map(dir => rm(dir, { recursive: true, force: true }))); });
async function fixture() {
  const root = await mkdtemp(path.join(os.tmpdir(), "scan-libchar-runtime-")); dirs.push(root);
  const model = path.join(root, "model"), lef = path.join(root, "cells.lef"), cfgfile = path.join(root, "config.json"), teaching = path.join(root, "teaching"), evidence = path.join(root, "physical.json"), gds = path.join(root, "cells.gds");
  await Promise.all([writeFile(model, "model"), writeFile(lef, "lef"), writeFile(teaching, "cells"), writeFile(gds, "gds"), writeFile(evidence, JSON.stringify({ geometryLockHash: sha('{"version":1}'), widthUm: 0.42, lengthUm: 0.42, s2NetlistSha256: "e".repeat(64), lefSha256: [sha("lef")], gdsSha256: [sha("gds")], builderIdentity: "fixture", builderSha256: "a".repeat(64) }))]);
  const python = await realpath(process.execPath), ng = await realpath("/usr/local/bin/ngspice");
  const config: ScanLibcharConfig = {
    configAsset: "config.json", pythonToolId: "py", ngspiceToolId: "ng",
    libcharxRoot: "/home/duhaochen/LibCharX", libcharxSourceDigest: await scanLibcharSourceDigest("/home/duhaochen/LibCharX"),
    scriptSha256: sha(await readFile("scripts/dtco/scan_libchar.py")), helperSha256: sha(await readFile("scripts/ppa/characterize.py")),
    modelPaths: ["model"], modelEntryPath: "model", modelSection: null, pointPhysicalLayouts: { "w1_l1": { lefPath: "cells.lef", provenanceAsset: "physical.json" } },
    slewSeconds: [1e-10], loadFarads: [1e-15], powerWindowSeconds: 5e-9, powerTimeStepSeconds: 1e-12,
    cells: [{ name: "INV", inputs: ["A"], output: "Y", power: "VDD", ground: "VSS", function: "!A", truthTable: { "0": 1, "1": 0 } }],
  };
  await writeFile(cfgfile, JSON.stringify(config));
  const lock = { version: 1 }, lockDigest = "d".repeat(64), s2 = "e".repeat(64), audit = "f".repeat(64);
  const loaded = {
    digest: lockDigest, manifest: { lock, design: { teachingCells: ["INV"] }, conditions: { supplyVolts: 1.8, temperatureC: 25 } },
    assets: [
      { role: "other", path: "physical.json", sha256: sha(await readFile(evidence)), absolutePath: evidence },
      { role: "gds", path: "cells.gds", sha256: sha("gds"), absolutePath: gds },
      { role: "other", path: "config.json", sha256: sha(await readFile(cfgfile)), absolutePath: cfgfile },
      { role: "model", path: "model", sha256: sha("model"), absolutePath: model },
      { role: "lef", path: "cells.lef", sha256: sha("lef"), absolutePath: lef },
      { role: "teaching-cells", path: "teaching", sha256: sha("cells"), absolutePath: teaching },
    ],
    tools: [
      { name: "py", absolutePath: python, sha256: sha(await readFile(python)) },
      { name: "ng", absolutePath: ng, sha256: sha(await readFile(ng)) },
    ],
  } as unknown as LoadedScanLock;
  const f = (role: string, relativePath: string, checksum: string) => ({ role, relativePath, sha256: checksum });
  const tool = (toolId: string, executablePath: string) => ({ id: toolId, toolId, enabled: true, executablePath, interpreterPath: null, entryPoint: null, timeoutSeconds: 900 });
  const context = { job: { parameters: { scan: { lock, lockDigest, widthUm: 0.42, lengthUm: 0.42 },
    dtcoPipelineInputs: [{ sha256: s2, sourceJobId: "job", resultId: "result" }, { sha256: audit, sourceJobId: "job", resultId: "result" }] },
    inputManifest: { files: [f("model", "locked/model", sha("model")), f("lef", "locked/cells.lef", sha("lef")), f("netlist", "upstream/cell.sp", s2), f("audit", "upstream/audit.json", audit)] },
    toolConfigurations: [tool("py", python), tool("ng", ng)] } } as unknown as DraftValidationContextV1;
  return { loaded, config, context, cfgfile, evidence, gds };
}
describe("native scan LibCharX runtime", () => {
  it("requires authenticated lock, tool identities, frozen config and paired lineage", async () => {
    const f = await fixture();
    const runtime = createScanLibcharRuntime(f);
    expect((await runtime.validate(f.context)).valid).toBe(true);
    const plan = await runtime.buildPlan(f.context);
    expect(plan.steps[1]?.process?.additionalToolConfigurationIds).toEqual(["ng"]);
    f.context.job.parameters.scan = { lockDigest: f.loaded.digest, lock: f.loaded.manifest.lock, widthUm: 0.42000000000000004, lengthUm: 0.42 };
    expect((await runtime.validate(f.context)).valid).toBe(true);
    f.context.job.parameters.scan = { lockDigest: f.loaded.digest, lock: f.loaded.manifest.lock, widthUm: 0.84, lengthUm: 0.42 };
    expect((await runtime.validate(f.context)).valid).toBe(false);
    f.context.job.parameters.scan = { lockDigest: "0".repeat(64), lock: f.loaded.manifest.lock };
    expect((await runtime.validate(f.context)).valid).toBe(false);
  });
  it("accepts explicit official fixed layout only with a locked reference and intact GDS", async () => {
    const f=await fixture(), a=f.loaded.assets.find(x=>x.path==="physical.json")!;
    const physical={mode:"fixed-official-layout-recharacterization",geometryLockHash:sha('{"version":1}'),referenceNetlistSha256:sha("cells"),lefSha256:[sha("lef")],gdsSha256:[sha("gds")]};
    const save=async()=>{const bytes=JSON.stringify(physical); await writeFile(f.evidence,bytes); a.sha256=sha(bytes);};
    await save(); const runtime=createScanLibcharRuntime(f);
    expect((await runtime.validate(f.context)).valid).toBe(true);
    physical.referenceNetlistSha256="0".repeat(64); await save();
    expect((await runtime.validate(f.context)).valid).toBe(false);
    physical.referenceNetlistSha256=sha("cells"); await save(); await writeFile(f.gds,"tampered");
    expect((await runtime.validate(f.context)).valid).toBe(false);
  });
  it("accepts only bounded frozen adaptive power sampling", async () => {
    const f = await fixture();
    const asset = f.loaded.assets.find(a => a.path === "config.json")!;
    const update = async () => { const bytes = JSON.stringify(f.config); await writeFile(f.cfgfile, bytes); asset.sha256 = sha(bytes); };
    f.config.slewSeconds = [12e-12];
    f.config.powerWindowSeconds = 50e-6;
    f.config.powerTimeStepSeconds = 0.6e-12;
    f.config.powerPlateauTimeStepSeconds = 50e-9;
    await update();
    const runtime = createScanLibcharRuntime(f);
    expect((await runtime.validate(f.context)).valid).toBe(true);
    f.config.powerPlateauTimeStepSeconds = 0.1e-12; await update();
    expect((await runtime.validate(f.context)).valid).toBe(false);
    f.config.powerPlateauTimeStepSeconds = 0.1e-9; await update();
    expect((await runtime.validate(f.context)).valid).toBe(false);
    f.config.powerPlateauTimeStepSeconds = 50e-9;
    f.config.powerTimeStepSeconds = 1e-18; await update();
    expect((await runtime.validate(f.context)).valid).toBe(false);
    f.config.powerTimeStepSeconds = 0.6e-12;
    delete f.config.powerPlateauTimeStepSeconds; await update();
    expect((await runtime.validate(f.context)).valid).toBe(false);
  });
  it("rejects changed system ngspice startup in the static readiness probe", async () => {
    const f=await fixture(), root=path.dirname(f.cfgfile), systemPath=path.join(root,"spinit"), copy=path.join(root,"spinit-copy");
    await writeFile(systemPath,"startup"); await writeFile(copy,"startup");
    f.config.ngspiceStartup={systemPath,assetPath:"spinit-copy"};
    f.loaded.assets.push({role:"other",path:"spinit-copy",absolutePath:copy,sha256:sha("startup")} as any);
    const configBytes=JSON.stringify(f.config); await writeFile(f.cfgfile,configBytes);
    f.loaded.assets.find(a=>a.path==="config.json")!.sha256=sha(configBytes);
    expect(await probeScanLibcharConfig(f)).toBe(true);
    await writeFile(systemPath,"changed");
    expect(await probeScanLibcharConfig(f)).toBe(false);
  });
  it("rejects changed locked config and unpaired parent artifacts", async () => {
    const f = await fixture();
    const runtime = createScanLibcharRuntime(f);
    const lineage = f.context.job.parameters.dtcoPipelineInputs as {resultId: string}[];
    lineage[1]!.resultId = "different";
    expect((await runtime.validate(f.context)).valid).toBe(false);
    lineage[1]!.resultId = "result";
    await writeFile(f.cfgfile, "{}");
    expect((await runtime.validate(f.context)).valid).toBe(false);
  });
});
