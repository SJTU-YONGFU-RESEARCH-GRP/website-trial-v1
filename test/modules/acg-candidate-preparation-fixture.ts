import { createHash, randomUUID } from "node:crypto";
import { chmod, mkdir, mkdtemp, readFile, readdir, realpath, rm, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";
import path from "node:path";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { StorageService } from "../../server/app/storage/storage.ts";
import { AcgWorkflowRepository } from "../../server/modules/acgCellgen/workflowRepository.ts";
import type { AcgCellgenIdentity } from "../../shared/contracts/acgCellgen.ts";
import type { AcgPairFile } from "../../shared/contracts/acgPairedIbex.ts";
import type { DtcoPipelineArtifactRef } from "../../shared/contracts/dtcoPipeline.ts";
import type { ModuleId, ResultRecordV1 } from "../../shared/contracts/v1.ts";

const sha = (bytes: string | Buffer) => createHash("sha256").update(bytes).digest("hex");
const profile = "sky130-legacy" as const;
const commonSources = [
  "pdkInventory", "pvDriver", "pvTopCheck", "pvFeolDeck", "lefWriter", "lefLayerMap",
  "lefProfile", "modelSourceInventory", "modelVariantWriter", "generationRules",
];
const stageRoles = [
  ["generation", "gds"], ["modelVariant"], ["lef", "lefEvidence"],
  ["pv", "drc-report-1", "drc-report-2"], ["characterization", "liberty"],
];

export function candidateLiberty(masters: string[], logic = "A"): string {
  return [
    'library("fixture") {',
    '  time_unit : "1ns"; voltage_unit : "1V"; current_unit : "1mA"; capacitive_load_unit(1,pf);',
    ...masters.map(master => `  cell("${master}") { area : 1; pin(A) { direction : input; } pin(Y) { direction : output; function : "${logic}"; } }`),
    "}",
  ].join("\n") + "\n";
}

export function candidateLef(masters: string[], site = "core"): string {
  return [
    "VERSION 5.8 ;",
    "UNITS DATABASE MICRONS 1000 ; END UNITS",
    ...masters.flatMap(master => [
      `MACRO ${master}`,
      " CLASS CORE ;",
      ` SITE ${site} ;`,
      " SIZE 1 BY 2 ;",
      " PIN A DIRECTION INPUT ; PORT LAYER metal1 ; RECT 0 0 1 1 ; END END A",
      `END ${master}`,
    ]),
    "END LIBRARY",
  ].join("\n") + "\n";
}

function gdsRecord(kind: number, type: number, data = Buffer.alloc(0)): Buffer {
  const record = Buffer.alloc(4 + data.length);
  record.writeUInt16BE(record.length);
  record[2] = kind;
  record[3] = type;
  data.copy(record, 4);
  return record;
}

function gdsReal(value: number): Buffer {
  let exponent = 64;
  while (value < 1 / 16) {
    value *= 16;
    exponent--;
  }
  while (value >= 1) {
    value /= 16;
    exponent++;
  }
  const bytes = Buffer.alloc(8);
  bytes[0] = exponent;
  bytes.writeUIntBE(Math.floor(value * 2 ** 48), 1, 6);
  bytes[7] = Math.floor(value * 2 ** 56) % 256;
  return bytes;
}

function syntheticGds(masters: string[]): Buffer {
  const coordinates = [0, 0, 100, 0, 100, 100, 0, 100, 0, 0];
  const xy = Buffer.alloc(coordinates.length * 4);
  coordinates.forEach((coordinate, index) => xy.writeInt32BE(coordinate, index * 4));
  const structures = masters.flatMap(master => {
    const name = Buffer.from(master.length % 2 ? master + "\0" : master, "ascii");
    return [
      gdsRecord(5, 2, Buffer.alloc(24)), gdsRecord(6, 6, name),
      gdsRecord(8, 0), gdsRecord(13, 2, Buffer.from([0, 1])), gdsRecord(14, 2, Buffer.alloc(2)),
      gdsRecord(16, 3, xy), gdsRecord(17, 0), gdsRecord(7, 0),
    ];
  });
  return Buffer.concat([
    gdsRecord(0, 2, Buffer.from([0, 3])), gdsRecord(1, 2, Buffer.alloc(24)), gdsRecord(2, 6, Buffer.from("LB")),
    gdsRecord(3, 5, Buffer.concat([gdsReal(0.00025), gdsReal(0.00025e-6)])), ...structures, gdsRecord(4, 0),
  ]);
}

export async function candidateGdsConfiguration(baselineGds: AcgPairFile[]) {
  const scripts = fileURLToPath(new URL("../../scripts/acg_cellgen/", import.meta.url));
  const names = [
    "common_gds_assembly.py", "common_gds_audit.py", "physical_bringup_prepare.py",
    "support_role_resolver.py", "latch_row_pair.py",
  ];
  const pin = async (file: string) => ({ path: file, sha256: sha(await readFile(file)) });
  const python = await pin(await realpath("/usr/bin/python3"));
  const sources = await Promise.all(names.map(name => pin(path.join(scripts, name))));
  return { baselineGds, python, sources, timeoutMs: 10000 };
}

async function removeFixtureDirectory(dir: string): Promise<void> {
  await chmod(dir, 0o700);
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) await removeFixtureDirectory(path.join(dir, entry.name));
  }
  await rm(dir, { recursive: true, force: true });
}

