import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import Fastify from "fastify";
import { afterEach, expect, it, vi } from "vitest";
import type { CandidateTemplate } from "../../server/modules/acgCellgen/candidateConfig.ts";
import { CandidateCoordinator } from "../../server/modules/acgCellgen/candidateCoordinator.ts";
import { buildCandidatePlan } from "../../server/modules/acgCellgen/candidatePlanBuilder.ts";
import { missingQualification, resolveQualifiedCandidate } from "../../server/modules/acgCellgen/candidateQualification.ts";
import { CandidateQualificationRepository } from "../../server/modules/acgCellgen/candidateQualificationRepository.ts";
import { CandidateRepository, candidateRequest } from "../../server/modules/acgCellgen/candidateRepository.ts";
import { registerCandidateRoutes } from "../../server/modules/acgCellgen/candidateRoutes.ts";
import { resolveCandidateWorkflowInputs } from "../../server/modules/acgCellgen/candidateWorkflowInputs.ts";
import { loadPairedIbexPlan } from "../../server/modules/acgCellgen/pairedPlan.ts";
import { verifyResearchAdmission } from "../../server/modules/acgCellgen/researchAdmission.ts";
import { loadStagedSubmissionPlan } from "../../server/modules/acgCellgen/stagedSubmissionPlan.ts";
import type { AcgPairFile } from "../../shared/contracts/acgPairedIbex.ts";
import { createCandidatePreparationFixture } from "./acg-candidate-preparation-fixture.ts";

const exec = promisify(execFile);
const scripts = fileURLToPath(new URL("../../scripts/acg_cellgen/", import.meta.url));
const sourceNames = [
  "candidate_support_catalog.py", "research_admission.py", "support_role_materializer_v2.py",
  "support_role_resolver.py", "research_physical_registry.py",
];
const childOptions = { timeout: 10000, maxBuffer: 1024 * 1024 };
const reference = async (file: string): Promise<AcgPairFile> =>
  ({ path: file, sha256: createHash("sha256").update(await readFile(file)).digest("hex") });
const roots: string[] = [];
afterEach(async () => {
  await Promise.all(roots.splice(0).map(root => rm(root, { recursive: true, force: true })));
});

const sourceFixture = [
  "import json, sys",
  "sys.path.insert(0, sys.argv[1])",
  "from test_support_role_resolver import TECH, LEF, LIB",
  "print(json.dumps(dict(tech=TECH, lef=LEF, liberty=LIB)))",
].join("\n");

async function setup(completeLibraries = false) {
  const root = await mkdtemp(path.join(tmpdir(), "candidate-qualification-"));
  roots.push(root);
  const python = await reference(await realpath("/usr/bin/python3"));
  const { stdout } = await exec(python.path, ["-I", "-B", "-c", sourceFixture, scripts], childOptions);
  const fixture = JSON.parse(stdout) as { tech: string; lef: string; liberty: string };
  const sources = await Promise.all(sourceNames.map(name => reference(path.join(scripts, name))));
  async function save(name: string, value: string | object): Promise<AcgPairFile> {
    const file = path.join(root, name);
    await writeFile(file, typeof value === "string" ? value : JSON.stringify(value));
    return reference(file);
  }

  if (completeLibraries) {
    fixture.liberty = ['library (fixture) {', 'time_unit : "1ns"; voltage_unit : "1V"; current_unit : "1mA"; capacitive_load_unit(1,pf);', fixture.liberty, '}'].join('\n');
    fixture.lef += '\nEND LIBRARY\n';
  }
  const branches = {
    reference: {
      liberty: await save("reference.lib", fixture.liberty),
      lef: await save("reference.lef", fixture.lef),
    },
    treatment: {
      liberty: await save("treatment.lib", fixture.liberty.replace('cell ("buf")', 'cell ("treatment_buf")')),
      lef: await save("treatment.lef", fixture.lef.replace("MACRO buf", "MACRO treatment_buf").replace("END buf", "END treatment_buf")),
    },
  };
  const rolePolicy = {
    schemaVersion: "acg.support-role-policy.v2",
    requiredRoles: ["tie_high", "tie_low", "abc_driver", "resize_buffer", "well_tap", "filler", "cts_buffer", "cts_inverter", "antenna"],
    gapSites: [0, 1, 2, 5],
  };
  const flowPolicy = { schemaVersion: "acg.support-flow-policy.v1", cts: "required", antenna: "required" };
  const policies = {
    technologyLef: await save("technology.lef", fixture.tech),
    rolePolicy: await save("roles.json", rolePolicy),
    flowPolicy: await save("flow.json", flowPolicy),
  };
  const commonGds = await save("common.gds", "synthetic GDS identity bytes for interface verification");
  const request = { schemaVersion: "acg.candidate-support-request.v1", branches, policies, sources, commonGds };
  async function invoke(input: typeof request = request) {
    const ref = await save("request.json", input);
    return exec(python.path, ["-I", "-B", sources[0]!.path, "--request", ref.path, "--request-sha256", ref.sha256], childOptions);
  }
  return { branches, commonGds, fixture, flowPolicy, invoke, policies, python, request, rolePolicy, save, sources };
}

