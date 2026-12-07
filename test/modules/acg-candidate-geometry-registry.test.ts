import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, readFile, realpath, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { afterEach, expect, it } from "vitest";
import { ModuleRegistry } from "../../server/app/modules/registry.ts";
import { SafeProcessRunner } from "../../server/app/process/safeProcess.ts";
import { AcgBridgeOutcomeService } from "../../server/modules/acgCellgen/bridgeOutcome.ts";
import { buildCandidateGeometryRegistry } from "../../server/modules/acgCellgen/candidateGeometryRegistry.ts";
import { resolveCandidateWorkflowInputs } from "../../server/modules/acgCellgen/candidateWorkflowInputs.ts";
import { createAcgLefRuntime } from "../../server/modules/acgCellgen/lefRuntime.ts";
import type { AcgNativeBindings } from "../../server/modules/acgCellgen/nativePlan.ts";
import { createAcgPvRuntime } from "../../server/modules/acgCellgen/pvRuntime.ts";
import { AcgCellRegistry } from "../../server/modules/acgCellgen/registry.ts";
import { JobRunner } from "../../server/worker/runner.ts";
import type { AcgPairFile } from "../../shared/contracts/acgPairedIbex.ts";
import type { ModuleAdapterV1, StepExecutionContextV1 } from "../../shared/contracts/v1.ts";
import { candidateLiberty, createCandidatePreparationFixture } from "./acg-candidate-preparation-fixture.ts";

const exec = promisify(execFile);
const hash = (bytes: string | Buffer) => createHash("sha256").update(bytes).digest("hex");
const condition = { processCorner: "TT", temperatureC: 25, vddV: 1.8, vssV: 0 };
const scripts = fileURLToPath(new URL("../../scripts/acg_cellgen/", import.meta.url));
const parserSource = async (name: string): Promise<AcgPairFile> => {
  const file = path.join(scripts, name);
  return { path: file, sha256: hash(await readFile(file)) };
};
const macro = (master: string) => [
  "MACRO " + master, "  PIN A", "    DIRECTION INPUT ;", "  END A",
  "  PIN Y", "    DIRECTION OUTPUT ;", "  END Y", "END " + master, "",
].join("\n");

type Fixture = Awaited<ReturnType<typeof createCandidatePreparationFixture>>;
const fixtures: Fixture[] = [];
afterEach(async () => { await Promise.all(fixtures.splice(0).map(fixture => fixture.cleanup())); });

