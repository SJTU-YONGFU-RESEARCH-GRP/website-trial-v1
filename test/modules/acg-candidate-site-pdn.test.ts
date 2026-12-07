import Fastify from "fastify";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { registerCandidateRoutes } from "../../server/modules/acgCellgen/candidateRoutes.ts";
import { DtcoCandidateQualification } from "../../src/pages/dtco/DtcoCandidateQualification.tsx";
import { afterEach, expect, it, vi } from "vitest";
import { ModuleRegistry } from "../../server/app/modules/registry.ts";
import { CandidateQualificationRepository } from "../../server/modules/acgCellgen/candidateQualificationRepository.ts";
import { CandidateRepository, candidateRequest } from "../../server/modules/acgCellgen/candidateRepository.ts";
import { prepareCandidateSitePdn } from "../../server/modules/acgCellgen/candidateSitePdn.ts";
import type { CandidateWorkflowInputs } from "../../server/modules/acgCellgen/candidateWorkflowInputs.ts";
import type { JobStatus } from "../../shared/contracts/v1.ts";
import { createCandidatePreparationFixture } from "./acg-candidate-preparation-fixture.ts";

const mocks = vi.hoisted(() => ({
  loadConfig: vi.fn(), enqueue: vi.fn(), makeRequest: vi.fn(), makeRegistry: vi.fn(),
}));
vi.mock("../../server/modules/acgCellgen/sitePdnBootstrap.ts", () => ({ loadSitePdnRuntimeConfig: mocks.loadConfig }));
vi.mock("../../server/modules/acgCellgen/sitePdnChild.ts", async importOriginal => ({
  ...await importOriginal<typeof import("../../server/modules/acgCellgen/sitePdnChild.ts")>(),
  enqueueSitePdnChild: mocks.enqueue,
}));
vi.mock("../../server/modules/acgCellgen/sitePdnResult.ts", () => ({
  materializeSitePdnMeasurementRequest: mocks.makeRequest,
  materializeSitePdnRegistry: mocks.makeRegistry,
}));

const fixtures: Array<Awaited<ReturnType<typeof createCandidatePreparationFixture>>> = [];
afterEach(async () => {
  vi.restoreAllMocks();
  vi.resetAllMocks();
  await Promise.all(fixtures.splice(0).map(fixture => fixture.cleanup()));
});
const ref = (name: string) => ({ path: "/fixture/" + name, sha256: "a".repeat(64) });

async function setup(status: JobStatus | ((index: number) => JobStatus)) {
  const fixture = await createCandidatePreparationFixture();
  fixtures.push(fixture);
  const { db, repos, storage, owner } = fixture;
  const candidates = new CandidateRepository(repos);
  const qualifications = new CandidateQualificationRepository(repos);
  const fence = "site-pdn-test-fence";
  db.sqlite.prepare("UPDATE worker_fence_generation SET token=? WHERE id=1").run(fence);
  const selection: CandidateWorkflowInputs = {
    schemaVersion: "acg.candidate-workflow-inputs.v1", ownerId: owner, profile: "sky130-legacy",
    variables: { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 },
    imageDigest: "a".repeat(64), nativeProfileSha256: null, cells: [], diagnostic: true, qualified: false,
  };
  const config = ref("config.json");
  const candidate = candidates.reserve(owner, candidateRequest({
    templateId: "fixture", workflowIds: ["00000000-0000-4000-8000-000000000001"], idempotencyKey: "site-pdn-candidate",
  }), { config, selection, retryOf: null });
  const claim = candidates.claim(owner, candidate.id, fence)!;
  expect(candidates.finish(owner, candidate.id, claim, fence, "constructed", [])).toBe(true);
  const qualification = qualifications.reserve(owner, candidate.id, "automatic").id;
  const token = qualifications.claim(qualifications.get(owner, qualification)!, fence)!;
  const active = () => qualifications.active(owner, qualification, token, fence);
  const controller = new AbortController();
  const cancelJob = vi.fn();
  const requestCancel = vi.spyOn(repos.jobs, "requestCancel");
  const fixtureSource = ref("fixture.py"), measurementSource = ref("measure.py");
  mocks.loadConfig.mockResolvedValue({
    fixtureSource, fixtureClosure: [fixtureSource], measurementSource, measurementClosure: [measurementSource],
  });
  const enqueued: string[] = [];
  mocks.enqueue.mockImplementation(async (_repos, _storage, _registry, _owner, _qualification, _token, _fence, id: string) => {
    enqueued.push(id);
    db.sqlite.prepare("UPDATE jobs SET status=? WHERE id=?").run(typeof status === "function" ? status(enqueued.length - 1) : status, id);
  });
  const reference = { liberty: ref("reference.lib"), lef: ref("reference.lef") };
  const treatment = { liberty: ref("treatment.lib"), lef: ref("treatment.lef") };
  mocks.makeRequest.mockResolvedValue(ref("measurement.json"));
  const outputs = {
    reference: { request: {}, registryRef: ref("reference-registry.json") },
    treatment: { request: {}, registryRef: ref("treatment-registry.json") },
  };
  mocks.makeRegistry.mockImplementation(async (_r, _s, _o, _q, _t, _f, branch: keyof typeof outputs) => outputs[branch]);
  const run = () => prepareCandidateSitePdn({
    repos, storage, registry: new ModuleRegistry(), owner, qualification, token, fence, config,
    technologyLef: ref("technology.lef"), commonGds: ref("common.gds"),
    catalog: { reference: ref("reference-catalog.json"), treatment: ref("treatment-catalog.json") },
    branches: { reference, treatment }, masters: { reference: ["A"], treatment: ["B"] }, placement: {},
    active, signal: controller.signal, cancelJob,
  });
  const loseFence = () => db.sqlite.prepare("UPDATE worker_fence_generation SET token=? WHERE id=1").run("replacement-fence");
  const view = () => qualifications.view(qualifications.get(owner, qualification)!);
  return { run, outputs, enqueued, controller, loseFence, requestCancel, cancelJob, repos, view, owner, other:fixture.other };
}