it("derives branch support roles and passes only the two selected-interface checks in the authoritative verifier", async () => {
  const { branches, commonGds, invoke, policies, python, save, sources } = await setup();
  const { stdout } = await invoke();
  const { catalog, masters } = JSON.parse(stdout);
  expect(catalog).toMatchObject({
    schemaVersion: "acg.paired-support-master-catalog.v1",
    commonGdsSha256: commonGds.sha256,
    branches: {
      reference: { ...branches.reference, roles: { cts_buffer: [{ cell: "buf", pin: "Y", inputPin: "A" }] } },
      treatment: { ...branches.treatment, roles: { cts_buffer: [{ cell: "treatment_buf", pin: "Y", inputPin: "A" }] } },
    },
  });
  expect(masters).toEqual({
    reference: ["buf", "dio", "fill", "inv", "tap", "tie"],
    treatment: ["dio", "fill", "inv", "tap", "tie", "treatment_buf"],
  });

  const asset = await save("fixed", "synthetic common input");
  const plan = await save("plan.json", {
    schemaVersion: "acg.paired-ibex-plan.v1",
    common: {
      rtl: asset, sdc: asset, toolchain: asset, flow: asset, technology: asset, activity: asset,
      gds: commonGds, masterList: await save("catalog.json", catalog),
    },
    branches,
  });
  const vector = await save("vector.json", {
    schemaVersion: "acg.research-architecture-vector.v1", planSha256: plan.sha256,
    parameters: { heightTracks: 9, accessCount: 1, accessPhase: 0, arrangement: "fixed-row", nfetVth0Scale: 1 },
  });
  const admission = await save("admission.json", {
    schemaVersion: "acg.paired-research-admission.v1",
    plan, policies, verifierSources: sources.slice(1),
    scope: {
      kind: "fixed-research-vector", vector,
      condition: { processCorner: "TT", temperatureC: 27, vddV: 1.8, vssV: 0 },
      placement: { orientations: ["R0", "MX"], trackPhase: "explicit-phase0" },
    },
    branches: Object.fromEntries(Object.entries(branches).map(([name, branch]) => [
      name, { ...branch, capabilities: { selectedInterface: { kind: "selected-interface.v1", masters: masters[name] } } },
    ])),
  });
  const report = await verifyResearchAdmission(plan, { admission, python, verifier: sources[1]! });
  expect(report.available).toBe(false);
  expect(report.checks.filter(check => check.status === "pass").map(({ branch, capability }) => [branch, capability]))
    .toEqual([["reference", "selectedInterface"], ["treatment", "selectedInterface"]]);
  expect(report.checks.filter(check => check.status === "missing")).toHaveLength(6);
});

