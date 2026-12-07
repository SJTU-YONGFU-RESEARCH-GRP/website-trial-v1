import { createHash } from "node:crypto";
import { access, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, expect, it } from "vitest";
import { candidateBaselineMasters } from "../../server/modules/acgCellgen/candidateAssembly.ts";
import { loadCandidateConfiguration } from "../../server/modules/acgCellgen/candidateConfig.ts";
import { assembleCandidateGds } from "../../server/modules/acgCellgen/candidateGdsAssembly.ts";
import { nativeAccessNormalizedSha256, resolveCandidateWorkflowInputs } from "../../server/modules/acgCellgen/candidateWorkflowInputs.ts";
import { deriveNativeAccessConfig, parseNativeAccessProfile, validateNativeAccessSidecar } from "../../server/modules/acgCellgen/nativeAccess.ts";
import { loadPairedIbexPlan } from "../../server/modules/acgCellgen/pairedPlan.ts";
import { assembleResearchLibrary } from "../../server/modules/acgCellgen/researchLibraryAssembly.ts";
import { buildResearchLibraryBootstrap, type ResearchLibraryBootstrapInput } from "../../server/modules/acgCellgen/researchLibraryBootstrap.ts";
import { loadStagedSubmissionPlan } from "../../server/modules/acgCellgen/stagedSubmissionPlan.ts";
import { candidateGdsConfiguration, createCandidatePreparationFixture } from "./acg-candidate-preparation-fixture.ts";

const sha = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
const pin = async (file: string) => ({ path: file, sha256: sha(await readFile(file)) });
const fixtures: Array<Awaited<ReturnType<typeof createCandidatePreparationFixture>>> = [];
afterEach(async () => { await Promise.all(fixtures.splice(0).map(fixture => fixture.cleanup())); });

function gdsMasters(bytes: Buffer) {
  const masters: string[] = [];
  for (let offset = 0; offset < bytes.length; offset += bytes.readUInt16BE(offset)) {
    const length = bytes.readUInt16BE(offset);
    if (length < 4 || offset + length > bytes.length) throw Error("Invalid fixture GDS record");
    if (bytes[offset + 2] === 6) masters.push(bytes.subarray(offset + 4, offset + length).toString("ascii").replace(/\0+$/, ""));
  }
  return masters.sort();
}

