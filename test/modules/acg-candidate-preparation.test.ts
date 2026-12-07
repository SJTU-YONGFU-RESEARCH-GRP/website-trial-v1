import { access, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import Fastify, { type FastifyInstance } from "fastify";
import { afterEach, expect, it, vi } from "vitest";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories } from "../../server/app/db/repositories.ts";
import { candidateOptions, loadCandidateConfiguration, type CandidateTemplate } from "../../server/modules/acgCellgen/candidateConfig.ts";
import { CandidateRepository, candidateRequest } from "../../server/modules/acgCellgen/candidateRepository.ts";
import { CandidateCoordinator } from "../../server/modules/acgCellgen/candidateCoordinator.ts";
import { registerAcgCellgenRoutes } from "../../server/modules/acgCellgen/routes.ts";
import { resolveCandidateWorkflowInputs } from "../../server/modules/acgCellgen/candidateWorkflowInputs.ts";
import { loadCandidatePlan, type ConstructedCandidatePlan } from "../../server/modules/acgCellgen/candidatePlanBuilder.ts";
import { verifiedFile } from "../../server/modules/acgCellgen/diagnosticConfig.ts";
import { loadPairedIbexPlan, pairedIbexAvailability } from "../../server/modules/acgCellgen/pairedPlan.ts";
import { loadStagedSubmissionPlan } from "../../server/modules/acgCellgen/stagedSubmissionPlan.ts";
import type { AcgPairFile } from "../../shared/contracts/acgPairedIbex.ts";
import { candidateGdsConfiguration, createCandidatePreparationFixture } from "./acg-candidate-preparation-fixture.ts";

let fixture: Awaited<ReturnType<typeof createCandidatePreparationFixture>> | undefined;
let app: FastifyInstance | undefined;
afterEach(async () => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  await app?.close();
  app = undefined;
  await fixture?.cleanup();
  fixture = undefined;
});

async function setup(withGds = false) {
  const f = fixture = await createCandidatePreparationFixture();
  const inv = await f.createWorkflow();
  const nand = await f.createWorkflow({ cellName: "nand" });
  const assets = await f.createLibraryAssets(withGds ? ["keep"] : ["keep", inv.masterName]);
  const template: CandidateTemplate = {
    id: "fixture", label: "Pinned fixture template", profile: assets.baseline.profile, template: assets.template,
    baseline: { liberty: assets.baseline.liberty, lef: assets.baseline.lef },
    requiredMasters: ["keep", inv.masterName, nand.masterName], expectedSite: "core",
    nativeProfiles: f.nativeProfiles, gds: withGds ? await candidateGdsConfiguration([assets.commonGds]) : null,
  };
  const config = await f.writeAsset("candidate.json", JSON.stringify({ schemaVersion: "acg.candidate-config.v1", templates: [template] }));
  const candidates = new CandidateRepository(f.repos);
  const request = candidateRequest({
    templateId: template.id, workflowIds: [inv.id, nand.id], idempotencyKey: "fixture-candidate-0001",
  });
  const reserve = async () => {
    const selection = await resolveCandidateWorkflowInputs(f.repos, f.storage, f.owner, request.workflowIds, f.nativeProfiles);
    return candidates.reserve(f.owner, request, { config, selection, retryOf: null });
  };
  function fence(token: string) {
    f.db.sqlite.prepare("UPDATE worker_fence_generation SET token=? WHERE id=1").run(token);
  }
  return { f, inv, nand, config, template, request, candidates, reserve, fence };
}

const candidatesUrl = "/api/acg-cellgen/candidates";
function api({ f, config }: Awaited<ReturnType<typeof setup>>) {
  const server = app = Fastify();
  server.decorateRequest("edaUser", null);
  server.decorateRequest("edaCsrfHash", null);
  server.addHook("onRequest", async request => {
    const session = f.repos.sessions.resolve(String(request.headers["x-session"] ?? ""));
    request.edaUser = session?.user ?? null;
    request.edaCsrfHash = session?.csrfTokenHash ?? null;
  });
  vi.stubEnv("EDA_ACG_CANDIDATE_CONFIG_PATH", config.path);
  vi.stubEnv("EDA_ACG_CANDIDATE_CONFIG_SHA256", config.sha256);
  registerAcgCellgenRoutes(server, f.repos, f.storage);
  function sessionHeaders(userId: string) {
    const session = f.repos.sessions.create(userId, 1);
    return { "x-session": session.sessionId, "x-csrf-token": session.csrfToken };
  }
  return { server, owner: sessionHeaders(f.owner), other: sessionHeaders(f.other), sessionHeaders };
}

