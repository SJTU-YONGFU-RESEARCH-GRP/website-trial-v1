import { afterEach, describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { cancelCellArchitectureWorkflow } from "../../src/api/cellArchitecture";
import { setApiCsrfToken } from "../../src/api/client";
import { requestCellWorkflowCancellation } from "../../src/pages/dtco/cellWorkflowCancellation";
import { CellArchitectureOwnerFence } from "../../src/pages/dtco/cellArchitectureRequests";
import { DtcoCellArchitectureResults } from "../../src/pages/dtco/DtcoCellArchitectureResults";
import type { CellArchitectureResult } from "../../src/pages/dtco/cellArchitectureHelpers";

const row = (id: string, status = "running", origin: "workflow" | "registry" = "workflow"): CellArchitectureResult => ({
  id: `workflow:${id}`, label: id, origin, status,
  variables: { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 }
});
const deferred = <T,>() => { let resolve!: (value: T) => void; const promise = new Promise<T>(r => { resolve = r; }); return { promise, resolve }; };
const options = () => ({ id: "a", current: () => true,
  cancel: vi.fn(async () => ({ data: { id: "a", status: "cancelled" as const, cancelRequested: true } })),
  read: vi.fn(async () => ({ data: [] })), accept: vi.fn(), report: vi.fn() });

afterEach(() => { vi.unstubAllGlobals(); setApiCsrfToken(null); });
describe("single-cell workflow cancellation (UI/request fixtures)", () => {
  it("uses the owner-authenticated POST with CSRF, encoded identity and no body", async () => {
    const fetch = vi.fn(async () => new Response(JSON.stringify({ data: { id: "a/b", status: "cancelled", cancelRequested: true } }), { status: 200 }));
    vi.stubGlobal("fetch", fetch); setApiCsrfToken("csrf-fixture");
    expect((await cancelCellArchitectureWorkflow("a/b")).data.cancelRequested).toBe(true);
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/acg-cellgen/workflows/a%2Fb/cancel");
    expect(init).toMatchObject({ method: "POST", credentials: "include", cache: "no-store" });
    expect(init.body).toBeUndefined(); expect(new Headers(init.headers).get("X-CSRF-Token")).toBe("csrf-fixture");
  });
  it("refreshes real history only after cancellation completes", async () => {
    const x = options(); await requestCellWorkflowCancellation(x);
    expect(x.cancel).toHaveBeenCalledExactlyOnceWith("a"); expect(x.read).toHaveBeenCalledOnce();
    expect(x.accept).toHaveBeenCalledWith([]); expect(x.report).toHaveBeenCalledWith(null);
  });
  it("keeps request errors scoped and preserves retained rows", async () => {
    const x = options(); x.cancel.mockRejectedValue(new Error("Owner request denied"));
    await requestCellWorkflowCancellation(x);
    expect(x.report).toHaveBeenCalledWith("Owner request denied"); expect(x.read).not.toHaveBeenCalled(); expect(x.accept).not.toHaveBeenCalled();
  });
  it("distinguishes an accepted cancellation from failed history refresh", async () => {
    const x = options(); x.read.mockRejectedValue(new Error("offline")); await requestCellWorkflowCancellation(x);
    expect(x.report).toHaveBeenCalledWith("Cancellation recorded; refresh Results to reload this workflow."); expect(x.accept).not.toHaveBeenCalled();
  });
  it("does not claim cancellation when a terminal race returned no cancellation", async () => {
    const x = options(); x.cancel.mockResolvedValue({ data: { id: "a", status: "cancelled", cancelRequested: false } }); x.read.mockRejectedValue(new Error("offline"));
    await requestCellWorkflowCancellation(x); expect(x.report).toHaveBeenCalledWith("Workflow status returned; refresh Results to reload this workflow.");
  });
  it("rejects a response for another workflow", async () => {
    const x = options(); x.cancel.mockResolvedValue({ data: { id: "other", status: "cancelled", cancelRequested: true } });
    await requestCellWorkflowCancellation(x); expect(x.report).toHaveBeenCalledWith("Cancellation response did not match this workflow."); expect(x.read).not.toHaveBeenCalled();
  });
  it("never starts a stale-owner request", async () => {
    const x = options(); x.current = () => false; await requestCellWorkflowCancellation(x); expect(x.cancel).not.toHaveBeenCalled();
  });
  it("does not read or update another owner's history after cancellation resolves", async () => {
    const x = options(), fence = new CellArchitectureOwnerFence("owner-a"), generation = fence.select("owner-a");
    x.current = () => fence.current(generation);
    const pending = deferred<Awaited<ReturnType<typeof x.cancel>>>(); x.cancel.mockImplementation(() => pending.promise);
    const task = requestCellWorkflowCancellation(x); fence.select("owner-b");
    pending.resolve({ data: { id: "a", status: "cancelled", cancelRequested: true } }); await task;
    expect(x.read).not.toHaveBeenCalled(); expect(x.accept).not.toHaveBeenCalled(); expect(x.report).not.toHaveBeenCalled();
  });
  it("discards a history response after owner changes", async () => {
    const x = options(), pending = deferred<{ data: [] }>(); let current = true;
    x.current = () => current; x.read.mockImplementation(() => pending.promise);
    const task = requestCellWorkflowCancellation(x); await Promise.resolve(); current = false; pending.resolve({ data: [] }); await task;
    expect(x.accept).not.toHaveBeenCalled(); expect(x.report).not.toHaveBeenCalled();
  });
  it("shows cancel only for active workflow observations and keeps details collapsed", () => {
    const rows = [row("a"), row("b", "queued"), row("done", "succeeded"), row("registry", "running", "registry")];
    const html = renderToStaticMarkup(createElement(DtcoCellArchitectureResults, { rows, embedded: true, onCancelWorkflow() {} }));
    expect(html.match(/Cancel workflow/g)).toHaveLength(2); expect(html).not.toContain("<details open");
    const readOnly = renderToStaticMarkup(createElement(DtcoCellArchitectureResults, { rows, embedded: true }));
    expect(readOnly).not.toContain("Cancel workflow");
  });
  it("disables duplicate actions and scopes pending label and error to the workflow", () => {
    const html = renderToStaticMarkup(createElement(DtcoCellArchitectureResults, { rows: [row("a"), row("b")], embedded: true, onCancelWorkflow() {}, cancellingWorkflowId: "a", cancellationError: { id: "a", message: "Scoped failure" } }));
    expect(html.match(/disabled=""/g)).toHaveLength(2); expect(html.match(/Requesting cancellation/g)).toHaveLength(1);
    expect(html.match(/Scoped failure/g)).toHaveLength(1); expect(html).toContain('role="alert"');
  });
});