it("rejects hash-valid role, flow, and selected-master errors", async () => {
  const { flowPolicy, invoke, request, rolePolicy, save } = await setup();
  const treatmentLiberty = await readFile(request.branches.treatment.liberty.path, "utf8");
  const setTreatmentLiberty = (liberty: AcgPairFile) => ({
    ...request, branches: { ...request.branches, treatment: { ...request.branches.treatment, liberty } },
  });
  const wrongTie = await save("wrong-tie.lib", treatmentLiberty.replace('function : "1"', 'function : "0"'));
  await expect(invoke(setTreatmentLiberty(wrongTie))).rejects.toMatchObject({
    code: 2, stdout: "", stderr: expect.stringMatching(/tie function mismatch/),
  });
  const absentMaster = await save("absent-macro.lib", treatmentLiberty + '\ncell ("unmapped") {\n area : 1;\n}\n');
  await expect(invoke(setTreatmentLiberty(absentMaster))).rejects.toMatchObject({
    code: 2, stdout: "", stderr: expect.stringMatching(/master interface closure differs/),
  });
  const wrongCts = await save("wrong-flow.json", { ...flowPolicy, cts: "disabled" });
  await expect(invoke({ ...request, policies: { ...request.policies, flowPolicy: wrongCts } })).rejects.toMatchObject({
    code: 2, stdout: "", stderr: expect.stringMatching(/unsupported common stage policy/),
  });
  const missingAntenna = await save("missing-antenna.json", {
    ...rolePolicy, requiredRoles: rolePolicy.requiredRoles.filter(name => name !== "antenna"),
  });
  await expect(invoke({ ...request, policies: { ...request.policies, rolePolicy: missingAntenna } })).rejects.toMatchObject({
    code: 2, stdout: "", stderr: expect.stringMatching(/missing common required roles/),
  });
});

it("requires the complete pinned installed helper closure and verifies the common GDS bytes", async () => {
  const { invoke, request, sources } = await setup();
  await expect(invoke({ ...request, sources: sources.slice(1) })).rejects.toMatchObject({
    code: 2, stdout: "", stderr: expect.stringMatching(/complete support verifier source closure/),
  });
  const changed = [...sources];
  changed[2] = { ...sources[2]!, sha256: "0".repeat(64) };
  await expect(invoke({ ...request, sources: changed })).rejects.toMatchObject({
    code: 2, stdout: "", stderr: expect.stringMatching(/digest mismatch/),
  });
  await writeFile(request.commonGds.path, "changed GDS");
  await expect(invoke()).rejects.toMatchObject({
    code: 2, stdout: "", stderr: expect.stringMatching(/digest mismatch/),
  });
});

const productionFixtures: Array<Awaited<ReturnType<typeof createCandidatePreparationFixture>>> = [];
afterEach(async () => {
  await Promise.all(productionFixtures.splice(0).map(fixture => fixture.cleanup()));
});

