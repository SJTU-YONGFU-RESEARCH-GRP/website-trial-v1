import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFile, mkdir, readFile, realpath, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { afterEach, expect, it } from "vitest";
import { ModuleRegistry } from "../../server/app/modules/registry.ts";
import { SafeProcessRunner } from "../../server/app/process/safeProcess.ts";
import { AcgBridgeOutcomeService } from "../../server/modules/acgCellgen/bridgeOutcome.ts";
import { buildCandidateCharacterizationRegistry } from "../../server/modules/acgCellgen/candidateCharacterizationRegistry.ts";
import { resolveCandidateWorkflowInputs } from "../../server/modules/acgCellgen/candidateWorkflowInputs.ts";
import { createAcgCharRuntime, type AcgCharBindings } from "../../server/modules/acgCellgen/charRuntime.ts";
import { createAcgModelVariantRuntime } from "../../server/modules/acgCellgen/modelVariantRuntime.ts";
import { AcgCellRegistry } from "../../server/modules/acgCellgen/registry.ts";
import { verifyResearchAdmission } from "../../server/modules/acgCellgen/researchAdmission.ts";
import { JobRunner } from "../../server/worker/runner.ts";
import type { AcgPairFile } from "../../shared/contracts/acgPairedIbex.ts";
import type { ModuleAdapterV1 } from "../../shared/contracts/v1.ts";
import { createCandidatePreparationFixture } from "./acg-candidate-preparation-fixture.ts";

const exec = promisify(execFile);
const scripts = fileURLToPath(new URL("../../scripts/acg_cellgen/", import.meta.url));
const hash = (data: Buffer | string) => createHash("sha256").update(data).digest("hex");
const ref = async (file: string): Promise<AcgPairFile> => ({ path: file, sha256: hash(await readFile(file)) });
const condition = { processCorner: "TT", temperatureC: 25, vddV: 1.8, vssV: 0 };
const modelSection = "tt";
const modelEntry = "sky130-tt-teaching-cells.spice";
const fixtures: Array<Awaited<ReturnType<typeof createCandidatePreparationFixture>>> = [];
afterEach(async () => { await Promise.all(fixtures.splice(0).map(fixture => fixture.cleanup())); });

const synthesize = String.raw`
import json, hashlib, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import char_bridge as bridge
root, master = Path(sys.argv[2]), sys.argv[3]
entry = root / "input/model" / sys.argv[4]
def ref(p):
    return {"path":str(p), "sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
def write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else json.dumps(data))
    return ref(p)
cell = {"name":master, "inputs":["A"], "output":"Y", "function":"A",
        "truthTable":{"0":0,"1":1}, "power":"VDD", "ground":"VSS"}
slew, load = [1e-10,2e-10,3e-10], [1e-15,2e-15]
config = {"supplyVolts":1.8, "temperatureC":25, "modelSection":sys.argv[5],
          "cells":[cell], "slewSeconds":slew, "loadFarads":load, "models":[ref(entry)],
          "modelEntry":ref(entry), "lef":ref(root/"input/cell.lef")}
arcs = bridge.scan.arcs_for(cell)
table = {"index_1":slew, "index_2":load, "values":[[1e-10,2e-10],[2e-10,3e-10],[3e-10,4e-10]]}
power = {**table,"values":[[1e-15,-2e-15],[2e-15,3e-15],[3e-15,4e-15]]}
timing = [(arc,{metric:table for metric in bridge.TIMING}) for arc in arcs]
energies = {(arc["input"],tuple(arc["fixed"].values())):{metric:power for metric in bridge.POWER} for arc in arcs}
caps = {"A":{"rise_capacitance":2e-15,"fall_capacitance":3e-15}}
leakage = {"0":1e-9, "1":2e-9}
area = bridge.scan.lef_area((root/"input/cell.lef").read_text(), master)
out = root/"output/acg-char-bridge"
scan = write(out/"libcharx/characterized.lib", bridge.scan.emit(config,[(cell,area,timing,caps,energies,leakage)]))
scanned = bridge.reference_metrics(scan["path"], config)
direct = write(out/"direct-characterized.lib",bridge.emit_direct_liberty(config,{k:v*1.01 for k,v in scanned.items()}))
manifest = write(out/"libcharx/manifest.json",{"cells":[master]})
gds = ref(root/"input/cell.gds")
pex = write(root/"output/pex/extracted.rc.spice",
            ".subckt " + master + " A Y VDD VSS\nRpar A Y 100\nCpar Y VSS 1f\n.ends\n")
extraction = write(root/"output/pex/extraction-evidence.json",
                   {"schemaVersion":"acg.extracted-spice.v1","status":"PASS","extractionScope":"parasitic-rc",
                    "parasiticsIncluded":True,"gdsSha256":gds["sha256"],"extractedNetlistSha256":pex["sha256"]})
raw = bridge.conditions_canonical_json(config)
artifacts = {"gds":gds,"extractedNetlist":pex,"extractionEvidence":extraction,"scanLibcharLiberty":scan,
             "directPathLiberty":direct,"scanLibcharManifest":manifest,"extractionScope":"parasitic-rc",
             "parasiticsIncluded":True,"bridgeScriptSha256":ref(Path(bridge.__file__))["sha256"],
             "scanLibcharScriptSha256":ref(Path(bridge.scan.__file__))["sha256"],
             "characterizationConditionsCanonicalJson":raw,"conditionsSha256":hashlib.sha256(raw.encode()).hexdigest()}
comparison = bridge.compare_metrics(bridge.reference_metrics(direct["path"], config), scanned)
assert comparison["accepted"] and comparison["kpi_snapshot"]["diagnosis"]["metricCount"] == 40
write(out/"result.json",{"schemaVersion":"acg.char-bridge-result.v1", **comparison,"artifacts":artifacts})
`;

