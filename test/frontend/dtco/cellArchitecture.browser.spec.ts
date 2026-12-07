import { expect, test } from "@playwright/test";
import fs from "node:fs/promises";
import { options } from "./fixtures";

// Browser-only intercepted fixtures. These never claim native execution evidence.
const researchOptions = {
  available: false, reason: "Test-only: verified digest-bound native runtime unavailable.",
  profiles: ["gf180-strict", "sky130-legacy"],
  controls: { cell_height_tracks: "unavailable", pin_access_count: "unavailable", pin_offset_phase: "unavailable", tx_arrangement: "unavailable", vth0Scale: "unavailable" },
  researchNotice: "Test-only research inspection.",
};
const rejected = {
  id: "test-only-rejected-attempt", profile: "sky130-legacy", cellName: "test-only-inverter",
  variables: { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 },
  status: "rejected", code: "TOOL_CRASH", createdAt: "2026-11-17T00:00:00Z",
  diagnosis: { metricCount: 0, mismatches: [], issueCount: 1 },
};
const evidenceDir = "/home/duhaochen/AI-Core-Workshop/evidence";

test("cell architecture shows loading, unavailable native controls and recorded rejection without fabricated PPA", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    const json = (data: unknown) => route.fulfill({ json: { schemaVersion: "eda.api.v1", data } });
    if (path === "/api/auth/me") return json({ user: null, csrfToken: "test-only" });
    if (path === "/api/acg-cellgen/experimental-options") return json({ available: false, reason: researchOptions.reason, profile: 'sky130-legacy', cellName: 'sky130_inverter', heights: [], nfetVth0Scales: [], researchNotice: 'Test-only unavailable catalog' });
    if (path === "/api/acg-cellgen/options") { await gate; return json(researchOptions); }
    if (path === "/api/acg-cellgen/attempts") return json([rejected]);
    if (path === "/api/dtco/options") return json(options);
    return json([]);
  });
  await page.goto("/dtco?workflow=cell-architecture");
  const input = page.getByRole("tabpanel", { name: "Input" });
  await expect(input.getByText("Loading native cell architecture capabilities…")).toBeVisible();
  await expect(input.getByRole("button", { name: "Submit experimental INV" })).toBeDisabled();
  release();
  await expect(input.getByText(/Test-only: verified digest-bound native runtime unavailable/).first()).toBeVisible();
  await expect(input.getByLabel("Cell height (tracks)")).toBeDisabled();
  await expect(input.getByLabel("NMOS nominal vth0 scale")).toBeDisabled();
  await expect(input.getByText(/Research only:/)).toBeVisible();
  await fs.mkdir(evidenceDir, { recursive: true });
  await page.screenshot({ path: evidenceDir + "/m2-cell-architecture-input.png", fullPage: true });
  await page.getByRole("tab", { name: "Results" }).click();
  const results = page.getByRole("tabpanel", { name: "Results" });
  await results.getByRole("button", { name: "Select results…" }).click();
  await results.getByLabel(/Select test-only-inverter/).check();
  await results.getByLabel("Search DTCO results").press("Escape");
  await expect(results.getByText(/TOOL_CRASH: 1 recorded issues/).first()).toBeVisible();
  await expect(results.getByText(/0 of 3 statuses recorded/).first()).toBeVisible();
  await expect(results.getByRole("link", { name: "Download recorded GDS" })).toHaveCount(0);
  await expect(results.getByRole("img", { name: /PPA comparison radar/ })).toHaveCount(0);
  await expect(results.locator("details.dtco-combined-details").first()).not.toHaveAttribute("open");
  await expect(results.getByText(/Research only:/)).toBeVisible();
  await page.screenshot({ path: evidenceDir + "/m2-cell-architecture-results.png", fullPage: true });
  await page.getByRole("tab", { name: "Input" }).click();
  await page.getByLabel("DTCO workflow").selectOption("scan");
  await page.getByRole("tab", { name: "Results" }).click();
  await expect(results.getByText(/TOOL_CRASH: 1 recorded issues/).first()).toBeVisible();
});