async function setup(options: { supported?: boolean; xmlContainsMarker?: boolean } = {}) {
  const f = await createCandidatePreparationFixture();
  fixtures.push(f);
  const { db, owner, repos, root, storage, workflows } = f;
  const workflow = await f.createWorkflow({ generationMode: "routed" });
  const { id, masterName, identity } = workflow;
  const outputs = { gds: await readFile(workflow.files.gds!), lef: macro(masterName) };
  const netlist = ".subckt " + identity.cellName + " A Y\n.ends " + identity.cellName + "\n";
  const outcomes = new AcgBridgeOutcomeService(repos, storage, new AcgCellRegistry(db, repos, storage));
  const pdkRoot = path.join(root, "synthetic-pdk");
  const bindings = { pdkRoot } as AcgNativeBindings;

  async function publish(
    stageName: "lef" | "pv", adapter: ModuleAdapterV1, files: Record<string, string | Buffer>,
  ) {
    const stage = workflows.stages(owner, id).find(row => row.kind === stageName)!;
    const initialJob = repos.jobs.get(String(stage.job_id))!;
    const workspacePath = await storage.createWorkspace(initialJob.id);
    for (const [relative, value] of Object.entries(files)) {
      const file = path.join(workspacePath, relative);
      await mkdir(path.dirname(file), { recursive: true });
      await writeFile(file, value);
    }
    const manifest = {
      ...initialJob.inputManifest,
      files: Object.entries(files).filter(([relative]) => relative.startsWith("input/"))
        .map(([relative, value]) => ({ relativePath: relative.slice(6), sha256: hash(value) })),
    };
    db.sqlite.prepare("UPDATE jobs SET status='running',input_manifest_json=?,parameters_json=? WHERE id=?")
      .run(JSON.stringify(manifest), JSON.stringify({ ...initialJob.parameters, acgCellgenIdentity: identity }), initialJob.id);
    db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='running' WHERE id=?").run(id);
    db.sqlite.prepare("UPDATE acg_cellgen_stages SET status='preparing' WHERE id=?").run(String(stage.id));
    const job = repos.jobs.get(initialJob.id)!;
    const context: StepExecutionContextV1 = {
      job, workspacePath, moduleId: job.moduleId, storageRoot: storage.root,
      now: () => new Date().toISOString(), abortSignal: new AbortController().signal, emit: async () => {},
      step: {
        id: "fixture-step", jobId: job.id, ordinal: 0, stepKey: stageName, name: stageName,
        status: "succeeded", progress: 1, processId: null, processGroupId: null, exitCode: 0,
        startedAt: null, finishedAt: null, error: null,
      },
    };
    const parsed = await adapter.parseResult(context);
    const declarations = await adapter.collectArtifacts(context);
    const runner = new JobRunner(repos, new ModuleRegistry(), storage, new SafeProcessRunner());
    await runner["publish"](job, parsed, declarations, workspacePath, () => {});
    const resultId = repos.jobs.get(job.id)!.resultId!;
    const refs = repos.artifacts.listJob(job.id).filter(artifact => artifact.resultId === resultId).map(artifact => ({
      sourceJobId: job.id, resultId, artifactId: artifact.id, relativePath: artifact.relativePath,
      sha256: artifact.sha256, sizeBytes: artifact.sizeBytes,
    }));
    expect(await workflows.finish(owner, id, String(stage.id), refs, storage)).toBe(true);
  }

  if (options.supported !== false) {
    const generation = await readFile(workflow.files.generation!);
    const lefInputs = {
      "input/lef-request.json": "{}",
      "input/cell.gds": outputs.gds,
      "input/generation.json": generation,
      "input/cell.sp": netlist,
      "input/lef-layer-map.json": "lefLayerMap",
      "input/lef-writer.py": "lefWriter",
      "input/lef-profile.json": "lefProfile",
    };
    const lefEvidence = {
      schemaVersion: "acg.lef.evidence.v1", topcell: masterName, subckt: identity.cellName,
      requestSha256: hash(lefInputs["input/lef-request.json"]), gdsSha256: hash(outputs.gds),
      manifestSha256: hash(generation), netlistSha256: hash(netlist), lefSha256: hash(outputs.lef),
      layerMapSha256: hash(lefInputs["input/lef-layer-map.json"]), writerSha256: hash(lefInputs["input/lef-writer.py"]),
      pinDirections: { A: "INPUT", Y: "OUTPUT" },
    };
    await publish("lef", createAcgLefRuntime(bindings, repos, storage, outcomes), {
      ...lefInputs, "output/lef/cell.lef": outputs.lef, "output/lef/evidence.json": JSON.stringify(lefEvidence),
    });
    const deckPath = path.join(pdkRoot, "libs.tech/klayout/drc/sky130A_mr.drc");
    const mr = "# synthetic MR deck";
    const feol = "# synthetic FEOL deck";
    await mkdir(path.dirname(deckPath), { recursive: true });
    await writeFile(deckPath, mr);
    const inventory = await f.writeAsset("pdk-inventory.json", JSON.stringify({
      schemaVersion: "acg.pdk.inventory.v1", files: { "drc/sky130A_mr.drc": hash(mr) },
    }));
    const outputsDirectory = "output/pv/";
    const pvExtras = Object.fromEntries(
      ["reference.klayout.sp", "drc-coverage.json", "lvs.lvsdb", "extracted.klayout.sp", "lvs.log"]
        .map(name => [outputsDirectory + name, "synthetic contents for " + name]),
    );
    const names = ["sky130A_mr", "sky130A_feol"];
    const reports = names.map((name,index) =>
      `<report-database><top-cell>${masterName}</top-cell><generator>${name}</generator>` +
      "<categories><category><name>nwell.1</name></category></categories>" +
      (index === 0 && options.xmlContainsMarker ? "<items><item/></items>" : "<items/>") +
      "</report-database>",
    );
    const deckSummary = names.map((name, index) => ({
      id: name, status: "PASS", marker_count: 0, groups: ["FEOL", "BEOL", "OFFGRID"],
      deck_sha256: hash(index === 0 ? mr : feol), report_sha256: hash(reports[index]!),
      report: "/work/output/pv/" + name + ".lyrdb",
    }));
    const pvSummary = {
      schema_version: 2, topcell: masterName, pass: true, overall_status: "PASS",
      input_sha256: { "/work/input/cell.gds": hash(outputs.gds), "/work/input/cell.sp": hash(netlist) },
      output_sha256: Object.fromEntries(Object.entries(pvExtras).map(([file, value]) => ["/work/" + file, hash(value)])),
      drc: { pass: true, gds_sha256: hash(outputs.gds), coverage_schema: "sky130.open-pdk-drc.v2", decks: deckSummary },
      lvs: {
        pass: true, status: "PASS", exit_code: 0,
        named_ports: { pass: true, expected: ["A", "Y"], missing: [], extra: [], disconnected: [] },
        pin_bindings: {
          pass: true, policy: "exact top port correspondence; symmetric alternate mappings fail closed",
          mismatches: [], pairs: [["A", "A", "Match"], ["Y", "Y", "Match"]],
        },
      },
    };
    await publish("pv", createAcgPvRuntime(bindings, inventory, repos, storage, outcomes), {
      ...pvExtras, "input/cell.gds": outputs.gds, "input/cell.sp": netlist, "input/decks/sky130A-feol.lydrc": feol,
      "output/pv/pv_summary.json": JSON.stringify(pvSummary),
      ...Object.fromEntries(names.map((name, index) => [outputsDirectory + name + ".lyrdb", reports[index]!])),
    });
  }

  const selection = await resolveCandidateWorkflowInputs(repos, storage, owner, [id], f.nativeProfiles);
  const authority = {
    parserSources: {
      geometry: await parserSource("research_workflow_physical_v1.py"),
      gds: await parserSource("common_gds_assembly.py"),
      gdsInputs: await parserSource("physical_bringup_prepare.py"),
      resolver: await parserSource("support_role_resolver.py"),
      officialLibrary: await parserSource("official_library_source_v1.py"),
    },
  };
  const selectedGds = await f.writeAsset("selected.gds", outputs.gds);
  const selectedLef = await f.writeAsset("selected.lef", outputs.lef);
  const selectedLiberty = await f.writeAsset("selected.lib", candidateLiberty([masterName]));
  const input = {
    selection, selectedGds, selectedLef, selectedLiberty, authority, outputRoot: path.join(root, "geometry-registry"), active: () => true,
  };
  async function replay(
    built: Awaited<ReturnType<typeof buildCandidateGeometryRegistry>>,
    masters = [masterName],
    gds = selectedGds,
    lef = selectedLef,
    liberty = selectedLiberty,
    branch: "reference" | "treatment" = "treatment",
  ) {
    const plan = { common: { gds }, branches: { [branch]: { lef, liberty } } };
    const code = [
      "import json, sys", "sys.path.insert(0, sys.argv[1])",
      "from research_workflow_physical_v1 import selected_geometry",
      "request, plan, branch, masters, registry, scope = json.loads(sys.argv[2])",
      "print(json.dumps(selected_geometry(request, plan, branch, masters, registry, scope)))",
    ].join("\n");
    const capability = branch === "reference" ? built.referenceCapability : built.capability;
    const result = await exec(await realpath("/usr/bin/python3"), [
      "-I", "-B", "-c", code, scripts, JSON.stringify([capability, plan, branch, masters, built.registry, { condition }]),
    ], { timeout: 10_000 });
    return JSON.parse(result.stdout);
  }
  return { f, input, replay, id, masterName };
}