type PreparationFixture = Awaited<ReturnType<typeof createCandidatePreparationFixture>>;
type WorkflowFixture = Awaited<ReturnType<PreparationFixture["createWorkflow"]>>;

async function publishCollected(
  fixture: PreparationFixture, workflow: WorkflowFixture, adapter: ModuleAdapterV1, stage: Record<string, unknown>,
) {
  const { db, repos, storage, workflows, owner } = fixture;
  const jobId = String(stage.job_id);
  db.sqlite.prepare("UPDATE jobs SET status='running' WHERE id=?").run(jobId);
  const job = repos.jobs.get(jobId)!;
  const now = () => new Date().toISOString();
  const workspacePath = await storage.resolveExisting(job.workspaceRelativePath);
  const declarations = await adapter.collectArtifacts({
    moduleId: job.moduleId, job, storageRoot: storage.root, workspacePath, now,
    abortSignal: new AbortController().signal, emit: async () => {},
    step: {
      id: "fixture-step", jobId, ordinal: 0, stepKey: String(stage.kind), name: String(stage.kind),
      status: "succeeded", progress: 1, processId: null, processGroupId: null, exitCode: 0,
      startedAt: null, finishedAt: null, error: null,
    },
  });
  const runner = new JobRunner(repos, new ModuleRegistry(), storage, new SafeProcessRunner());
  await runner["publish"](job, {
    title: "Synthetic parser fixture", summary: { diagnostic: true }, data: { diagnostic: true, eligible: false },
    parserId: job.moduleId, parserVersion: "1", artifactRoles: declarations.map(({ role }) => role),
  }, declarations, workspacePath, () => {});
  const resultId = repos.jobs.get(jobId)!.resultId!;
  const refs = repos.artifacts.listJob(jobId).filter(artifact => artifact.resultId === resultId).map(artifact => ({
    sourceJobId: jobId, resultId, artifactId: artifact.id, relativePath: artifact.relativePath,
    sha256: artifact.sha256, sizeBytes: artifact.sizeBytes,
  }));
  expect(await workflows.finish(owner, workflow.id, String(stage.id), refs, storage)).toBe(true);
}