it("binds real staged templates to administrator-pinned assets", async () => {
  const { config, template } = await setup();
  expect((await loadCandidateConfiguration(config)).templates).toEqual([template]);
  expect(await candidateOptions(config)).toEqual({
    available: true,
    reason: null,
    templates: [{ id: template.id, label: template.label, profile: template.profile, gdsAssemblyConfigured: false }],
  });

  const original = await readFile(config.path, "utf8");
  await writeFile(config.path, original.replace(template.label, "Changed template label"));
  await expect(loadCandidateConfiguration(config)).rejects.toThrow();
  expect(await candidateOptions(config)).toMatchObject({ available: false, templates: [] });
});

it("rejects a baseline with the wrong research site before offering a template", async () => {
  const { f, template, candidates } = await setup();
  const invalid = await f.writeAsset("wrong-site-config.json", JSON.stringify({
    schemaVersion: "acg.candidate-config.v1",
    templates: [{ ...template, expectedSite: "different_research_site" }],
  }));
  await expect(loadCandidateConfiguration(invalid)).rejects.toThrow("site");
  expect(await candidateOptions(invalid)).toMatchObject({ available: false, templates: [], reason: expect.stringContaining("placement site") });
  expect(candidates.list(f.owner)).toHaveLength(0);
});

it("recovers an abandoned claim from the durable queue and fences the old worker", async () => {
  const { f, candidates, reserve, fence } = await setup();
  const row = await reserve();
  const selected = JSON.parse(row.snapshot_json).selection;
  expect(selected).toMatchObject({ diagnostic: true, qualified: false });
  expect(selected.cells.map((cell: { stages: unknown[] }) => cell.stages.length)).toEqual([5, 5]);

  fence("old-worker");
  const staleClaim = candidates.claim(f.owner, row.id, "old-worker");
  expect(staleClaim).toBeTruthy();
  expect(candidates.claim(f.owner, row.id, "old-worker")).toBeNull();
  fence("new-worker");

  const reopened = new EdaDatabase(f.dbPath);
  try {
    const recovered = new CandidateRepository(makeRepositories(reopened));
    expect(() => recovered.recover("old-worker")).toThrow();
    const coordinator = new CandidateCoordinator(recovered, f.storage, () => "new-worker");
    await coordinator.recoverExclusive();
    expect(recovered.get(f.owner, row.id)).toMatchObject({ status: "queued", snapshot_sha256: row.snapshot_sha256 });
    expect(candidates.finish(f.owner, row.id, staleClaim!, "old-worker", "failed", [])).toBe(false);
    await coordinator.tick(f.owner, row.id);
    const resumed = recovered.get(f.owner, row.id)!;
    expect(resumed).toMatchObject({ status: "pending", snapshot_sha256: row.snapshot_sha256 });
    expect(resumed.claim_token).not.toBe(staleClaim);
    expect(recovered.list(f.owner)).toHaveLength(1);
  } finally {
    reopened.close();
  }
});

it("hides foreign candidates and rejects unauthorized or caller-supplied configuration", async () => {
  const context = await setup();
  const { f, request, candidates } = context;
  const { server, owner, other, sessionHeaders } = api(context);
  const acgOnly = sessionHeaders(f.user("acg-only", ["acg"]));
  const submit = (headers: Record<string, string>, payload: object = request) =>
    server.inject({ method: "POST", url: candidatesUrl, headers, payload });

  expect((await submit({})).statusCode).toBe(401);
  expect((await submit(acgOnly)).statusCode).toBe(403);
  expect((await submit({ "x-session": owner["x-session"] })).statusCode).toBe(403);
  expect((await submit({ ...owner, "x-csrf-token": "invalid" })).statusCode).toBe(403);
  expect((await submit(other)).statusCode).toBe(404);
  for (const extra of [
    { ownerId: f.other }, { commonGds: context.config }, { requiredMasters: ["keep"] }, { qualified: true },
  ]) {
    expect((await submit(owner, { ...request, ...extra })).statusCode).toBe(400);
  }
  expect(candidates.list(f.owner)).toEqual([]);
  expect(candidates.list(f.other)).toEqual([]);

  const created = await submit(owner);
  expect(created.statusCode).toBe(200);
  const data = created.json().data;
  expect(data).toMatchObject({ status: "queued", eligibleForFlow: false, qualification: "NOT_EVALUATED", result: null });
  const selectedUrl = candidatesUrl + "/" + data.id;
  expect((await server.inject({ url: selectedUrl, headers: other })).statusCode).toBe(404);
  expect((await server.inject({ url: selectedUrl, headers: acgOnly })).statusCode).toBe(403);
  expect((await server.inject({ method: "POST", url: selectedUrl + "/cancel", headers: other })).statusCode).toBe(404);
  expect((await server.inject({ method: "POST", url: selectedUrl + "/retry", headers: other, payload: { idempotencyKey: "fixture-candidate-retry" } })).statusCode).toBe(404);
  expect((await server.inject({ url: candidatesUrl, headers: other })).json().data).toEqual([]);
  expect((await server.inject({ url: candidatesUrl, headers: owner })).json().data).toEqual([data]);
  expect(created.body).not.toContain(f.root);
  expect(created.body).not.toContain(context.config.sha256);
});

