import { describe, expect, it } from "vitest";
import { classifyIbexExit, createScanIbexRuntime, probeScanIbexConfig, type ScanIbexConfig } from "../../server/modules/dtco/scanIbexRuntime.ts";
import type { LoadedScanLock } from "../../server/modules/dtco/scanLock.ts";
import type { DraftValidationContextV1 } from "../../shared/contracts/v1.ts";

describe("Ibex scan runtime admission", () => {
  it("classifies only the dedicated verified router violation exit as DRC failure", () => {
    expect(classifyIbexExit(42,"step")?.code).toBe("DRC_LVS_FAIL");
    expect(classifyIbexExit(1,"step")).toBeNull();
    expect(classifyIbexExit(0,"step")).toBeNull();
  });
  it("fails closed for absent locked configuration and does not expose a plan", async () => {
    const loaded = { assets: [], tools: [], manifest: { assets: [], lock: {} }, digest: "a".repeat(64) } as unknown as LoadedScanLock;
    const config = { configAsset: "missing.json", pythonToolId: "python", nativeToolIds: [], scorePolicy: null, pointPhysicalLayouts: {} } as unknown as ScanIbexConfig;
    expect(await probeScanIbexConfig({loaded, config})).toBe(false);
    const runtime = createScanIbexRuntime({loaded, config});
    const ctx = {job: {parameters: {scan: {}}, inputManifest: {files: []}, toolConfigurations: []}} as unknown as DraftValidationContextV1;
    expect((await runtime.validate(ctx)).valid).toBe(false);
    await expect(runtime.buildPlan(ctx)).rejects.toThrow();
  });
});