async function setup({ drift = false } = {}) {
  const f = await createCandidatePreparationFixture();
  fixtures.push(f);
  const save = (name: string, value: unknown) => f.writeAsset(name, JSON.stringify(value));
  const [inv, buf] = await Promise.all([
    f.createWorkflow({ cellName: "sky130_inverter", masterName: "research_inv", generationMode: "routed" }),
    f.createWorkflow({ cellName: "sky130_buf", masterName: "research_buf", generationMode: "routed" }),
  ]);
  const selection = await resolveCandidateWorkflowInputs(f.repos, f.storage, f.owner, [inv.id, buf.id], f.nativeProfiles);
  const expectedVariables = { ...selection.variables, vth0Scale: .95 };
  selection.variables = expectedVariables;
  for (const cell of selection.cells) {
    cell.identity.variables = { ...expectedVariables, ...(drift && cell.workflowId === buf.id ? { vth0Scale: 1.05 } : {}) };
    Object.assign(cell.identity.controls, { cell_height_tracks: "supported", vth0Scale: "supported" });
  }
  const invCell = selection.cells.find(cell => cell.workflowId === inv.id)!;
  // The published workflow fixture supplies the GDS/LEF/Liberty bytes. Add only the recorded policy
  // needed to exercise the bootstrap handoff, preserving its normalized evidence digest.
  const source = await f.writeAsset("native-access-source", "fixture source");
  const profileValue = {
    schemaVersion: "acg.native-access-profile.v1", imageDigest: invCell.identity.imageDigest, cellName: invCell.identity.cellName,
    heightTracks: 7, implementation: "selected-site-v1", allowed: [[1, 0]], shapeMode: "selected-site-v1", sourceSha256: source.sha256,
  };
  const profile = await save("native-access-profile.json", profileValue);
  Object.assign(invCell.identity.controls, { pin_access_count: "supported", pin_offset_phase: "supported" });
  Object.assign(invCell.identity.sourceHashes, { nativeAccessProfile: profile.sha256, nativeAccessSource: source.sha256 });
  const base = Buffer.from(JSON.stringify({
    tech: "sky130", track_num: 7, experimental_sky130_contact_plan: true,
    experimental_sky130_local_fixed_plan: true, routing_algorithm: "z3_flow",
  }));
  const parsed = parseNativeAccessProfile(Buffer.from(JSON.stringify(profileValue)), invCell.identity);
  const generationConfig = await f.writeAsset("derived-access-config.json", deriveNativeAccessConfig(base, parsed));
  const recorded = JSON.parse(await readFile(new URL("../fixtures/acg-native-window-policy/recorded.json", import.meta.url), "utf8")).nativeSelection;
  const policy = { ...recorded, top: invCell.masterName, shapeMode: "selected-site-v1" };
  const body = JSON.stringify(policy);
  validateNativeAccessSidecar(Buffer.from(body), invCell.masterName, parsed);
  invCell.nativeAccess = {
    sidecar: await f.writeAsset("native-access.json", body), normalizedSha256: nativeAccessNormalizedSha256(policy, body),
    count: 1, phase: 0, profile, generationConfig, source,
  };
  const official = await f.createLibraryAssets(["official"]);
  const staged = await loadStagedSubmissionPlan(official.template);
  const frozen = await loadPairedIbexPlan(staged.qualificationPlan);
  const { gds: _, masterList: __, ...qualificationCommon } = frozen.common;
  const { commonGds: ___, ...executionCommon } = staged.inputs.common;
  const reference = frozen.branches.reference;
  const prototype = await save("prototype.json", {
    schemaVersion: "acg.research-library-prototype.v1",
    qualification: { common: qualificationCommon, reference }, execution: { common: executionCommon, reference },
  });
  const { python, sources, timeoutMs } = await candidateGdsConfiguration([official.commonGds]);
  const gds = { python, sources, timeoutMs };
  const scripts = new URL("../../scripts/acg_cellgen/", import.meta.url);
  const scope = await save("scope.json", {
    condition: { processCorner: "TT", temperatureC: 27, vddV: 1.8, vssV: 0 },
    placement: { orientations: ["R0"], trackPhase: "explicit-phase0" },
  });
  const sourcesForQualification = await Promise.all([
    "candidate_support_catalog.py", "research_admission.py", "support_role_materializer_v2.py",
    "support_role_resolver.py", "research_physical_registry.py",
  ].map(name => pin(fileURLToPath(new URL(name, scripts)))));
  const qualification = await save("qualification-authority.json", {
    python, sources: sourcesForQualification, policies: {
      technologyLef: executionCommon.technologyLef, rolePolicy: await save("role-policy.json", { fixture: true }),
      flowPolicy: await save("flow-policy.json", { fixture: true }),
    }, scope, evidence: null, physicalRegistry: null,
  });
  const requiredMasters = selection.cells.map(cell => cell.masterName).sort();
  const expectedSite = "core";
  const assembly = await assembleResearchLibrary({
    selection, requiredMasters, expectedSite, gds, outputParent: f.root, outputName: "research",
  });
  const input: ResearchLibraryBootstrapInput = {
    prototype, qualification, referenceGds: [official.commonGds], assembly, expectedVariables, expectedSite,
    nativeProfiles: f.nativeProfiles, templateId: "h7-v095", label: "Generated library", gds,
    outputParent: f.root, outputName: "bootstrap",
  };
  const noPublication = async (name = input.outputName) => {
    await expect(access(path.join(f.root, name, "bootstrap-manifest.json"))).rejects.toMatchObject({ code: "ENOENT" });
  };
  return { input, selection, reference, requiredMasters, invCell, noPublication, writeAsset: f.writeAsset };
}