it("deduplicates reordered workflow selections and rejects a changed payload with the same key", async () => {
  const context = await setup();
  const { f, request, candidates } = context;
  const { server, owner } = api(context);
  const submit = (payload: object) => server.inject({ method: "POST", url: candidatesUrl, headers: owner, payload });
  const [first, repeated] = await Promise.all([
    submit(request),
    submit({ ...request, workflowIds: [...request.workflowIds].reverse() }),
  ]);
  expect([first.statusCode, repeated.statusCode]).toEqual([200, 200]);
  expect(first.json().data).toEqual(repeated.json().data);
  expect(candidates.list(f.owner)).toHaveLength(1);

  const idempotencyKey = "fixture-candidate-changed";
  const conflicting = await Promise.all([
    submit({ ...request, idempotencyKey, workflowIds: [context.inv.id] }),
    submit({ ...request, idempotencyKey, workflowIds: [context.nand.id] }),
  ]);
  expect(conflicting.map(response => response.statusCode).sort()).toEqual([200, 409]);
  expect(candidates.list(f.owner)).toHaveLength(2);
});

it("requires session CSRF to cancel and fences a preparation already claimed by the worker", async () => {
  const context = await setup();
  const { f, candidates, reserve, fence } = context;
  const { server, owner } = api(context);
  const row = await reserve();
  fence("worker");
  const claim = candidates.claim(f.owner, row.id, "worker");
  const url = candidatesUrl + "/" + row.id + "/cancel";
  const cancel = (headers: Record<string, string>, payload?: object) => server.inject({ method: "POST", url, headers, payload });
  expect((await cancel({ "x-session": owner["x-session"] })).statusCode).toBe(403);
  expect((await cancel(owner, { status: "cancelled" })).statusCode).toBe(400);
  expect(candidates.get(f.owner, row.id)?.status).toBe("preparing");

  const cancelled = await cancel(owner);
  expect(cancelled.statusCode).toBe(200);
  expect(cancelled.json().data).toMatchObject({ status: "cancelled", cancelRequested: true, result: null });
  expect((await cancel(owner, {})).json().data).toEqual(cancelled.json().data);
  expect(candidates.finish(f.owner, row.id, claim!, "worker", "failed", [])).toBe(false);
  expect(candidates.claim(f.owner, row.id, "worker")).toBeNull();
});

it("keeps missing common GDS pending with an actionable issue and allows a durable owner retry", async () => {
  const context = await setup();
  const { f, candidates, request, fence } = context;
  const { server, owner } = api(context);
  const created = await server.inject({ method: "POST", url: candidatesUrl, headers: owner, payload: request });
  expect(created.statusCode).toBe(200);
  const id = created.json().data.id;
  const before = candidates.get(f.owner, id)!;

  const report = vi.fn();
  fence("worker");
  const coordinator = new CandidateCoordinator(candidates, f.storage, () => "worker", report);
  await coordinator.tick(f.owner, id);
  expect(report).not.toHaveBeenCalled();

  const url = candidatesUrl + "/" + id;
  const pending = (await server.inject({ url, headers: owner })).json().data;
  expect(pending).toMatchObject({
    id, status: "pending", cancelRequested: false, qualification: "NOT_EVALUATED", eligibleForFlow: false, result: null,
    issues: [{ code: "COMMON_GDS_CONFIGURATION_REQUIRED", message: expect.stringMatching(/administrator.*GDS.*retry/i) }],
  });
  expect(candidates.get(f.owner, id)?.snapshot_sha256).toBe(before.snapshot_sha256);
  await expect(access(path.join(f.storage.root, "candidate-preparations", id))).rejects.toMatchObject({ code: "ENOENT" });
  expect(f.db.sqlite.prepare("SELECT COUNT(*) AS count FROM acg_paired_ibex_runs").get()?.count).toBe(0);

  const retry = (headers: Record<string, string>, payload: object) =>
    server.inject({ method: "POST", url: url + "/retry", headers, payload });
  const payload = { idempotencyKey: "fixture-candidate-retry" };
  expect((await retry({ "x-session": owner["x-session"] }, payload)).statusCode).toBe(403);
  expect((await retry(owner, { ...payload, config: context.config })).statusCode).toBe(400);
  const retried = await retry(owner, payload);
  expect(retried.statusCode).toBe(200);
  const retriedCandidate = retried.json().data;
  expect(retriedCandidate).toMatchObject({
    retryOf: id, status: "queued", workflowIds: request.workflowIds, eligibleForFlow: false,
  });
  expect(retriedCandidate.id).not.toBe(id);
  expect((await retry(owner, payload)).json().data).toEqual(retriedCandidate);
  expect((await server.inject({ url, headers: owner })).json().data).toEqual(pending);
});