test("cell architecture surfaces request errors and refresh recovers only to unavailable state", async ({ page }) => {
  let fail = true;
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    const json = (data: unknown) => route.fulfill({ json: { schemaVersion: "eda.api.v1", data } });
    if (path === "/api/auth/me") return json({ user: null, csrfToken: "test-only" });
    if (path.startsWith("/api/acg-cellgen/") && fail) return route.fulfill({ status: 503, json: { error: { code: "TEST_ONLY", message: "Test-only registry request failed" } } });
    if (path === "/api/acg-cellgen/experimental-options") return json({ available: false, reason: researchOptions.reason, profile: 'sky130-legacy', cellName: 'sky130_inverter', heights: [], nfetVth0Scales: [], researchNotice: 'Test-only unavailable catalog' });
    if (path === "/api/acg-cellgen/options") return json(researchOptions);
    if (path === "/api/acg-cellgen/attempts") return json([]);
    if (path === "/api/dtco/options") return json(options);
    return json([]);
  });
  await page.goto("/dtco?workflow=cell-architecture");
  const input = page.getByRole("tabpanel", { name: "Input" });
  await expect(input.getByRole("alert")).toContainText("Test-only registry request failed");
  await expect(input.getByRole("button", { name: "Submit experimental INV" })).toBeDisabled();
  await page.getByRole("tab", { name: "Results" }).click();
  await expect(page.getByRole("tabpanel", { name: "Results" }).getByRole("alert")).toContainText("Cell architecture attempts could not be loaded");
  fail = false;
  await page.getByRole("tab", { name: "Input" }).click();
  await input.getByRole("button", { name: "Refresh native capabilities and attempts" }).click();
  await expect(input.getByRole("alert")).toHaveCount(0);
  await expect(input.getByRole("button", { name: "Submit experimental INV" })).toBeDisabled();
});

test("early generation, LEF and PV workflow failures share comparison and retained artifact details", async ({ page }) => {
  // Intercepted test-only workflows; these are not executed native jobs.
  const workflows = ["generate", "lef", "pv"].map(kind => ({
    id: "test-only-" + kind, profile: "sky130-legacy", cellName: "test-only-" + kind, variables: rejected.variables,
    status: "failed", createdAt: rejected.createdAt,
    stages: [{ kind, status: "failed", errorCode: "TEST_ONLY_" + kind.toUpperCase(), artifacts: [{ id: "test-only-report-" + kind, role: kind + ".failure-report", sizeBytes: 42, sha256: "a".repeat(64) }] }],
  }));
  const requests: { method: string; path: string }[] = [];
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    requests.push({ method: route.request().method(), path });
    const json = (data: unknown) => route.fulfill({ json: { schemaVersion: "eda.api.v1", data } });
    if (path === "/api/auth/me") return json({ user: null, csrfToken: "test-only" });
    if (path === "/api/acg-cellgen/experimental-options") return json({ available: false, reason: researchOptions.reason, profile: 'sky130-legacy', cellName: 'sky130_inverter', heights: [], nfetVth0Scales: [], researchNotice: 'Test-only unavailable catalog' });
    if (path === "/api/acg-cellgen/options") return json(researchOptions);
    if (path === "/api/acg-cellgen/workflows") return json(workflows);
    if (path === '/api/dtco/scans') return json([{ id: 'test-only-scan', status: 'failed', createdAt: rejected.createdAt }]);
    if (path === '/api/dtco/scans/test-only-scan') return json({ id: 'test-only-scan', status: 'failed', runs: [{ id: 'test-only-scan-run', widthUm: 1, lengthUm: .15, seed: 1, status: 'failed', stages: [{ kind: 'lef', status: 'failed', errorCode: 'TEST_ONLY_SCAN' }], artifacts: [{ role: 'scan-report', href: '/api/artifacts/test-only-scan-report/download', sha256: 'b'.repeat(64) }] }] });
    if (path === "/api/dtco/options") return json(options);
    if (path.startsWith("/api/artifacts/")) return route.fulfill({ body: "test-only retained report", contentType: "application/json" });
    return json([]);
  });
  await page.goto("/dtco?workflow=cell-architecture");
  await page.getByRole("tab", { name: "Results" }).click();
  const results = page.getByRole("tabpanel", { name: "Results" });
  await expect(results.getByRole('button', { name: 'Select results…' })).toHaveCount(1);
  await results.getByRole('button', { name: 'Select results…' }).click();
  for (const kind of ["generate", "lef", "pv"]) await results.getByLabel(new RegExp("Select test-only-" + kind)).check();
  await results.getByLabel(/Select NMOS W\/L scan/).check();
  await results.getByLabel('Search DTCO results').press('Escape');
  await expect(results.getByRole('columnheader', { name: /NMOS W\/L scan/ })).toBeVisible();
  for (const kind of ["generate", "lef", "pv"]) await expect(results.getByText("TEST_ONLY_" + kind.toUpperCase()).first()).toBeVisible();
  const details = results.locator('details.dtco-combined-details').first();
  await expect(details).not.toHaveAttribute('open');
  await expect(results.getByRole('img', { name: /PPA comparison radar/ })).toHaveCount(0);
  await details.locator(':scope > summary').click();
  await details.getByText('Selected run details and provenance', { exact: true }).click();
  const report = details.getByRole('link', { name: 'lef: lef.failure-report', exact: true });
  await expect(report).toHaveAttribute('href', '/api/artifacts/test-only-report-lef/download');
  const beforeRefresh = requests.length;
  await results.getByRole('button', { name: 'Refresh Results', exact: true }).click();
  await expect.poll(() => requests.slice(beforeRefresh).some(request => request.path === '/api/acg-cellgen/workflows')).toBe(true);
  await expect.poll(() => requests.slice(beforeRefresh).some(request => request.path === '/api/dtco/scans')).toBe(true);
  expect(requests.slice(beforeRefresh).every(request => request.method === 'GET')).toBe(true);
  await expect(results.getByText('Applied native parameters: unavailable · no application metadata recorded.').first()).toBeVisible();
  await fs.mkdir(evidenceDir, { recursive: true });
  await page.screenshot({ path: evidenceDir + "/m2-cell-architecture-stage-failures-test-only.png", fullPage: true });
});

