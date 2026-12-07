import { afterEach, describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { DtcoResults } from "../../src/pages/dtco/DtcoResults";
import { DtcoPage } from "../../src/pages/dtco/DtcoPage";
import type { AcgWorkflowAttempt } from "../../shared/contracts/acgCellgen";
import { DtcoCellArchitectureResults } from "../../src/pages/dtco/DtcoCellArchitectureResults";
import { DtcoCellArchitectureInput } from "../../src/pages/dtco/DtcoCellArchitectureInput";
import { readCellArchitectureOptions, readCellArchitectureAttempts } from "../../src/api/cellArchitecture";
import { cellArchitectureAttemptRows, cellArchitectureWorkflowRows, cellArchitectureCapabilities } from "../../src/pages/dtco/useDtcoCellArchitecture";

vi.mock("../../src/hooks/usePlotlyChart", () => ({ usePlotlyChart: () => ({ current: null }) }));
vi.mock("../../src/auth/AuthContext", () => ({ useAuth: () => ({ readOnlyDemo: false }) }));
vi.mock("../../src/pages/dtco/useDtcoWorkspace", () => ({ useDtcoWorkspace: () => ({ history: [], options: null }) }));
vi.mock("../../src/pages/dtco/useDtcoSelection", () => ({ useDtcoSelection: () => ({ history: [] }) }));
vi.mock("../../src/pages/dtco/useDtcoOptimization", () => ({ useDtcoOptimization: () => ({ history: [] }) }));
vi.mock("../../src/pages/dtco/useDtcoScan", () => ({ useDtcoScan: () => ({ history: [], options: null }) }));
vi.mock("../../src/pages/dtco/useDtcoResultSelections", () => ({ useDtcoResultSelections: () => ({ runs: [], errors: [] }) }));

afterEach(() => vi.unstubAllGlobals());
describe("Mounted DTCO cell architecture workspace", () => {
  it("exposes workflow cancellation in the shared comparison before collapsed details", () => {
    const workflow: AcgWorkflowAttempt = { id: "cancel-fixture", profile: "sky130-legacy", cellName: "test-only", variables: { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 }, status: "running", createdAt: "2026-11-17", stages: [] };
    const nativeRows = cellArchitectureWorkflowRows([workflow]);
    const html = renderToStaticMarkup(createElement(DtcoResults, { rows: [], nativeRows, selectedIds: [nativeRows[0].id], onSelect() {}, active: true, onCancelCellWorkflow() {}, cancellingCellWorkflowId: workflow.id, cellWorkflowCancellationError: { id: workflow.id, message: "Cancellation fixture error" } }));
    expect(html.indexOf("Requesting cancellation")).toBeLessThan(html.indexOf("<details"));
    expect(html.match(/Requesting cancellation/g)).toHaveLength(1);
    expect(html).toContain("Cancellation fixture error"); expect(html).not.toContain("<details open");
  });

  it.each(["generate", "lef", "pv"] as const)("exposes early %s failures as workflow observations with only recorded private artifacts", kind => {
    // Test-only stage fixture; this is not native integration evidence.
    const workflow: AcgWorkflowAttempt = { id: "early-" + kind, profile: "sky130-legacy", cellName: "test-only", variables: { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 }, status: "failed", createdAt: "2026-11-17", stages: [{ kind, status: "failed", errorCode: "TEST_ONLY_" + kind.toUpperCase(), artifacts: [{ id: "private/report", role: kind + ".failure-report", sizeBytes: 42, sha256: "a".repeat(64) }] }] };
    const rows = cellArchitectureWorkflowRows([workflow]);
    expect(rows[0].id).toBe("workflow:early-" + kind);
    expect(rows[0].measured).toBeUndefined();
    expect(rows[0].gdsDownloadUrl).toBeUndefined();
    const html = renderToStaticMarkup(createElement(DtcoCellArchitectureResults, { rows, selectedIds: [rows[0].id] }));
    expect(html).toContain("qualification not established");
    expect(html).toContain("Stage: " + kind);
    expect(html).toContain("TEST_ONLY_" + kind.toUpperCase());
    expect(html).toContain('href="/api/artifacts/private%2Freport/download"');
    expect(html).toContain("0 of 3 statuses recorded");
    expect(html).not.toContain("<details open");
  });

  it("previews only recorded successful generation GDS in the common comparison", () => {
    // Test-only metadata; no synthetic layout is presented as native evidence.
    const workflow: AcgWorkflowAttempt = { id: "preview-test", profile: "sky130-legacy", cellName: "test-only", variables: { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 }, status: "awaiting-qualification", createdAt: "2026-11-17", stages: [{ kind: "generate", status: "succeeded", errorCode: null, artifacts: [{ id: "actual/gds", role: "gds", sizeBytes: 42, sha256: "a".repeat(64) }] }] };
    const rows = cellArchitectureWorkflowRows([workflow]);
    expect(rows[0].gdsArtifactId).toBe("actual/gds");
    const html = renderToStaticMarkup(createElement(DtcoResults, { rows: [], nativeRows: rows, selectedIds: [rows[0].id], onSelect() {}, active: true }));
    expect(html).toContain('src="/api/dtco/artifacts/actual%2Fgds/preview"');
    expect(html).toContain('href="/api/artifacts/actual%2Fgds/download"');
    expect(html).toContain("Open full-size GDS preview");
    expect(html).not.toContain("<details open");
    expect(cellArchitectureWorkflowRows([{ ...workflow, stages: [{ ...workflow.stages[0], status: "failed" }] }])[0].gdsArtifactId).toBeUndefined();
    expect(cellArchitectureWorkflowRows([{ ...workflow, stages: [{ ...workflow.stages[0], kind: "pv" }] }])[0].gdsArtifactId).toBeUndefined();
  });
  it("compares verified signed cell metrics and conditions without filling a missing counterpart", () => {
    // Test-only projection fixture; actual native report validation is separate.
    const variables = { cell_height_tracks: 7 as const, pin_access_count: 1 as const, pin_offset_phase: 0 as const, tx_arrangement: "fold" as const, vth0Scale: 1 };
    const characterization = { metricCount: 1, maxRelativeDifference: .01, relativeDifferenceLimit: .05 as const, resistorCount: 2, capacitorCount: 3,
      metrics: [{ key: "signed-energy", cellName: "fixture-inv", metric: "internal_energy", unit: "J" as const, direct: -2e-16, libcharx: -2.01e-16, input: "A", fixed: {}, state: null, slewSeconds: 1e-11, loadFarads: 1e-15 }],
      conditions: { conditionsSha256: "a".repeat(64), modelEntrySha256: "b".repeat(64), modelSha256: ["c".repeat(64)], modelSection: "tt", spiceScale: "1u", supplyVolts: 1.8, temperatureC: 25, slewSeconds: [1e-11], loadFarads: [1e-15], powerPretransitionSeconds: null, powerWindowSeconds: null, powerTimeStepSeconds: null, powerPlateauTimeStepSeconds: null, powerReplicaBatchSize: null, ngspiceStartupSha256: null, ngspiceThreads: null, thresholds: null } };
    const rows = [{ id: "fixture-real-shape", label: "test-only valid", status: "awaiting-qualification", variables, characterization }, { id: "fixture-failed", label: "test-only missing", status: "failed", variables }];
    const html = renderToStaticMarkup(createElement(DtcoCellArchitectureResults, { rows, embedded: true }));
    expect(html).toContain("Direct SPICE: -2.000000e-16 J");
    expect(html).toContain("LibcharX: -2.010000e-16 J");
    expect(html).toContain("Unavailable · matching verified metric not retained");
    expect(html).toContain("Verified characterization conditions");
    expect(html).toContain("Signed internal energy is retained");
    expect(html).not.toContain("<details open");
  });
  it("renders actual input and results in the DTCO tabs while capabilities are loading", () => {
    const html = renderToStaticMarkup(createElement(MemoryRouter, { initialEntries: ["/dtco?workflow=cell-architecture"] }, createElement(DtcoPage)));
    expect(html).toContain('id="dtco-input-panel"');
    expect(html).toContain('id="dtco-results-panel"');
    expect(html).toContain("Cell architecture exploration");
    expect(html).toContain("Loading native cell architecture capabilities");
    expect(html).toContain("DTCO results");
    expect(html).not.toContain("NMOS W/L scan history");
    expect(html).toContain('type="submit" disabled=""');
    expect(html).not.toContain("Configure NMOS W/L scan</h3>");
  });
  it("renders cell architecture results while the selected input workflow remains scan", () => {
    const html = renderToStaticMarkup(createElement(MemoryRouter, null, createElement(DtcoPage)));
    expect(html).toContain("Configure NMOS W/L scan</h3>");
    expect(html).toContain("DTCO results");
    expect(html).not.toContain("NMOS W/L scan history");
  });
  it("surfaces API request failure, credentials and fail-closed capability state", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { message: "Native registry unavailable", code: "UNAVAILABLE", requestId: "r", details: null } }), { status: 503 }));
    vi.stubGlobal("fetch", fetch);
    await expect(readCellArchitectureOptions()).rejects.toThrow("Native registry unavailable");
    expect(fetch).toHaveBeenCalledWith("/api/acg-cellgen/options", expect.objectContaining({ credentials: "include", cache: "no-store" }));
    const capabilities = cellArchitectureCapabilities(null);
    expect(Object.values(capabilities).every(control => !control.available)).toBe(true);
    const html = renderToStaticMarkup(createElement(DtcoCellArchitectureInput, { available: false, capabilities, error: "Native registry unavailable" }));
    expect(html).toContain('role="alert">Native registry unavailable');
    expect(html).toContain('type="submit" disabled=""');
  });
  it("reads attempts from the real route without promoting registry eligibility into measured PPA", async () => {
    const attempt = { id: "record", profile: "sky130-legacy" as const, cellName: "inv", variables: { cell_height_tracks: 7 as const, pin_access_count: 1 as const, pin_offset_phase: 0 as const, tx_arrangement: "fold" as const, vth0Scale: 1 }, status: "eligible" as const, code: "PASS" as const, createdAt: "2026-11-17", diagnosis: { metricCount: 4, mismatches: [], issueCount: 0 } };
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ data: [attempt] }), { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    const response = await readCellArchitectureAttempts();
    const rows = cellArchitectureAttemptRows(response.data);
    expect(fetch).toHaveBeenCalledWith("/api/acg-cellgen/attempts", expect.any(Object));
    expect(rows[0].status).toBe("eligible");
    expect(rows[0].measured).toBeUndefined();
    expect(rows[0].gdsDownloadUrl).toBeUndefined();
  });
});