async function measuredWorkflow(fixture: PreparationFixture, python: string, cellName: string) {
  const workflow = await fixture.createWorkflow({ cellName, generationMode: "routed" });
  const { db, repos, storage, workflows, owner } = fixture;
  const [, modelStage, , , charStage] = workflows.stages(owner, workflow.id);
  const modelWorkspace = await storage.createWorkspace(String(modelStage!.job_id));
  const charWorkspace = await storage.createWorkspace(String(charStage!.job_id));
  const sourceModel = path.join(modelWorkspace, "output/model-variant", modelEntry);
  const modelContent = ".lib tt\n* portable synthetic model bytes\n.endl tt\n";
  await mkdir(path.dirname(sourceModel), { recursive: true });
  await writeFile(sourceModel, modelContent);
  const modelFiles = [{ path: modelEntry, sha256: hash(modelContent), sourceSha256: hash(modelContent) }];
  const sources = workflow.identity.sourceHashes;
  await writeFile(path.join(path.dirname(sourceModel), "variant-manifest.json"), JSON.stringify({
    schemaVersion: "acg.sky130.nfet-vth0-variant.v1", sourceInventorySha256: sources.modelSourceInventory,
    writerSha256: sources.modelVariantWriter, scale: workflow.identity.variables.vth0Scale,
    files: modelFiles, closureSha256: hash(JSON.stringify(modelFiles)),
  }));
  const charModel = path.join(charWorkspace, "input/model", modelEntry);
  await mkdir(path.dirname(charModel), { recursive: true });
  await copyFile(sourceModel, charModel);
  await copyFile(workflow.files.gds!, path.join(charWorkspace, "input/cell.gds"));
  await copyFile(workflow.files.lef!, path.join(charWorkspace, "input/cell.lef"));
  await exec(python, ["-I", "-B", "-c", synthesize, scripts, charWorkspace, workflow.masterName, modelEntry, modelSection], { timeout: 10_000 });

  const outcomes = new AcgBridgeOutcomeService(repos, storage, new AcgCellRegistry(db, repos, storage));
  // Collection reads completed fixture outputs without invoking native tools.
  const bindings = {} as AcgCharBindings;
  db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='running' WHERE id=?").run(workflow.id);
  db.sqlite.prepare("UPDATE acg_cellgen_stages SET status='preparing' WHERE id IN (?,?)").run(modelStage!.id, charStage!.id);
  await publishCollected(fixture, workflow, createAcgModelVariantRuntime(bindings, repos, storage, outcomes), modelStage!);
  await publishCollected(fixture, workflow, createAcgCharRuntime(bindings, repos, storage, outcomes), charStage!);
  expect(workflows.get(owner, workflow.id)?.status).toBe("awaiting-qualification");
  return workflow.id;
}

async function setup() {
  const f = await createCandidatePreparationFixture();
  fixtures.push(f);
  const python = await ref(await realpath("/usr/bin/python3"));
  const parserSources = {
    measuredCharacterization: await ref(path.join(scripts, "measured_characterization_v1.py")),
    bridge: await ref(path.join(scripts, "char_bridge.py")),
    scanLibchar: await ref(path.join(scripts, "../dtco/scan_libchar.py")),
  };
  const workflowIds = [await measuredWorkflow(f, python.path, "inv"), await measuredWorkflow(f, python.path, "buf")];
  const selection = await resolveCandidateWorkflowInputs(f.repos, f.storage, f.owner, workflowIds, f.nativeProfiles);
  const masterNames = selection.cells.map(cell => cell.masterName).sort();
  const texts = await Promise.all(selection.cells.map(async cell => readFile(cell.liberty.path, "utf8")));
  const secondCell = texts[1]!.indexOf("  cell (");
  const merged = texts[0]!.slice(0, texts[0]!.lastIndexOf("}")) + texts[1]!.slice(secondCell);
  const complete = await f.writeAsset("selected.lib", merged);
  const uncovered = await f.writeAsset("selected-with-baseline.lib", merged.slice(0, merged.lastIndexOf("}")) +
    "  cell (retained_unmeasured) { area : 1; }\n}\n");
  const outputRoot = path.join(f.root, "characterization-registry");
  await mkdir(outputRoot);
  const authority = { parserSources, processCorner: condition.processCorner, modelSection };
  return { f, python, workflowIds, selection, masterNames, complete, uncovered, outputRoot, authority };
}