it("stops at an interrupted Site/PDN child", async () => {
  const { run, enqueued, cancelJob } = await setup("interrupted");
  await expect(run()).rejects.toThrow("SITE/PG child failed");
  expect(enqueued).toHaveLength(1);
  expect(mocks.makeRequest).not.toHaveBeenCalled();
  expect(cancelJob).not.toHaveBeenCalled();
});

it.each([0, 1])("preserves treatment jobs when reference child %i fails", async failedIndex => {
  const { run, enqueued, repos, view } = await setup(index => index === failedIndex ? "failed" : "succeeded");
  const outcome = await run();
  expect(outcome.reference).toEqual({failedStage:failedIndex===0?"fixture":"measurement",jobId:enqueued[failedIndex]});
  expect(outcome.treatment).toHaveProperty("registryRef");
  expect(enqueued).toHaveLength(failedIndex + 3);
  const {sitePdnJobs, available} = view();
  expect(available).toBe(false);
  expect(sitePdnJobs?.map(job => job.jobId)).toEqual(enqueued);
  expect(sitePdnJobs?.[failedIndex]).toEqual({branch:"reference",kind:failedIndex===0?"fixture":"measurement",jobId:enqueued[failedIndex],status:"failed"});
  expect(sitePdnJobs?.slice(-2).map(job => [job.branch,job.kind,job.status])).toEqual([
    ["treatment","fixture","succeeded"], ["treatment","measurement","succeeded"],
  ]);
  expect(enqueued.slice(-2).map(id => repos.jobs.get(id)?.status)).toEqual(["succeeded", "succeeded"]);
  expect(mocks.makeRegistry.mock.calls.map(args => args[6])).toEqual(["treatment"]);
});

it("reads mixed branch results through the owner API and renders each stage on its branch", async () => {
  const {run, repos, owner, other, view} = await setup(index => index===1 ? "failed" : "succeeded");
  expect((await run()).reference).toHaveProperty("failedStage","measurement");
  const app = Fastify();
  app.decorateRequest("edaUser", null);
  app.addHook("onRequest", async request => {
    request.edaUser = repos.sessions.resolve(String(request.headers["x-session"]))?.user ?? null;
  });
  registerCandidateRoutes(app, repos);
  try {
    const url = "/api/acg-cellgen/candidates/"+view().candidateId+"/qualification";
    const get = (id:string) => app.inject({url, headers:{"x-session":repos.sessions.create(id,1).sessionId}});
    expect((await get(other)).statusCode).toBe(404);
    const response = await get(owner);
    expect(response.statusCode).toBe(200);
    const [row] = response.json().data;
    expect(row.sitePdnJobs).toEqual(view().sitePdnJobs);
    const html = renderToStaticMarkup(createElement(DtcoCandidateQualification,{row, busy:false,readOnly:true,onCheck:vi.fn(),onCancel:vi.fn()}));
    for(const job of view().sitePdnJobs!) {
      const branch = job.branch==="reference" ? "Reference" : "Treatment";
      const stage = job.kind==="fixture" ? "OpenROAD placement" : "KLayout measurement";
      const resultRow = html.split("</tr>").find(part=>part.includes("<td>"+branch+"</td>") && part.includes("Placement site and power network"));
      expect(resultRow).toContain(stage+" · "+job.status+" · <code>"+job.jobId+"</code>");
    }
  } finally {
    await app.close();
  }
});

it("reuses all four succeeded Site/PDN children on re-entry", async () => {
  const { run, outputs, enqueued, repos } = await setup("succeeded");
  await expect(run()).resolves.toEqual(outputs);
  expect(new Set(enqueued).size).toBe(4);
  const fixtureRows = repos.database.sqlite.prepare(
    "SELECT branch, request_json FROM acg_qualification_site_pdn_children WHERE kind='fixture' ORDER BY branch",
  ).all() as { branch: string; request_json: string }[];
  expect(fixtureRows.map(row => [row.branch, JSON.parse(row.request_json).inputs.catalog])).toEqual([
    ["reference", ref("reference-catalog.json")],
    ["treatment", ref("treatment-catalog.json")],
  ]);
  await expect(run()).resolves.toEqual(outputs);
  expect(mocks.enqueue).toHaveBeenCalledTimes(4);
  expect(mocks.makeRegistry).toHaveBeenCalledTimes(4);
});

it.each(["abort", "fence"] as const)("cancels a running Site/PDN child on %s while waiting", async cause => {
  const { run, enqueued, controller, loseFence, requestCancel, cancelJob, repos } = await setup("running");
  const preparation = run();
  const stopped = expect(preparation).rejects.toThrow(cause === "abort" ? /aborted/i : /fence lost/i);
  await vi.waitFor(() => expect(repos.jobs.get(enqueued[0] ?? "")?.status).toBe("running"));
  if (cause === "abort") controller.abort();
  else loseFence();
  await stopped;
  const child = enqueued[0]!;
  expect(enqueued).toHaveLength(1);
  expect(requestCancel).toHaveBeenCalledWith(child);
  expect(repos.jobs.isCancelRequested(child)).toBe(true);
  expect(cancelJob).toHaveBeenCalledWith(child);
  expect(mocks.makeRequest).not.toHaveBeenCalled();
  expect(mocks.makeRegistry).not.toHaveBeenCalled();
});