test('test-only experimental submission preserves retry identity and opens the shared comparison', async ({ page }) => {
  // Intercepted UI fixture only: no real native workflow or qualification is claimed.
  const requests: Record<string, unknown>[] = []; let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    const json = (data: unknown) => route.fulfill({ json: { schemaVersion: 'eda.api.v1', data } });
    if (path === '/api/auth/me') return json({ user: { id: 'test-only-owner', username: 'test-only-owner', role: 'user', allowedModules: ['acg'] }, csrfToken: 'test-only-csrf' });
    if (path === '/api/acg-cellgen/options') return json(researchOptions);
    if (path === '/api/acg-cellgen/experimental-options') return json({ available: true, reason: null, profile: 'sky130-legacy', cellName: 'sky130_inverter', heights: [7, 9], nfetVth0Scales: [.95, 1, 1.05], researchNotice: 'Test-only experimental catalog' });
    if (path === '/api/acg-cellgen/experimental-workflows') { requests.push(route.request().postDataJSON()); if (requests.length === 1) { await gate; return route.fulfill({ status: 503, json: { schemaVersion: 'eda.api.v1', error: { code: 'TEST_ONLY_ERROR', message: 'Test-only submission interrupted' } } }); } return json({ id: 'test-only-submission', status: 'queued' }); }
    if (path === '/api/acg-cellgen/workflows') return json(requests.length >= 2 ? [{ id: 'test-only-submission', profile: 'sky130-legacy', cellName: 'sky130_inverter', variables: { ...rejected.variables, cell_height_tracks: 9, vth0Scale: .95 }, status: 'failed', createdAt: rejected.createdAt, stages: [{ kind: 'generate', status: 'failed', errorCode: 'TEST_ONLY_NATIVE_FAILURE', artifacts: [] }] }] : []);
    if (path === '/api/dtco/options') return json(options);
    return json([]);
  });
  await page.goto('/dtco?workflow=cell-architecture'); const input = page.getByRole('tabpanel', { name: 'Input' });
  await expect(input.getByRole('button', { name: 'Submit experimental INV' })).toBeEnabled();
  await input.getByLabel('Cell height (tracks)').selectOption('9'); await input.getByLabel('NMOS nominal vth0 scale').selectOption('0.95');
  await expect(input.getByLabel('Pin access count')).toBeDisabled(); await expect(input.getByLabel('Pin offset phase')).toBeDisabled(); await expect(input.getByLabel('Transistor arrangement')).toBeDisabled();
  await input.getByRole('button', { name: 'Submit experimental INV' }).click(); await expect(input.getByRole('button', { name: 'Submitting…' })).toBeDisabled(); release();
  await expect(input.getByRole('alert')).toContainText('Test-only submission interrupted'); await input.getByRole('button', { name: 'Refresh native capabilities and attempts' }).click();
  await input.getByRole('button', { name: 'Submit experimental INV' }).click();
  const results = page.getByRole('tabpanel', { name: 'Results' }); await expect(results).toBeVisible(); await expect(results.getByText('TEST_ONLY_NATIVE_FAILURE').first()).toBeVisible();
  expect(requests).toHaveLength(2); expect(requests[0]).toEqual(requests[1]); expect(requests[0]).toMatchObject({ cellHeightTracks: 9, nfetVth0Scale: .95 }); expect(Object.keys(requests[0]).sort()).toEqual(['cellHeightTracks', 'idempotencyKey', 'nfetVth0Scale']);
  await expect(results.locator('details.dtco-combined-details').first()).not.toHaveAttribute('open'); await expect(results.getByText('PPA: Unavailable · not computed')).toBeVisible();
});