it("publishes LEF and PV runtime artifacts, resolves their owner workflow and replays selected geometry", async () => {
  const { f, input, replay, masterName } = await setup();
  const built = await buildCandidateGeometryRegistry(input);
  expect(built.missingWorkflowIds).toEqual([]);
  expect(built.capability?.records).toHaveLength(1);
  expect(await replay(built)).toMatchObject({
    kind: "workflow-physical.v1", masters: [masterName],
    records: [{ origin: "workflow-pv", facts: { ports: ["A", "Y"], drcMarkerCounts: [0, 0] } }],
  });
  expect(await buildCandidateGeometryRegistry({ ...input, existingRegistry: built.registry })).toEqual(built);

  const uncoveredMaster = "unproven_baseline";
  const { commonGds } = await f.createLibraryAssets([masterName, uncoveredMaster]);
  const largerLef = await f.writeAsset("larger.lef", macro(masterName) + macro(uncoveredMaster));
  const partial = await buildCandidateGeometryRegistry({ ...input, selectedGds: commonGds, selectedLef: largerLef });
  await expect(replay(partial, [masterName, uncoveredMaster], commonGds, largerLef))
    .rejects.toThrow(/physical coverage absent: unproven_baseline/);
}, 20_000);

it("reports missing supported PV evidence and rejects changed source bytes", async () => {
  const { input, id } = await setup({ supported: false });
  const built = await buildCandidateGeometryRegistry(input);
  expect(built).toMatchObject({ capability: null, missingWorkflowIds: [id] });
  await writeFile(input.selection.cells[0]!.evidence.drcReports[0]!.path, "tampered DRC contents");
  await expect(buildCandidateGeometryRegistry(input)).rejects.toThrow(/hash differs/);
});

it("replays the actual XML even when the successful producer summary reports zero markers", async () => {
  const { input, replay } = await setup({ xmlContainsMarker: true });
  const built = await buildCandidateGeometryRegistry(input);
  await expect(replay(built)).rejects.toThrow(/actual DRC XML is invalid or contains markers/);
});