export async function createCandidatePreparationFixture() {
  const root = await mkdtemp(path.join(tmpdir(), "candidate-preparation-"));
  const dbPath = path.join(root, "eda.sqlite");
  const db = new EdaDatabase(dbPath);
  db.migrate();
  const repos = makeRepositories(db);
  const storage = new StorageService(path.join(root, "storage"));
  await storage.initialize();

  const user = (username: string, allowedModules: ModuleId[] = ["acg", "dtco"]) =>
    repos.users.create({ username, password: "fixture test password", allowedModules }).id;
  const owner = user("candidate-owner");
  const other = user("candidate-other");
  const workflows = new AcgWorkflowRepository(repos);
  const nativeProfiles: Record<string, AcgPairFile> = {};
  const assetDirectory = path.join(root, "assets");
  await mkdir(assetDirectory);

  async function writeAsset(name: string, content: string | Buffer): Promise<AcgPairFile> {
    const file = path.join(assetDirectory, name);
    await writeFile(file, content);
    return { path: file, sha256: sha(content) };
  }

  async function createWorkflow({
    cellName = "inv",
    masterName = "physical_" + cellName,
    ownerId = owner,
    generationMode = "legacy",
  }: {
    cellName?: string;
    masterName?: string;
    ownerId?: string;
    generationMode?: "legacy" | "routed" | "routed-failed" | "routed-unverified";
  } = {}) {
    const identity: AcgCellgenIdentity = {
      profile,
      cellName,
      variables: {
        cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1,
      },
      controls: {
        cell_height_tracks: "unavailable", pin_access_count: "unavailable", pin_offset_phase: "unavailable",
        tx_arrangement: "unavailable", vth0Scale: "unavailable",
      },
      imageDigest: sha("image"),
      nativeProfileSha256: sha("profile"),
      sourceHashes: Object.fromEntries(commonSources.map(source => [source, sha(source)])),
    };
    const netlist = await writeAsset(`${cellName}.sp`, `.subckt ${cellName} A Y\n.ends ${cellName}\n`);
    const config = await writeAsset(`${cellName}.json`, JSON.stringify({ cellName }));
    const rules = await writeAsset("generation.rules", "generationRules");
    Object.assign(identity.sourceHashes, { netlist: netlist.sha256, generationConfig: config.sha256 });
    const nativeProfile = await writeAsset(`${cellName}-${randomUUID()}-profile.json`, JSON.stringify({
      schemaVersion: "acg.native-profile.v1",
      profile,
      referenceScale: 1,
      substrate: "VSS",
      generation: { netlist, config, rules },
    }));
    identity.nativeProfileSha256 = nativeProfile.sha256;
    nativeProfiles[nativeProfile.sha256] = nativeProfile;

    const id = workflows.reserve(ownerId, randomUUID(), identity, config.sha256);
    const files: Record<string, string> = {};
    const refs: Record<string, DtcoPipelineArtifactRef> = {};
    const gds = syntheticGds([masterName]);
    const lef = candidateLef([masterName]);
    const liberty = candidateLiberty([masterName], "!A");
    const routed = generationMode !== "legacy";
    const generation = JSON.stringify(routed
      ? { schema_version: 1, mode: "routed", topcell: masterName }
      : { schemaVersion: "acg.cellgen.evidence.v1", identity, gdsSha256: sha(gds) });
    const contents: Record<string, string | Buffer> = {
      gds, lef, liberty, generation,
      "generation-verification": JSON.stringify({ hard_gate_pass: generationMode === "routed" }),
      lefEvidence: JSON.stringify({
        schemaVersion: "acg.lef.evidence.v1", topcell: masterName, subckt: cellName,
        gdsSha256: sha(gds), lefSha256: sha(lef), manifestSha256: sha(generation), netlistSha256: netlist.sha256,
      }),
      characterization: JSON.stringify({
        schemaVersion: "acg.char-bridge-result.v1", accepted: false,
        artifacts: { gds: { sha256: sha(gds) }, scanLibcharLiberty: { sha256: sha(liberty) } },
      }),
      modelVariant: JSON.stringify({ schemaVersion: "fixture-model" }),
      pv: JSON.stringify({ diagnostic: true, pass: false }),
      "drc-report-1": "diagnostic DRC one",
      "drc-report-2": "diagnostic DRC two",
    };

    for (const [index, expectedRoles] of stageRoles.entries()) {
      const routedGeneration = index === 0 && routed;
      const roles = routedGeneration && generationMode !== "routed-unverified"
        ? ["generation-verification", ...expectedRoles] : expectedRoles;
      const child = workflows.claim(ownerId, id)!;
      const job = repos.jobs.get(child.jobId)!;
      const resultId = randomUUID();
      const at = new Date().toISOString();
      const artifacts: DtcoPipelineArtifactRef[] = [];
      for (const role of roles) {
        const content = contents[role]!;
        const bytes = typeof content === "string" ? Buffer.from(content) : content;
        const artifactId = randomUUID();
        const relativePath = `results/${job.moduleId}/${resultId}/${role}`;
        const file = await storage.safeDestination(relativePath);
        await writeFile(file, bytes);
        const ref: DtcoPipelineArtifactRef = {
          artifactId, sourceJobId: job.id, resultId, relativePath, sha256: sha(bytes), sizeBytes: bytes.length,
        };
        files[role] = file;
        refs[role] = ref;
        artifacts.push(ref);
        repos.artifacts.insert({
          id: artifactId, jobId: job.id, resultId, ownerId, moduleId: job.moduleId, stepId: null,
          role: role.startsWith("drc-report-") ? "drc-report" : role,
          relativePath, mediaType: "application/octet-stream", sizeBytes: bytes.length, sha256: ref.sha256,
          visibility: "private", createdAt: at,
        });
      }
      const result: ResultRecordV1 = {
        schemaVersion: "eda.result.v1", id: resultId, moduleId: job.moduleId, ownerId, lifecycle: "private",
        title: "Diagnostic candidate fixture", summary: {},
        data: {
          diagnostic: true, qualified: false, eligible: false,
          ...(routedGeneration ? { unappliedControls: ["pin_access_count", "pin_offset_phase", "tx_arrangement", "vth0Scale"] } : {}),
        },
        artifactIds: artifacts.map(ref => ref.artifactId), createdAt: at, updatedAt: at, publishedAt: null,
        provenance: {
          origin: "computed", jobId: job.id, ownerId, inputManifestSha256: sha("input"),
          parameters: {}, capabilityVersion: "fixture", toolConfigurations: [], toolVersions: {},
          parserId: index === 3 ? "acg-pv-sky130" : child.moduleId, parserVersion: "1", createdAt: at,
        },
      };
      repos.results.insert(result);
      if (routedGeneration) {
        db.sqlite.prepare("UPDATE jobs SET parameters_json=? WHERE id=?").run(JSON.stringify({ acgCellgenIdentity: identity, acgDiagnostic: true }), job.id);
      }
      db.sqlite.prepare("UPDATE jobs SET status='succeeded',result_id=? WHERE id=?").run(resultId, job.id);
      if (routed) {
        if (!await workflows.finish(ownerId, id, child.stageId, artifacts, storage)) {
          throw new Error("Fixture workflow did not accept its completed stage");
        }
      } else {
        db.sqlite.prepare("UPDATE acg_cellgen_stages SET status='succeeded',artifacts_json=? WHERE id=?")
          .run(JSON.stringify(artifacts), child.stageId);
      }
    }
    db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='awaiting-qualification' WHERE id=?").run(id);
    return { id, identity, masterName, files, refs };
  }

  async function createLibraryAssets(baselineMasters: string[]) {
    const [baselineLiberty, baselineLef, referenceLiberty, referenceLef, commonGds, rtl, sdc, rc, asset, masterList] = await Promise.all([
      writeAsset("baseline.lib", candidateLiberty(baselineMasters)),
      writeAsset("baseline.lef", candidateLef(baselineMasters)),
      writeAsset("reference.lib", candidateLiberty(baselineMasters, "A & A")),
      writeAsset("reference.lef", candidateLef(baselineMasters)),
      writeAsset("baseline.gds", syntheticGds(baselineMasters)),
      writeAsset("top.sv", "module top(input clk); endmodule\n"),
      writeAsset("common.sdc", "create_clock -period 10 [get_ports clk]\n"),
      writeAsset("rc.tcl", "set_wire_rc\n"),
      writeAsset("asset", "fixed common input"),
      writeAsset("masters.json", JSON.stringify(baselineMasters)),
    ]);
    const treatment = { liberty: baselineLiberty, lef: baselineLef };
    const reference = { liberty: referenceLiberty, lef: referenceLef };
    const branches = { reference, treatment };
    const qualificationPlan = await writeAsset("qualification.json", JSON.stringify({
      schemaVersion: "acg.paired-ibex-plan.v1",
      common: { rtl, sdc, toolchain: asset, flow: asset, technology: asset, gds: commonGds, masterList, activity: asset },
      branches,
    }));
    const template = await writeAsset("template.json", JSON.stringify({
      schemaVersion: "acg.staged-submission-plan.v1",
      qualificationPlan,
      inputs: {
        common: {
          rtl: [rtl], top: "top", sdc, rc, activity: asset, case: asset, technologyLef: asset, commonGds,
          toolchain: asset, tracks: asset, floorplanFixture: asset, physicalSupport: asset,
        },
        branches,
      },
    }));
    return { baseline: { profile, ...treatment }, commonGds, template };
  }

  async function cleanup() {
    db.close();
    await removeFixtureDirectory(root);
  }

  return { root, dbPath, db, repos, storage, owner, other, user, workflows, nativeProfiles, writeAsset, createWorkflow, createLibraryAssets, cleanup };
}
