import { createHash, randomUUID } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import { afterEach, expect, it } from "vitest";
import { buildGenerationInputs, type GenerationSources } from "../../server/modules/acgCellgen/generationInputs.ts";
import { readWorkflowAppliedNative } from "../../server/modules/acgCellgen/workflowAppliedNativeView.ts";
import type { AcgCellgenIdentity } from "../../shared/contracts/acgCellgen.ts";
import type { DtcoPipelineArtifactRef } from "../../shared/contracts/dtcoPipeline.ts";
import type { InputFileV1, InputManifestV1, JsonObject, ResultRecordV1 } from "../../shared/contracts/v1.ts";
import { createCandidatePreparationFixture } from "./acg-candidate-preparation-fixture.ts";

const sha = (bytes: string | Buffer) => createHash("sha256").update(bytes).digest("hex");
const fixtures: Array<Awaited<ReturnType<typeof createCandidatePreparationFixture>>> = [];
afterEach(async () => { await Promise.all(fixtures.splice(0).map(fixture => fixture.cleanup())); });

async function setup({
  kind = "access",
  accessEvidence = "recorded",
  unapplied = false,
  supported = true,
}: {
  kind?: "access" | "arrangement";
  accessEvidence?: "recorded" | "missing" | "invalid";
  unapplied?: boolean;
  supported?: boolean;
} = {}) {
  const fixture = await createCandidatePreparationFixture();
  fixtures.push(fixture);
  const { db, repos, storage, owner, other, workflows, writeAsset } = fixture;
  const access = kind === "access";
  const cellName = access ? "sky130_inverter" : "sky130_fd_sc_hd__nand2_2";
  const identity: AcgCellgenIdentity = {
    profile: "sky130-legacy", cellName,
    variables: { cell_height_tracks: 9, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "interdigit", vth0Scale: 1 },
    controls: {
      cell_height_tracks: "unavailable", pin_access_count: access && supported ? "supported" : "unavailable",
      pin_offset_phase: access && supported ? "supported" : "unavailable",
      tx_arrangement: access ? "unavailable" : "supported", vth0Scale: "unavailable",
    },
    imageDigest: sha("image"), nativeProfileSha256: sha("native-profile"), sourceHashes: {},
  };
  const sources: GenerationSources = {
    config: await writeAsset("base-config.json", JSON.stringify({
      tech: "sky130", track_num: 9, experimental_sky130_contact_plan: true, routing_algorithm: "z3_flow",
    })),
    rules: await writeAsset("rules.json", "{}"),
    netlist: await writeAsset("cell.sp", `.subckt ${cellName} A Y\n.ends ${cellName}\n`),
  };
  identity.sourceHashes = {
    generationConfig: sources.config.sha256, generationRules: sources.rules.sha256, netlist: sources.netlist.sha256,
  };
  if (access && supported) {
    sources.nativeAccessSource = await writeAsset("native-access-source", "fixture native source");
    sources.nativeAccessProfile = await writeAsset("access-profile.json", JSON.stringify({
      schemaVersion: "acg.native-access-profile.v1", imageDigest: identity.imageDigest, cellName,
      heightTracks: 9, implementation: "envelope-v6", allowed: [[1, 0], [2, 1]], shapeMode: "envelope",
      sourceSha256: sources.nativeAccessSource.sha256,
    }));
    identity.sourceHashes.nativeAccessProfile = sources.nativeAccessProfile.sha256;
    identity.sourceHashes.nativeAccessSource = sources.nativeAccessSource.sha256;
  } else if (!access) {
    sources.arrangementBase = await writeAsset("arrangement-base.json", await readFile(
      new URL("../fixtures/acg-arrangement/nand2-base.json", import.meta.url),
    ));
    identity.sourceHashes.arrangementBase = sources.arrangementBase.sha256;
  }
  const prepared = await buildGenerationInputs(identity, sources);
  const id = workflows.reserve(owner, randomUUID(), identity, sources.config.sha256);
  const stage = workflows.claim(owner, id)!;
  const job = repos.jobs.get(stage.jobId)!;
  await storage.createWorkspace(job.id);
  const files: InputFileV1[] = [];
  for (const input of prepared) {
    const bytes = Buffer.from(input.content!);
    await writeFile(await storage.safeDestination(`${job.workspaceRelativePath}/input/${input.relativePath}`), bytes);
    files.push({
      relativePath: input.relativePath, role: input.role, recognizedType: input.role, sizeBytes: bytes.length,
      sha256: sha(bytes), mediaType: "application/octet-stream", required: true,
      usedByStepIds: [], unresolvedIncludes: [], validationErrors: [],
    });
  }
  const createdAt = new Date().toISOString();
  const manifest: InputManifestV1 = {
    schemaVersion: "eda.input-manifest.v1", files, fileCount: files.length, rootHint: null, createdAt,
    totalBytes: files.reduce((sum, entry) => sum + entry.sizeBytes, 0),
  };
  const parameters = { acgDiagnostic: true, acgCellgenIdentity: identity } as unknown as JsonObject;
  repos.jobs.updateDraftContent(job.id, manifest, parameters);
  const recorded = JSON.parse(await readFile(
    new URL("../fixtures/acg-native-window-policy/recorded.json", import.meta.url), "utf8",
  )).nativeSelection;
  const topcell = access ? recorded.top : cellName;
  const contents: Record<string, string | Buffer> = {
    generation: JSON.stringify({ schema_version: 1, mode: "routed", topcell }),
    "generation-verification": JSON.stringify({ hard_gate_pass: true }),
    gds: "fixture GDS bytes",
  };
  if (access && accessEvidence !== "missing") {
    contents["native-access"] = JSON.stringify(accessEvidence === "invalid" ? { ...recorded, windows: [] } : recorded);
  }
  if (!access) contents["arrangement-placement"] = Buffer.from(prepared.find(entry => entry.relativePath === "arrangement-replay.json")!.content!);
  const resultId = randomUUID();
  const refs: Record<string, DtcoPipelineArtifactRef> = {};
  const paths: Record<string, string> = {};
  for (const [role, content] of Object.entries(contents)) {
    const bytes = Buffer.from(content), artifactId = randomUUID();
    const relativePath = `results/${job.moduleId}/${resultId}/${role}`;
    paths[role] = await storage.safeDestination(relativePath);
    await writeFile(paths[role]!, bytes);
    const ref = { artifactId, resultId, relativePath, sourceJobId: job.id, sha256: sha(bytes), sizeBytes: bytes.length };
    refs[role] = ref;
    repos.artifacts.insert({
      id: artifactId, jobId: job.id, resultId, ownerId: owner, moduleId: job.moduleId, stepId: null,
      role, relativePath, mediaType: "application/octet-stream", sizeBytes: ref.sizeBytes, sha256: ref.sha256,
      visibility: "private", createdAt,
    });
  }
  const unappliedControls = access
    ? ["tx_arrangement", "vth0Scale", ...(unapplied ? ["pin_access_count"] : [])]
    : ["pin_access_count", "pin_offset_phase", "vth0Scale"];
  const result: ResultRecordV1 = {
    schemaVersion: "eda.result.v1", id: resultId, moduleId: job.moduleId, ownerId: owner, lifecycle: "private",
    title: "Routed generation fixture", summary: { diagnostic: true }, data: { unappliedControls },
    artifactIds: Object.values(refs).map(ref => ref.artifactId), createdAt, updatedAt: createdAt, publishedAt: null,
    provenance: {
      origin: "computed", jobId: job.id, ownerId: owner, inputManifestSha256: sha(JSON.stringify(manifest)),
      parameters, capabilityVersion: "fixture", toolConfigurations: [], toolVersions: {},
      parserId: "acg-cellgen", parserVersion: "1", createdAt,
    },
  };
  repos.results.insert(result);
  db.sqlite.prepare("UPDATE jobs SET status='succeeded',result_id=? WHERE id=?").run(resultId, job.id);
  expect(await workflows.finish(owner, id, stage.stageId, Object.values(refs), storage)).toBe(true);
  return { read: (reader = owner) => readWorkflowAppliedNative(repos, storage, reader, id), other, refs, paths };
}