async function setupProduction(configured: boolean, withMeasurement = false) {
  const { branches, policies, python, save, sources } = await setup(true);
  const f = await createCandidatePreparationFixture();
  productionFixtures.push(f);
  const masters = ["buf", "dio", "fill", "inv", "tap", "tie", "treatment_buf"];
  const assets = await f.createLibraryAssets(masters);
  const staged = await loadStagedSubmissionPlan(assets.template);
  const original = await loadPairedIbexPlan(staged.qualificationPlan);
  const initialPlan = await save("initial-qualification.json", { ...original, branches });
  const template = await save("qualification-template.json", {
    ...staged,
    qualificationPlan: initialPlan,
    inputs: { ...staged.inputs, branches, common: { ...staged.inputs.common, technologyLef: policies.technologyLef } },
  });
  const workflow = await f.createWorkflow({ generationMode: "routed" });
  const scope = await save("qualification-scope.json", {
    condition: { processCorner: "TT", temperatureC: 27, vddV: 1.8, vssV: 0 },
    placement: { orientations: ["R0", "MX"], trackPhase: "explicit-phase0" },
  });
  const workflowCharacterization = withMeasurement ? {
    processCorner: "TT", modelSection: "tt", parserSources: {
      bridge: await reference(path.join(scripts, "char_bridge.py")),
      scanLibchar: await reference(path.join(scripts, "../dtco/scan_libchar.py")),
      measuredCharacterization: await reference(path.join(scripts, "measured_characterization_v1.py")),
    },
  } : undefined;
  const templateConfig: CandidateTemplate = {
    id: "fixture", label: "Qualified candidate test", profile: assets.baseline.profile,
    template, baseline: branches.treatment, requiredMasters: masters, expectedSite: "row",
    nativeProfiles: f.nativeProfiles, gds: null,
    ...(configured ? { qualification: { python, sources, policies, scope, evidence: null, physicalRegistry: null, workflowCharacterization } } : {}),
  };
  const config = await save("qualification-config.json", { schemaVersion: "acg.candidate-config.v1", templates: [templateConfig] });
  const selection = await resolveCandidateWorkflowInputs(f.repos, f.storage, f.owner, [workflow.id], f.nativeProfiles);
  expect(selection.unappliedControls).toEqual(["pin_access_count", "pin_offset_phase", "tx_arrangement", "vth0Scale"]);
  expect(selection.cells[0]?.evidence.generationVerification?.sha256).toBe(workflow.refs["generation-verification"]?.sha256);
  expect(selection.cells[0]?.stages[0]?.artifacts).toContainEqual(workflow.refs["generation-verification"]);
  const candidates = new CandidateRepository(f.repos);
  const request = candidateRequest({ templateId: "fixture", workflowIds: [workflow.id], idempotencyKey: "qualification-fixture-candidate" });
  const row = candidates.reserve(f.owner, request, { config, selection, retryOf: null });
  const output = path.join(f.root, "initial-candidate");
  await mkdir(output);
  const built = await buildCandidatePlan({
    template, treatment: branches.treatment, commonGds: assets.commonGds, masterList: original.common.masterList,
  }, output);

  let fence = "qualification-worker";
  function useFence(token: string) {
    f.db.sqlite.prepare("UPDATE worker_fence_generation SET token=? WHERE id=1").run(token);
    fence = token;
  }
  useFence(fence);
  const token = candidates.claim(f.owner, row.id, fence)!;
  expect(candidates.finish(f.owner, row.id, token, fence, "constructed", [], built)).toBe(true);
  const qualification = new CandidateQualificationRepository(f.repos);
  const errors = vi.fn();
  const coordinator = new CandidateCoordinator(candidates, f.storage, () => fence, errors);
  return { f, row, built, qualification, coordinator, useFence, errors };
}

it.each([
  ["routed-failed", /hard gate failed/],
  ["routed-unverified", /manifest or verification differs/],
] as const)("rejects candidate inputs from %s generation", async (generationMode, error) => {
  const f = await createCandidatePreparationFixture();
  productionFixtures.push(f);
  const workflow = await f.createWorkflow({ generationMode });
  await expect(resolveCandidateWorkflowInputs(f.repos, f.storage, f.owner, [workflow.id], f.nativeProfiles))
    .rejects.toThrow(error);
});

