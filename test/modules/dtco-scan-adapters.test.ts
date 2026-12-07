import { describe, expect, it, vi } from "vitest";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import type { DraftValidationContextV1, StepExecutionContextV1 } from "../../shared/contracts/v1.ts";
import { createScanAdapters, type ScanNativeRuntime } from "../../server/modules/dtco/scanAdapters.ts";

const lock = { version: 1, source: { ref: "lock", hash: "a".repeat(64) }, bounds: { widthUm: { min: .42, max: 5 }, lengthUm: { min: .42, max: 3 } }, defaultAxes: { widthsUm: Array.from({length: 11}, (_, i) => (i + 1) * .42), lengthsUm: Array.from({length: 5}, (_, i) => (i + 1) * .42) }, normalizedClockPeriodNs: 10, variables: [{ name: "W_nmos", parameterSource: "geometry" }, { name: "L_nmos", parameterSource: "geometry" }] };
const plan = { schemaVersion: "eda.job-plan.v1", capabilityVersion: "1", steps: [{ id: "run", name: "run", description: "", required: true, weight: 1, process: { toolConfigurationId: "tool", executableDisplay: "/usr/bin/native", argv: [], cwdRelative: "work", environmentNames: [], timeoutSeconds: 30 }, inputRoles: [], outputRoles: [] }], sweep: null, warnings: [] };
const makeContext = (overrides: Record<string, unknown> = {}) => ({ moduleId: "spice-iv-scan", job: { parameters: { scan: { lock, lockDigest: "b".repeat(64), widthUm: .42, lengthUm: .42, ...overrides } }, toolConfigurations: [{ id: "tool", enabled: true, executablePath: "/usr/bin/native", timeoutSeconds: 60 }] } } as unknown as DraftValidationContextV1);
function runtime(): ScanNativeRuntime {
  return { capabilities: vi.fn(async () => []), validate: vi.fn(async () => ({valid: true, errors: [], warnings: []})), buildPlan: vi.fn(async () => structuredClone(plan) as never), executeStep: vi.fn(async () => ({exitCode: 0, outputs: {}})), parseResult: vi.fn(async () => ({title: "Native", summary: {}, data: {scanMetrics: {schemaVersion: "dtco.scan.metrics.v1", IdriveA: 1, IoffA: 2, CggF: 3}}, artifactRoles: [], parserId: "native", parserVersion: "1"})), publishResult: vi.fn(async () => {}), collectArtifacts: vi.fn(async () => []) };
}
describe("scan adapters", () => {
  it("rejects invalid geometry in both validation paths before planning", async () => {
    const native = runtime(), adapter = createScanAdapters({"spice-iv-scan": native})[0];
    for (const bad of [{widthUm: .43}, {lengthUm: 3.36}, {widthUm: NaN}, {normalizedClockPeriodNs: 1}]) {
      const context = makeContext(bad);
      expect((await adapter.validate!(context)).errors[0].code).toBe("4001");
      expect((await adapter.validateDraft(context)).errors[0].code).toBe("4001");
      await expect(adapter.buildPlan(context)).rejects.toThrow("4001");
    }
    expect(native.validate).not.toHaveBeenCalled();
    expect(native.buildPlan).not.toHaveBeenCalled();
  });
  it("fails closed without a runtime and validates Ibex seeds", async () => {
    const adapters = createScanAdapters();
    expect(adapters.map(a => a.moduleId)).toEqual(["spice-iv-scan", "cell-substitute", "libcharx-lite", "ibex-flow"]);
    expect(await adapters[0].capabilities({} as never)).toEqual([]);
    await expect(adapters[0].buildPlan(makeContext())).rejects.toThrow("SCAN_RUNTIME_UNAVAILABLE");
    expect((await adapters[3].validateDraft(makeContext())).errors[0].code).toBe("4001");
  });
  it("accepts a bounded native plan and rejects sweep, timeout, and non-frozen executable", async () => {
    const native = runtime(), adapter = createScanAdapters({"spice-iv-scan": native})[0];
    expect((await adapter.buildPlan(makeContext())).steps).toHaveLength(1);
    for (const change of [
      (p: any) => p.sweep = {dimensions: {}, runCount: 2, maxRunCount: 2},
      (p: any) => p.steps[0].process.timeoutSeconds = 901,
      (p: any) => p.steps[0].process.executableDisplay = "/tmp/upload",
    ]) {
      const bad = structuredClone(plan); change(bad);
      vi.mocked(native.buildPlan).mockResolvedValueOnce(bad as never);
      await expect(adapter.buildPlan(makeContext())).rejects.toThrow();
    }
  });
  it("does not invent missing measured values", async () => {
    const native = runtime(), adapter = createScanAdapters({"spice-iv-scan": native})[0];
    await expect(adapter.parseResult({} as never)).resolves.toHaveProperty("data.scanMetrics.IdriveA", 1);
    vi.mocked(native.parseResult).mockResolvedValueOnce({ title: "x", summary: {}, data: {scanMetrics: {schemaVersion: "dtco.scan.metrics.v1", IdriveA: 1, IoffA: 2}}, artifactRoles: [], parserId: "x", parserVersion: "1" });
    await expect(adapter.parseResult({} as never)).rejects.toThrow("CggF");
  });
  it("requires actual native artifacts for required roles", async () => {
    const dir = await mkdtemp(path.join(os.tmpdir(), "scan-adapter-"));
    try {
      const native = runtime(), adapter = createScanAdapters({"cell-substitute": native})[1];
      vi.mocked(native.collectArtifacts).mockResolvedValue([{role:"netlist",relativePath:"cells.sp",mediaType:"text/plain",required:true,publish:true}]);
      const context = {workspacePath: dir} as StepExecutionContextV1;
      await expect(adapter.collectArtifacts(context)).rejects.toThrow();
      await writeFile(path.join(dir, "cells.sp"), ".end\n");
      await expect(adapter.collectArtifacts(context)).resolves.toHaveLength(1);
    } finally { await rm(dir, {recursive:true, force:true}); }
  });
});

