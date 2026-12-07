import { describe, expect, it } from "vitest";
import { createConfiguredScanBootstrap } from "../../server/modules/dtco/scanConfiguredBootstrap.ts";
import { createDefaultModuleRegistry } from "../../server/app/modules/defaultRegistry.ts";
import { createScanAdapters } from "../../server/modules/dtco/scanAdapters.ts";
import { ScanCoordinator } from "../../server/modules/dtco/scanCoordinator.ts";

describe("scan bootstrap availability", () => {
  it("keeps scan disabled without explicit locked configuration", async () => {
    expect(await createConfiguredScanBootstrap({} as never, {})).toBeNull();
    const registry=createDefaultModuleRegistry();
    expect(registry.get("benchmark")).not.toBeNull();
    expect(registry.get("spice-iv-scan")).toBeNull();
  });
  it("requires current runtime health and the same manifest digest", () => {
    let healthy=true;
    const runtime={lockDigest:"a".repeat(64),ready:()=>healthy,prepare:async()=>{throw new Error("unused");}};
    const registry=createDefaultModuleRegistry(createScanAdapters());
    const coordinator=new ScanCoordinator({} as never,{} as never,registry,runtime);
    expect(coordinator.ready("a".repeat(64))).toBe(true);
    expect(coordinator.ready("b".repeat(64))).toBe(false);
    healthy=false; expect(coordinator.ready("a".repeat(64))).toBe(false);
  });
});