it("builds the real common GDS union and reopens the diagnostic bootstrap idempotently", async () => {
  const { input, reference, requiredMasters, invCell } = await setup();
  const result = await buildResearchLibraryBootstrap(input);
  expect(result).toMatchObject({ status: "constructed", eligible: false });
  const manifestBytes = await readFile(result.manifest.path);
  expect(sha(manifestBytes)).toBe(result.manifest.sha256);
  const plan = await loadPairedIbexPlan(result.qualificationPlan);
  const staged = await loadStagedSubmissionPlan(result.stagedPlan);
  expect(plan.branches).toEqual({
    reference, treatment: { liberty: input.assembly.liberty, lef: input.assembly.lef },
  });
  expect(gdsMasters(await readFile(plan.common.gds.path))).toEqual(["official", ...requiredMasters]);
  expect(JSON.parse(await readFile(plan.common.masterList.path, "utf8"))).toEqual(requiredMasters);
  expect(staged.inputs.common).toMatchObject({
    commonGds: plan.common.gds,
    nativeAccessPolicies: {
      [invCell.masterName]: { ...invCell.nativeAccess, gds: invCell.gds, lef: invCell.lef },
    },
  });
  expect(JSON.parse(manifestBytes.toString("utf8"))).toMatchObject({
    eligible: false, commonGds: plan.common.gds, candidateConfig: result.candidateConfig,
    qualificationPlan: result.qualificationPlan, stagedPlan: result.stagedPlan,
  });
  const derived = await loadCandidateConfiguration(result.candidateConfig);
  expect(derived.templates).toMatchObject([{
    id: input.templateId, requiredMasters, baseline: plan.branches.treatment,
    gds: { baselineGds: [input.assembly.commonGds] },
  }]);
  await expect(buildResearchLibraryBootstrap(input)).resolves.toEqual(result);

  const template = derived.templates[0]!;
  const sourceTemplate = await loadStagedSubmissionPlan(template.template);
  const sourcePlan = await loadPairedIbexPlan(sourceTemplate.qualificationPlan);
  const replacement = await assembleCandidateGds({
    ...template.gds!, outputParent: input.outputParent, outputName: "replacement",
    candidates: [{ master: invCell.masterName, gds: invCell.gds }], requiredMasters: template.requiredMasters,
    replacementPolicy: {
      referenceGds: [sourcePlan.common.gds], treatmentBaselineGds: template.gds!.baselineGds,
      referenceRequiredMasters: await candidateBaselineMasters(sourcePlan.branches.reference),
      operations: { [invCell.masterName]: "replace" },
    },
  });
  expect(gdsMasters(await readFile(replacement.commonGds.path))).toEqual(["official", ...requiredMasters]);
});

it("rejects second-cell vector drift even when the aggregate selection matches", async () => {
  const { input, noPublication } = await setup({ drift: true });
  await expect(buildResearchLibraryBootstrap(input)).rejects.toThrow("cell frozen vector mismatch");
  await noPublication();
});

it("rejects an official GDS that defines a conflicting generated master", async () => {
  const { input, invCell, noPublication, writeAsset } = await setup();
  const different = await readFile(invCell.gds.path);
  for (let offset = 0; offset < different.length; offset += different.readUInt16BE(offset)) {
    if (different[offset + 2] === 13) {
      different.writeUInt16BE(2, offset + 4);
      break;
    }
  }
  const conflict = await writeAsset("conflicting-official.gds", different);
  expect(conflict.sha256).not.toBe(invCell.gds.sha256);
  await expect(buildResearchLibraryBootstrap({ ...input, referenceGds: [...input.referenceGds, conflict] }))
    .rejects.toThrow(/same-name|conflict/i);
  await noPublication();
});

it("rejects a lost fence and changed source bytes before publishing", async () => {
  const { input, invCell, noPublication } = await setup();
  await expect(buildResearchLibraryBootstrap({ ...input, ownsFence: () => false })).rejects.toThrow(/fence lost/);
  await noPublication();
  await writeFile(invCell.gds.path, "replaced research geometry");
  await expect(buildResearchLibraryBootstrap(input)).rejects.toThrow(/hash|changed/i);
  await noPublication();
});