test('test-only owner switch clears hook data and ignores a deferred prior-owner submission', async ({ page }) => {
  // Real React hook, intercepted transport only; no native execution evidence.
  let owner = 'a', releasePost!: () => void, releaseB!: () => void;
  const postGate = new Promise<void>(resolve => { releasePost = resolve; }), bGate = new Promise<void>(resolve => { releaseB = resolve; });
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname; const json = (data: unknown) => route.fulfill({ json: { schemaVersion: 'eda.api.v1', data } });
    if (path === '/api/acg-cellgen/experimental-workflows') { await postGate; return json({ id: 'private-owner-a-submission', status: 'queued' }); }
    if (path === '/api/acg-cellgen/workflows') { const capturedOwner = owner; if (capturedOwner === 'b') await bGate; return json([{ id: 'private-owner-' + capturedOwner, status: 'awaiting-qualification', stages: [] }]); }
    if (path === '/api/acg-cellgen/experimental-options') return json({ available: true, reason: null, profile: 'sky130-legacy', cellName: 'sky130_inverter', heights: [7, 9], nfetVth0Scales: [.95, 1, 1.05], researchNotice: 'test-only' });
    return json([]);
  });
  await page.goto('/'); await page.evaluate(async () => { const host = document.createElement('div'); document.body.append(host); const module = await import('/test/frontend/dtco/cellArchitectureOwnerHarness.tsx'); module.mountOwnerHarness(host); });
  const harness = page.getByRole('region', { name: 'Owner lifecycle test harness' }), state = harness.getByLabel('Owner request state');
  await expect(state).toContainText('private-owner-a'); await expect(state).toContainText('"catalogAvailable":true');
  const post = page.waitForRequest(request => request.url().endsWith('/api/acg-cellgen/experimental-workflows'));
  await harness.getByRole('button', { name: 'Submit test request' }).click(); await post;
  owner = 'b'; await harness.getByRole('button', { name: 'Switch test owner' }).click();
  await expect(state).toContainText('"workflowIds":[]'); await expect(state).not.toContainText('private-owner-a');
  releasePost(); releaseB(); await expect(state).toContainText('private-owner-b'); await expect(state).toContainText('"submitted":null'); await expect(state).not.toContainText('private-owner-a-submission');
});

test('refreshes a changed catalog before a second explicit submission', async ({page}) => {
  page.on('pageerror',error=>console.error(error.stack));
  let digest = 'a'.repeat(64);
  const posts: Array<{digest: string|undefined; key: string}> = [];
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    const json = (data: unknown) => route.fulfill({json: {schemaVersion: 'eda.api.v1', data}});
    if (path.endsWith('/experimental-options')) return json({
      available: true, profile: 'sky130-legacy', cellName: 'sky130_inverter', heights: [7],
      nfetVth0Scales: [1], researchNotice: 'fixture', catalogSha256: digest
    });
    if (path.endsWith('/experimental-workflows')) {
      posts.push({digest: route.request().headers()['if-match'], key: route.request().postDataJSON().idempotencyKey});
      if (posts.length === 1) {
        digest = 'b'.repeat(64);
        return route.fulfill({status: 412, json: {error: {code: 'CATALOG_CHANGED', message: 'Changed'}}});
      }
      return json({id: 'accepted-after-review', status: 'queued'});
    }
    if (path.endsWith('/workflows') || path.endsWith('/attempts')) return json([]);
    return route.fulfill({status:404,json:{error:{code:'NOT_FOUND',message:'Unavailable in test'}}});
  });
  await page.route('**/catalog-harness.html',route=>route.fulfill({contentType:'text/html',body:'<!doctype html><html><body></body></html>'}));
  await page.goto('/catalog-harness.html');
  await page.evaluate(async () => {
    const refresh = await import('/@react-refresh');
    refresh.injectIntoGlobalHook(window);
    Object.assign(window, {$RefreshReg$: () => {}, $RefreshSig$: () => (type: unknown) => type});
    const host = document.createElement('div');
    document.body.append(host);
    (await import('/test/frontend/dtco/cellArchitectureOwnerHarness.tsx')).mountOwnerHarness(host);
  });
  const harness=page.getByRole('region',{name:'Owner lifecycle test harness'});
  const state=harness.getByLabel('Owner request state');
  const submit=harness.getByRole('button',{name:'Submit test request'});
  await expect(state).toContainText('"catalogAvailable":true');
  await submit.click();
  await expect(state).toContainText('Review the refreshed settings');
  await expect(state).toContainText('"catalogAvailable":true');
  expect(posts).toHaveLength(1);
  await submit.click();
  await expect(state).toContainText('accepted-after-review');
  expect(posts.map(p=>p.digest)).toEqual(['a','b'].map(c=>'"'+c.repeat(64)+'"'));
  expect(posts[0].key).not.toBe(posts[1].key);
});