it.each([
  ["Workflow characterization producer differs", "CHARACTERIZATION_PRODUCER_MISMATCH"],
  ["Workflow characterization domain differs", "CHARACTERIZATION_DOMAIN_MISMATCH"],
])("preserves independent checks when %s", async (reason, code) => {
  const { f, row, qualification, coordinator, errors } = await setupProduction(true, true);
  const module = await import("../../server/modules/acgCellgen/candidateCharacterizationRegistry.ts");
  const builder = vi.spyOn(module, "buildCandidateCharacterizationRegistry").mockRejectedValueOnce(new Error(reason));
  try {
    await coordinator.tickAll();
    expect(errors).not.toHaveBeenCalled();
    expect(builder).toHaveBeenCalledOnce();
    const [entry] = qualification.list(f.owner, row.id);
    const view = qualification.view(entry!);
    expect(view).toMatchObject({ status: "checked", available: false });
    expect(view.checks.filter(c => c.status === "pass").map(c => [c.branch,c.capability])).toEqual([
      ["reference","selectedInterface"], ["treatment","selectedInterface"],
    ]);
    expect(view.checks.filter(c => c.status === "mismatch")).toMatchObject([
      { branch: "treatment", capability: "measuredCharacterization", code },
    ]);
    expect((await resolveQualifiedCandidate(f.repos, f.owner, row.id)).available).toBe(false);
  } finally {
    builder.mockRestore();
    await coordinator.stop();
  }
});

it("checks a constructed candidate through the production worker and persists its catalog-bound plan", async () => {
  const { f, row, built, qualification, coordinator, errors } = await setupProduction(true);
  try {
    expect(qualification.list(f.owner, row.id)).toEqual([]);
    await coordinator.tickAll();
    expect(errors).not.toHaveBeenCalled();
    const [checked] = qualification.list(f.owner, row.id);
    expect(checked).toMatchObject({ request_key: "automatic", status: "checked" });
    const view = qualification.view(checked!);
    expect(view).toMatchObject({ available: false, eligibleForFlow: false });
    expect(view.checks.filter(check => check.status === "pass").map(({ branch, capability }) => [branch, capability]))
      .toEqual([["reference", "selectedInterface"], ["treatment", "selectedInterface"]]);
    expect(view.checks.filter(check => check.status === "missing")).toHaveLength(6);

    const committed = JSON.parse(checked!.result_json!);
    const original = await loadPairedIbexPlan(built.qualificationPlan);
    const updated = await loadPairedIbexPlan(committed.qualificationPlanRef);
    expect(updated.branches).toEqual(original.branches);
    expect(updated.common.gds).toEqual(original.common.gds);
    expect(updated.common.masterList).not.toEqual(original.common.masterList);
    expect(JSON.parse(await readFile(updated.common.masterList.path, "utf8"))).toMatchObject({
      schemaVersion: "acg.paired-support-master-catalog.v1", commonGdsSha256: original.common.gds.sha256,
    });
    expect(JSON.parse(await readFile(committed.manifestRef.path, "utf8"))).toMatchObject({
      candidateId: row.id, snapshotSha256: row.snapshot_sha256, catalog: updated.common.masterList,
      verification: committed.verificationRef, eligibleForFlow: false,
    });
    expect(await resolveQualifiedCandidate(f.repos, f.owner, row.id))
      .toEqual({ available: false, candidateId: row.id, checks: view.checks });
    expect(f.db.sqlite.prepare("SELECT COUNT(*) AS count FROM acg_paired_ibex_runs").get()?.count).toBe(0);
  } finally {
    await coordinator.stop();
  }
});

