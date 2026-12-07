import { describe, expect, it } from "vitest";
import { validateAcgLibraryComparison, validateAcgReproducibility } from "../../server/modules/acgCellgen/comparisonVerifier.ts";
import type { AcgComparisonRequest, AcgReproducibilityRun } from "../../shared/contracts/acgLibraryComparison.ts";

const h = (x: string) => x.repeat(64);
function fixture(): AcgComparisonRequest {
  const lock = {
    variables: { cell_height_tracks: 7 as const, pin_access_count: 1 as const, pin_offset_phase: 0 as const, tx_arrangement: "fold" as const, vth0Scale: 1 },
    common: { rtl: h("a"), sdc: h("a"), model: h("a"), pdkRcx: h("a"), tools: h("a"), seed: h("a"), pvt: h("a"), activity: h("a"), floorplanPolicy: h("a"), extra: { source: h("a") } },
    library: { liberty: h("a"), lef: h("a"), gds: h("a"), site: h("a"), rails: h("a"), libertyModel: h("a") },
  };
  const evidence = { status: "succeeded" as const, artifacts: { gds: h("a"), def: h("a"), spef: h("a"), sta: h("a"), pv: h("a") } };
  return { reference: { lock: structuredClone(lock), evidence: structuredClone(evidence) }, treatment: { lock: structuredClone(lock), evidence: structuredClone(evidence) } };
}
describe("ACG comparison declaration validation", () => {
  it("defaults to strict Liberty/LEF differences", () => {
    const x = fixture(); x.treatment.lock.library.liberty = h("b"); x.treatment.lock.library.lef = h("b");
    expect(validateAcgLibraryComparison(x).valid).toBe(true);
    x.treatment.lock.library.gds = h("b");
    expect(validateAcgLibraryComparison(x).issues).toContain("lock.library.gds: differs");
  });
  it.each(["rtl", "sdc", "tools"] as const)("rejects modified %s", key => {
    const x = fixture(); x.treatment.lock.common[key] = h("b");
    expect(validateAcgLibraryComparison(x).issues).toContain(`lock.common.${key}: differs`);
  });
  it("rejects missing physical artifacts and incorrect Liberty model binding", () => {
    const x = fixture(); x.treatment.evidence.artifacts.gds = ""; x.treatment.lock.library.libertyModel = h("b");
    const result = validateAcgLibraryComparison(x);
    expect(result.valid).toBe(false); expect(result.issues.join(" ")).toContain("artifacts.gds"); expect(result.issues.join(" ")).toContain("libertyModel");
  });
  it("requires explicit exact package receipts and still rejects nested unknown changes", () => {
    const x = fixture(); x.mode = "library-package"; x.treatment.lock.library.gds = h("b");
    expect(validateAcgLibraryComparison(x).valid).toBe(false);
    x.allowedPackageDeltas = ["gds"]; expect(validateAcgLibraryComparison(x).valid).toBe(true);
    (x.treatment.lock.common.extra as { source: string }).source = h("b");
    expect(validateAcgLibraryComparison(x).issues).toContain("lock.common.extra.source: differs");
    x.allowedPackageDeltas.push("site"); expect(validateAcgLibraryComparison(x).issues.join(" ")).toContain("listed but unchanged");
  });
  it("rejects the same out-of-range threshold vector in both branches", () => {
    const x = fixture();
    x.reference.lock.variables.vth0Scale = x.treatment.lock.variables.vth0Scale = 1.051;
    expect(validateAcgLibraryComparison(x).valid).toBe(false);
    x.reference.lock.variables.vth0Scale = x.treatment.lock.variables.vth0Scale = 0.95;
    expect(validateAcgLibraryComparison(x).valid).toBe(true);
  });
  it("requires exact finite repeat KPIs and identical locks", () => {
    const x = fixture(); const a: AcgReproducibilityRun = { ...x.reference, kpis: { wns: -1, power: 2 } }; const b = structuredClone(a);
    expect(validateAcgReproducibility(a, b).valid).toBe(true);
    b.kpis.wns = -1.0000000001; expect(validateAcgReproducibility(a, b).issues).toContain("kpis.wns: differs");
    b.kpis.wns = Number.NaN; delete b.kpis.power; b.lock.common.rtl = h("b");
    const issues = validateAcgReproducibility(a, b).issues.join(" ");
    expect(issues).toContain("nonfinite"); expect(issues).toContain("kpis.power: missing"); expect(issues).toContain("lock.common.rtl: differs");
  });
});