test("layout catalog errors identify the affected Results source and clear on refresh", async ({ page }) => {
  let fail = true;
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    const ok = (data: unknown) => route.fulfill({ json: { schemaVersion: "eda.api.v1", data } });
    if (path === "/api/auth/me") return ok({ user: null, csrfToken: "test-only" });
    if (path === "/api/dtco/options") return ok(options);
    if (path === "/api/dtco/fixed-layouts" && fail) {
      return route.fulfill({ status: 503, json: { error: { code: "UNAVAILABLE", message: "Fixed catalog unavailable" } } });
    }
    if (path === "/api/dtco/fixed-layouts" || path === "/api/dtco/sampled-layouts") return ok([]);
    return route.fulfill({ status: 503, json: { error: { code: "UNAVAILABLE", message: "Test service unavailable" } } });
  });
  await page.goto("/dtco?workflow=cell-architecture");
  await page.getByRole("tab", { name: "Results" }).click();
  const results = page.getByRole("tabpanel", { name: "Results" });
  const fixedError = results.getByRole("alert").filter({ hasText: "Fixed-candidate layouts could not be loaded." });
  await expect(fixedError).toContainText("Fixed catalog unavailable");
  await expect(results.getByText("Sampled layouts could not be loaded.", { exact: false })).toHaveCount(0);
  fail = false;
  await results.getByRole("button", { name: "Refresh Results" }).click();
  await expect(fixedError).toHaveCount(0);
});

test("fixed Ibex comparison distinguishes a stopped peer, a pending pair and a published report", async ({ page }) => {
  const layout = { point: "h7-v095", seed: 1, branch: "official", stage: "finish",
    metrics: { maxFrequencyMHz: 20, powerW: 0.001, areaUm2: 100 },
    previewUrl: "/test/preview.png", downloadUrl: "/test/cell.gds" };
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    const ok = (data: unknown) => route.fulfill({ json: { schemaVersion: "eda.api.v1", data } });
    if (path === "/api/auth/me") return ok({ user: null, csrfToken: "test-only" });
    if (path === "/api/dtco/options") return ok(options);
    if (path === "/api/dtco/fixed-layouts") return ok([
      { ...layout, id: "stopped", peerFailure: { stage: "grt", type: "TimeoutExpired", seconds: 21600 } },
      { ...layout, id: "pending", seed: 2 },
      { ...layout, id: "complete", seed: 3, comparisonUrl: "/test/ppa.json" },
      { ...layout, id: "congested", seed: 4, peerFailure: { stage: "grt", type: "CalledProcessError",
        congestion: { code: "GRT-0116", totalOverflow: 7517 } } },
      { ...layout, id: "finish-failed", seed: 5, peerFailure: { stage: "finish", type: "Stage failed" } },
    ]);
    if (path === "/api/dtco/sampled-layouts") return ok([]);
    return route.fulfill({ status: 503, json: { error: { code: "UNAVAILABLE", message: "Test service unavailable" } } });
  });
  await page.goto("/dtco?workflow=cell-architecture");
  await page.getByRole("tab", { name: "Results" }).click();
  const results = page.getByRole("tabpanel", { name: "Results" });
  await results.getByRole("button", { name: /Select results/ }).click();
  for (const id of ["stopped", "pending", "complete", "congested", "finish-failed"]) {
    await results.getByRole("checkbox", { name: new RegExp("sampled-layout:" + id) }).check();
  }
  const reports = results.getByRole("row", { name: /Paired comparison reports/ }).getByRole("cell");
  await expect(reports.nth(0)).toContainText("Research library stopped during global routing · Timed out (21600 s)");
  await expect(reports.nth(1)).toHaveText("Awaiting verified paired PPA report");
  await expect(reports.nth(2).getByRole("link")).toHaveAttribute("href", "/test/ppa.json");
  await expect(reports.nth(3)).toContainText("Routing congestion (GRT-0116) · Total overflow: 7517");
  await expect(reports.nth(4)).toContainText("Research library stopped during final GDS and PPA generation");
  await expect(results.getByRole("row", { name: /Recorded measurements/ }).getByRole("cell").first()).toContainText("Power (W): 0.001");
});