async function replay(
  fixture: Awaited<ReturnType<typeof setup>>, selected: AcgPairFile,
  registry: AcgPairFile, capability: { kind: string; records: string[] },
) {
  const { f, python, selection } = fixture;
  const verifierSources = await Promise.all([
    "research_admission.py", "support_role_materializer_v2.py", "support_role_resolver.py", "research_physical_registry.py",
  ].map(name => ref(path.join(scripts, name))));
  const fixed = await f.writeAsset("common", "immutable fixture common input");
  const branches = {
    reference: { liberty: selection.cells[0]!.liberty, lef: selection.cells[0]!.lef },
    treatment: { liberty: selected, lef: selection.cells[1]!.lef },
  };
  const plan = await f.writeAsset("paired.json", JSON.stringify({
    schemaVersion: "acg.paired-ibex-plan.v1",
    common: { rtl: fixed, sdc: fixed, toolchain: fixed, flow: fixed, technology: fixed, gds: fixed, masterList: fixed, activity: fixed },
    branches,
  }));
  const { cell_height_tracks, pin_access_count, pin_offset_phase, tx_arrangement, vth0Scale } = selection.variables;
  const vector = await f.writeAsset("vector.json", JSON.stringify({
    schemaVersion: "acg.research-architecture-vector.v1", planSha256: plan.sha256,
    parameters: { heightTracks: cell_height_tracks, accessCount: pin_access_count, accessPhase: pin_offset_phase,
      arrangement: tx_arrangement, nfetVth0Scale: vth0Scale },
  }));
  const admission = await f.writeAsset("admission.json", JSON.stringify({
    schemaVersion: "acg.paired-research-admission.v1",
    plan, verifierSources, policies: { technologyLef: fixed, rolePolicy: fixed, flowPolicy: fixed },
    scope: { kind: "fixed-research-vector", vector, condition, placement: { orientations: ["R0"], trackPhase: "fixed" } },
    branches: {
      reference: { ...branches.reference, capabilities: {} },
      treatment: { ...branches.treatment, capabilities: { measuredCharacterization: capability } },
    },
  }));
  return verifyResearchAdmission(plan, { admission, python, verifier: verifierSources[0]!, characterizationRegistry: registry });
}

const measured = (report: Awaited<ReturnType<typeof replay>>, branch: "reference" | "treatment") =>
  report.checks.find(check => check.branch === branch && check.capability === "measuredCharacterization");

it("publishes runtime artifacts and replays all treatment masters through authoritative admission", async () => {
  const fixture = await setup();
  const { selection, complete, uncovered, authority, outputRoot, masterNames } = fixture;
  for (const cell of selection.cells) {
    expect(cell.evidence.modelFiles).toHaveLength(1);
    const report = JSON.parse(await readFile(cell.evidence.characterization.path, "utf8"));
    expect(report.artifacts.gds.path).not.toBe(cell.gds.path);
    expect(report.artifacts.gds.sha256).toBe(cell.gds.sha256);
    expect(report.artifacts.scanLibcharLiberty.path).not.toBe(cell.liberty.path);
    expect(report.artifacts.scanLibcharLiberty.sha256).toBe(cell.liberty.sha256);
    expect(cell.evidence.directLiberty?.sha256).toBe(report.artifacts.directPathLiberty.sha256);
  }
  const build = (selectedLiberty: AcgPairFile) => buildCandidateCharacterizationRegistry({
    selection, selectedLiberty, condition, authority, outputRoot, active: () => true,
  });
  const built = await build(complete);
  expect(built.missingWorkflowIds).toEqual([]);
  expect(built.capability?.records).toHaveLength(2);
  const verified = await replay(fixture, complete, built.registry, built.capability!);
  expect(verified.available).toBe(false);
  expect(measured(verified, "reference")).toMatchObject({ status: "missing", reason: "candidate-bound evidence absent" });
  expect(measured(verified, "treatment")).toMatchObject({
    status: "pass",
    proof: { masters: masterNames, metricCount: 80, measurements: [{ metricCount: 40 }, { metricCount: 40 }] },
  });

  const partial = await build(uncovered);
  const incomplete = await replay(fixture, uncovered, partial.registry, partial.capability!);
  expect(measured(incomplete, "treatment")).toMatchObject({
    status: "missing", reason: "selected Liberty measurements absent: retained_unmeasured",
  });
});