it.each(["configuration", "workflow artifact"] as const)("fails closed when the reserved %s changes", async change => {
  const { f, inv, config, template, candidates, reserve, fence } = await setup();
  const row = await reserve();
  if (change === "configuration") {
    const replacement = await f.writeAsset("candidate.json", JSON.stringify({
      schemaVersion: "acg.candidate-config.v1",
      templates: [{ ...template, label: "Valid replacement template" }],
    }));
    expect(replacement.sha256).not.toBe(config.sha256);
    expect((await candidateOptions(replacement)).available).toBe(true);
  } else {
    await writeFile(inv.files.liberty!, "modified diagnostic artifact");
  }

  const report = vi.fn();
  fence("worker");
  await new CandidateCoordinator(candidates, f.storage, () => "worker", report).tick(f.owner, row.id);
  const after = candidates.get(f.owner, row.id)!;
  expect(after.snapshot_sha256).toBe(row.snapshot_sha256);
  expect(candidates.view(after)).toMatchObject({
    status: "failed", eligibleForFlow: false, qualification: "NOT_EVALUATED", result: null,
  });
  expect(candidates.view(after).issues.length).toBeGreaterThan(0);
  expect(report).toHaveBeenCalled();
  await expect(access(path.join(f.storage.root, "candidate-preparations", row.id))).rejects.toMatchObject({ code: "ENOENT" });
});

it("commits a diagnostic package through real Python GDS, library assembly, and both plan validators", async () => {
  const context = await setup(true);
  const { f, inv, nand, candidates, request, template, fence } = context;
  const { server, owner } = api(context);
  const created = await server.inject({ method: "POST", url: candidatesUrl, headers: owner, payload: request });
  expect(created.statusCode).toBe(200);
  const id = created.json().data.id;

  const errors: unknown[] = [];
  fence("worker");
  const coordinator = new CandidateCoordinator(candidates, f.storage, () => "worker", error => errors.push(error));
  await coordinator.tick(f.owner, id);
  expect(errors).toEqual([]);

  const read = await server.inject({ url: candidatesUrl + "/" + id, headers: owner });
  expect(read.statusCode).toBe(200);
  const row = candidates.get(f.owner, id)!;
  const prepared = JSON.parse(row.result_json!) as ConstructedCandidatePlan & { provenance: AcgPairFile };
  const { provenance, ...plan } = prepared;
  expect(read.json().data).toMatchObject({
    id, status: "constructed", eligibleForFlow: false, qualification: "NOT_EVALUATED", issues: [],
    result: {
      manifestSha256: plan.manifest.sha256,
      stagedPlanSha256: plan.stagedPlan.sha256,
      qualificationPlanSha256: plan.qualificationPlan.sha256,
    },
  });
  expect(read.body).not.toContain(f.root);
  expect(await loadCandidatePlan(plan.manifest)).toEqual(plan);
  const evidence = JSON.parse((await verifiedFile(provenance)).toString("utf8"));
  expect(evidence).toMatchObject({
    snapshotSha256: row.snapshot_sha256, plans: plan.manifest, eligibleForFlow: false, qualification: "NOT_EVALUATED",
  });
  const gds = JSON.parse((await verifiedFile(evidence.gds)).toString("utf8"));
  expect(gds).toMatchObject({
    eligible: false,
    identity: { candidates: expect.arrayContaining([
      { master: inv.masterName, gds: { path: inv.files.gds, sha256: inv.refs.gds!.sha256 } },
      { master: nand.masterName, gds: { path: nand.files.gds, sha256: nand.refs.gds!.sha256 } },
    ]) },
  });

  const original = await loadStagedSubmissionPlan(template.template);
  const staged = await loadStagedSubmissionPlan(plan.stagedPlan);
  const paired = await loadPairedIbexPlan(plan.qualificationPlan);
  expect(staged.inputs.common).toEqual({ ...original.inputs.common, commonGds: paired.common.gds });
  expect(staged.inputs.branches.reference).toEqual(original.inputs.branches.reference);
  expect(staged.inputs.branches).toEqual(paired.branches);
  expect(staged.qualificationPlan).toEqual(plan.qualificationPlan);
  expect(paired.common.gds.sha256).toBe(gds.commonGdsSha256);
  expect(JSON.parse((await verifiedFile(paired.common.masterList)).toString("utf8"))).toEqual([...template.requiredMasters].sort());
  const liberty = (await verifiedFile(paired.branches.treatment.liberty)).toString("utf8");
  const lef = (await verifiedFile(paired.branches.treatment.lef)).toString("utf8");
  for (const master of template.requiredMasters) {
    expect(liberty).toContain('cell("' + master + '")');
    expect(lef).toContain("MACRO " + master);
  }
  expect((await pairedIbexAvailability(plan.qualificationPlan)).available).toBe(false);
  expect(f.db.sqlite.prepare("SELECT COUNT(*) AS count FROM acg_paired_ibex_runs").get()?.count).toBe(0);
}, 15000);