it("reads the owned recorded access selection and omits it for another owner or changed bytes", async () => {
  const { read, other, refs, paths } = await setup();
  const { artifactId, sha256 } = refs["native-access"]!;
  await expect(read()).resolves.toEqual({ generation: { pinAccess: { count: 1, phase: 0, artifactId, sha256 } } });
  await expect(read(other)).resolves.toBeUndefined();
  const raw = await readFile(paths["native-access"]!, "utf8");
  await writeFile(paths["native-access"]!, raw.replace('"count":1', '"count":2'));
  await expect(read()).resolves.toBeUndefined();
});

it("reads ABAB from the verified NAND2 placement grid", async () => {
  const { read, refs } = await setup({ kind: "arrangement" });
  const { artifactId, sha256 } = refs["arrangement-placement"]!;
  await expect(read()).resolves.toEqual({
    generation: { arrangement: { value: "interdigit", order: "ABAB", artifactId, sha256 } },
  });
});

it.each([
  ["missing access evidence", { accessEvidence: "missing" }],
  ["invalid recorded geometry with matching artifact bytes", { accessEvidence: "invalid" }],
  ["valid evidence with an unapplied control", { unapplied: true }],
  ["unsupported access controls despite a recorded artifact", { supported: false }],
] as const)("omits the requested controls for %s", async (_case, options) => {
  const { read } = await setup(options);
  await expect(read()).resolves.toBeUndefined();
});