it("requires the installed characterization parser sources with their pinned bytes", async () => {
  const { f, selection, complete, authority, outputRoot } = await setup();
  const build = (bridge: AcgPairFile) => buildCandidateCharacterizationRegistry({
    selection, selectedLiberty: complete, condition, outputRoot, active: () => true,
    authority: { ...authority, parserSources: { ...authority.parserSources, bridge } },
  });
  await expect(build({ ...authority.parserSources.bridge, sha256: "0".repeat(64) })).rejects.toThrow();
  const otherPath = await f.writeAsset("copied-char-bridge.py", await readFile(authority.parserSources.bridge.path));
  expect(otherPath.sha256).toBe(authority.parserSources.bridge.sha256);
  await expect(build(otherPath)).rejects.toThrow(/source is not installed/);
});

it("inherits only unchanged administrator-measured baseline cells into the final treatment library", async () => {
  const fixture = await setup();
  const { f, selection, complete, authority, outputRoot, masterNames } = fixture;
  const [baselineCell, addedCell] = selection.cells;
  const baselineLiberty = baselineCell!.liberty;
  const common = { condition, authority, outputRoot, active: () => true };
  const baseline = await buildCandidateCharacterizationRegistry({
    ...common, selection: { ...selection, cells: [baselineCell!] }, selectedLiberty: baselineLiberty,
  });
  const originalBytes = await readFile(baseline.registry.path, "utf8");
  const [original] = JSON.parse(originalBytes).records;
  const inherit = (selectedLiberty: AcgPairFile, current = { ...selection, cells: [addedCell!] }) =>
    buildCandidateCharacterizationRegistry({
      ...common, selection: current, selectedLiberty, baselineLiberty, existingRegistry: baseline.registry,
    });

  const inherited = await inherit(complete);
  const ids = inherited.capability!.records;
  expect(ids).toHaveLength(2);
  const registry = JSON.parse(await readFile(inherited.registry.path, "utf8"));
  expect(registry.records.find((record: { id: string }) => record.id === original.id)).toEqual(original);
  expect(registry.records.find((record: { id: string }) => record.id === ids[0])).toEqual({
    ...original, id: ids[0], selectedLiberty: complete,
  });
  expect(await readFile(baseline.registry.path, "utf8")).toBe(originalBytes);
  expect(measured(await replay(fixture, complete, inherited.registry, inherited.capability!), "treatment"))
    .toMatchObject({ status: "pass", proof: { masters: masterNames, metricCount: 80 } });

  const replacement = await inherit(complete, selection);
  expect(replacement.capability!.records).toHaveLength(2);
  expect(replacement.capability!.records.every(id => id.startsWith("workflow-"))).toBe(true);

  const originalLiberty = await readFile(complete.path, "utf8");
  const bodyChanged = originalLiberty.replace(
    "cell (" + baselineCell!.masterName + ") {\n    area : 2;",
    "cell (" + baselineCell!.masterName + ") {\n    area : 3;",
  );
  expect(bodyChanged).not.toBe(originalLiberty);
  const changed = await f.writeAsset("changed-body.lib", bodyChanged);
  const bodyResult = await inherit(changed);
  expect(bodyResult.capability!.records).toEqual([expect.stringMatching(/^workflow-/)]);
  expect(measured(await replay(fixture, changed, bodyResult.registry, bodyResult.capability!), "treatment"))
    .toMatchObject({ status: "missing", reason: "selected Liberty measurements absent: " + baselineCell!.masterName });

  const contextChanged = originalLiberty.replace('time_unit : "1ns"', 'time_unit : "1ps"');
  expect(contextChanged).not.toBe(originalLiberty);
  const changedContext = await f.writeAsset("changed-context.lib", contextChanged);
  const contextResult = await inherit(changedContext);
  expect(contextResult.capability!.records).toEqual([expect.stringMatching(/^workflow-/)]);
});