it("fences publication after an awaited post-assembly digest and recovers the same frozen candidate", async () => {
  const { f, candidates, reserve, fence } = await setup(true);
  const row = await reserve();
  const digest = f.storage.digest.bind(f.storage);
  let fenceLost = false;
  const digestSpy = vi.spyOn(f.storage, "digest").mockImplementation(async relativePath => {
    const actual = await digest(relativePath);
    if (!fenceLost && candidates.get(f.owner, row.id)?.phase === "constructing-plans") {
      fence("new-worker");
      fenceLost = true;
    }
    return actual;
  });
  const previousErrors = vi.fn();
  fence("old-worker");
  await new CandidateCoordinator(candidates, f.storage, () => "old-worker", previousErrors).tick(f.owner, row.id);
  expect(fenceLost).toBe(true);
  expect(previousErrors).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringMatching(/fence lost/) }));
  const interrupted = candidates.get(f.owner, row.id)!;
  expect(candidates.view(interrupted)).toMatchObject({ status: "preparing", result: null });
  await expect(access(path.join(f.storage.root, "candidate-preparations", row.id, "preparation-manifest.json")))
    .rejects.toMatchObject({ code: "ENOENT" });

  digestSpy.mockRestore();
  const recoveryErrors: unknown[] = [];
  const recovered = new CandidateCoordinator(candidates, f.storage, () => "new-worker", error => recoveryErrors.push(error));
  await recovered.recoverExclusive();
  await recovered.tick(f.owner, row.id);
  expect(recoveryErrors).toEqual([]);
  expect(candidates.get(f.owner, row.id)).toMatchObject({
    status: "constructed", snapshot_sha256: row.snapshot_sha256,
  });
}, 15000);

it("processes authorized work behind queued rows whose owner lost access", async () => {
  const { f, candidates, config, request, reserve, fence } = await setup();
  const source = await f.createWorkflow({ ownerId: f.other, cellName: "other_inv" });
  const selection = await resolveCandidateWorkflowInputs(f.repos, f.storage, f.other, [source.id]);
  for (let index = 0; index < 4; index++) {
    const earlier = candidates.reserve(f.other, {
      ...request, workflowIds: [source.id], idempotencyKey: "revoked-candidate-" + index,
    }, { config, selection, retryOf: null });
    f.db.sqlite.prepare("UPDATE acg_candidate_preparations SET created_at=? WHERE id=?")
      .run("2000-01-01T00:00:00.000Z", earlier.id);
  }
  const authorized = await reserve();
  f.repos.users.patch(f.other, { allowedModules: ["acg"] });

  fence("worker");
  const coordinator = new CandidateCoordinator(candidates, f.storage, () => "worker");
  coordinator.start();
  try {
    await vi.waitFor(() => expect(candidates.get(f.owner, authorized.id)?.status).toBe("pending"), { timeout: 3000 });
  } finally {
    await coordinator.stop();
  }
  expect(candidates.list(f.other).every(row => row.result_json === null)).toBe(true);
});