it("keeps official source records intact and inherits only unchanged, selected baseline masters", async () => {
  const { f, input, replay, masterName } = await setup();
  const retainedMaster = "official_retained";
  const excludedMaster = "official_not_selected";
  const sourceMasters = [masterName, retainedMaster, excludedMaster];
  const selectedMasters = [masterName, retainedMaster];
  const sourceAssets = await f.createLibraryAssets(sourceMasters);
  const sourceGds = await f.writeAsset("official-source.gds", await readFile(sourceAssets.commonGds.path));
  const { commonGds } = await f.createLibraryAssets([...sourceMasters, "additional_treatment_structure"]);
  expect(commonGds.sha256).not.toBe(sourceGds.sha256);
  const officialLiberty = (masters: string[]) => [
    'library("official_fixture") {',
    'time_unit : "1ns";', 'voltage_unit : "1V";', 'current_unit : "1mA";', 'capacitive_load_unit(1,pf);',
    "nom_voltage : 1.8;", "nom_temperature : 25;",
    ...masters.map(name => '  cell("' + name + '") { area : 1; }'),
    "}", "",
  ].join("\n");
  const sourceLef = await f.writeAsset("official-source.lef", sourceMasters.map(macro).join(""));
  const sourceLiberty = await f.writeAsset("official-source.lib", officialLiberty(sourceMasters));
  const inventory = await f.writeAsset("official-pdk-inventory.json", JSON.stringify({ version: "fixture" }));
  const original = {
    id: "official-reference", kind: "official-library-provenance.v1", branch: "reference",
    selectedGds: sourceGds, selectedLef: sourceLef, selectedLiberty: sourceLiberty,
    expected: {
      masters: sourceMasters, sourceGds: [sourceGds], sourceLef, sourceLiberty, condition,
      pdk: { provider: "SkyWater SKY130 hd", version: "fixture", upstreamCommit: "a".repeat(40), inventory },
    },
  };
  const registryText = JSON.stringify({
    schemaVersion: "acg.platform-workflow-physical-registry.v1",
    parserSources: input.authority.parserSources, records: [original],
  });
  const existingRegistry = await f.writeAsset("official-geometry.json", registryText);
  const selectedLef = await f.writeAsset("treatment.lef", selectedMasters.map(macro).join(""));
  const selectedLiberty = await f.writeAsset("treatment.lib", officialLiberty(selectedMasters));
  const request = { ...input, selectedGds: commonGds, selectedLef, selectedLiberty, existingRegistry };
  const built = await buildCandidateGeometryRegistry(request);
  const { records } = JSON.parse(await readFile(built.registry.path, "utf8"));
  const [officialId, workflowId] = built.capability!.records;
  expect(records.find((record: { id: string }) => record.id === original.id)).toEqual(original);
  expect(built.referenceCapability?.records).toHaveLength(1);
  const [referenceId] = built.referenceCapability!.records;
  expect(records.find((record: { id: string }) => record.id === referenceId)).toEqual({
    ...original, id: referenceId, selectedGds: commonGds,
  });
  expect(await replay(built, sourceMasters, commonGds, sourceLef, sourceLiberty, "reference")).toMatchObject({
    masters: [...sourceMasters].sort(),
    records: [{ origin: "official-library-provenance.v1", facts: { measurementPerformed: false } }],
  });
  expect(await buildCandidateGeometryRegistry({ ...request, existingRegistry: built.registry })).toEqual(built);
  expect(records.find((record: { id: string }) => record.id === officialId)).toMatchObject({
    kind: original.kind, branch: "treatment", selectedGds: commonGds, selectedLef, selectedLiberty,
    expected: { masters: [retainedMaster] },
  });
  expect(workflowId).toMatch(/^workflow-/);
  expect(await readFile(existingRegistry.path, "utf8")).toBe(registryText);
  expect(await replay(built, selectedMasters, commonGds, selectedLef, selectedLiberty)).toMatchObject({
    masters: [...selectedMasters].sort(),
    records: [
      { origin: "official-library-provenance.v1", masters: [retainedMaster], facts: { measurementPerformed: false } },
      { origin: "workflow-pv", masters: [masterName], facts: { drcMarkerCounts: [0, 0] } },
    ],
  });

  const changed = officialLiberty(selectedMasters).replace(
    'cell("' + retainedMaster + '") { area : 1;', 'cell("' + retainedMaster + '") { area : 2;',
  );
  const changedLiberty = await f.writeAsset("changed-treatment.lib", changed);
  const mismatched = await buildCandidateGeometryRegistry({ ...request, selectedLiberty: changedLiberty });
  await expect(replay(mismatched, selectedMasters, commonGds, selectedLef, changedLiberty))
    .rejects.toThrow(/official cell changed/);
}, 20_000);