it("keeps status reads passive and fences cancelled and superseded qualification claims", async () => {
  const { f, row, qualification, coordinator, useFence, errors } = await setupProduction(false);
  const app = Fastify();
  app.decorateRequest("edaUser", null);
  app.decorateRequest("edaCsrfHash", null);
  app.addHook("onRequest", async request => {
    const session = f.repos.sessions.resolve(String(request.headers["x-session"] ?? ""));
    request.edaUser = session?.user ?? null;
    request.edaCsrfHash = session?.csrfTokenHash ?? null;
  });
  registerCandidateRoutes(app, f.repos);
  const headers = (owner: string) => {
    const session = f.repos.sessions.create(owner, 1);
    return { "x-session": session.sessionId, "x-csrf-token": session.csrfToken };
  };
  const owner = headers(f.owner), foreign = headers(f.other);
  const url = "/api/acg-cellgen/candidates/" + row.id + "/qualification";
  const payload = { idempotencyKey: "qualification-requests-01" };
  const post = (h: Record<string, string>, body: object = payload) =>
    app.inject({ method: "POST", url, headers: h, payload: body });
  try {
    expect((await app.inject({ url, headers: owner })).json().data).toEqual([]);
    expect((await app.inject({ url, headers: foreign })).statusCode).toBe(404);
    expect(qualification.list(f.owner, row.id)).toEqual([]);
    expect((await post({ "x-session": owner["x-session"] })).statusCode).toBe(403);
    expect((await post(owner, { ...payload, evidence: {} })).statusCode).toBe(400);
    expect((await post(foreign)).statusCode).toBe(404);

    const queued = (await post(owner)).json().data;
    expect(queued).toMatchObject({ status: "queued", available: false });
    expect((await post(owner)).json().data).toEqual(queued);
    const job = qualification.get(f.owner, queued.id)!;
    const oldToken = qualification.claim(job, "qualification-worker")!;
    expect(qualification.active(f.owner, job.id, oldToken, "qualification-worker")).toBe(true);
    useFence("new-worker");
    await coordinator.recoverExclusive();
    expect(qualification.get(f.owner, job.id)).toMatchObject({ status: "queued" });
    expect(qualification.finish(f.owner, job.id, oldToken, "qualification-worker", "checked", [], {})).toBe(false);
    const token = qualification.claim(job, "new-worker")!;
    const cancelled = await app.inject({ method: "POST", url: url + "/" + job.id + "/cancel", headers: owner });
    expect(cancelled.json().data).toMatchObject({ status: "cancelled", available: false });
    expect(qualification.finish(f.owner, job.id, token, "new-worker", "checked", [], {})).toBe(false);

    await coordinator.tickAll();
    await coordinator.tickAll();
    expect(errors).not.toHaveBeenCalled();
    const rows = qualification.list(f.owner, row.id);
    expect(rows).toHaveLength(2);
    const status = qualification.view(rows.find(item => item.request_key === "automatic")!);
    expect(status).toMatchObject({ status: "checked", available: false, eligibleForFlow: false });
    expect(status.checks).toHaveLength(8);
    expect(status.checks.every(item => item.status === "missing" && item.code === "QUALIFICATION_CONFIGURATION_REQUIRED")).toBe(true);
    const read = await app.inject({ url, headers: owner });
    expect(read.body).not.toContain(f.root);
    expect(read.json().data).toHaveLength(2);
  } finally {
    await coordinator.stop();
    await app.close();
  }
});

it("skips automatic qualification when a constructed candidate's owner loses access", async () => {
  const { f, row, qualification, coordinator, errors } = await setupProduction(false);
  const reserve = vi.spyOn(CandidateQualificationRepository.prototype, "reserve");
  f.repos.users.patch(f.owner, { allowedModules: ["acg"] });
  try {
    await coordinator.tickAll();
    await coordinator.tickAll();
    expect(reserve).not.toHaveBeenCalled();
    expect(errors).not.toHaveBeenCalled();
    expect(qualification.list(f.owner, row.id)).toEqual([]);
  } finally {
    reserve.mockRestore();
    await coordinator.stop();
  }
});

it("requires exactly the eight distinct branch and capability checks to show availability", async () => {
  const { f, row, qualification } = await setupProduction(false);
  const stored = qualification.reserve(f.owner, row.id, "qualification-view-test");
  const checks = missingQualification().map(check => ({ ...check, status: "pass" }));
  const view = (value: unknown) => qualification.view({
    ...stored, status: "checked", checks_json: JSON.stringify(value), result_json: "{}",
  });
  expect(view(checks).available).toBe(true);
  expect(view([...checks.slice(0, 7), checks[0]]).available).toBe(false);
  expect(view([...checks.slice(0, 7), { ...checks[7], capability: "unknown" }]).available).toBe(false);
});

