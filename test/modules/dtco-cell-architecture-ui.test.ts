import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { DtcoCellArchitectureInput } from "../../src/pages/dtco/DtcoCellArchitectureInput";
import { DtcoCellArchitectureResults } from "../../src/pages/dtco/DtcoCellArchitectureResults";
import { cellArchitecturePair, cellHeightInteraction, cellReproducibility, type CellArchitectureResult } from "../../src/pages/dtco/cellArchitectureHelpers";

const row = (id = "a"): CellArchitectureResult => ({ id, label: id, status: "succeeded", commonLockDigest: "lock", variables: { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 }, measured: { authoritative: true, consistent: true, powerW: 1, areaUm2: 2, delayNs: 3 } });
describe("DTCO cell architecture evidence UI", () => {
  it("requires shared lock and authoritative finite values for radar axes without inventing timing", () => {
    const a = row(), b = row("b");
    expect(cellArchitecturePair(a, b).metrics).toEqual(["powerW", "areaUm2", "delayNs"]);
    b.measured!.delayNs = null;
    expect(cellArchitecturePair(a, b).reason).toContain("three");
    expect(cellArchitecturePair(a, b).metrics).not.toContain("delayNs");
    b.commonLockDigest = "different";
    expect(cellArchitecturePair(a, b).metrics).toEqual([]);
    b.commonLockDigest = "lock"; b.measured!.authoritative = false;
    expect(cellArchitecturePair(a, b).metrics).toEqual([]);
    b.measured!.authoritative = true; b.measured!.powerW = Infinity;
    expect(cellArchitecturePair(a, b).metrics).not.toContain("powerW");
  });
  it("does not count delay and frequency as a substitute for missing power or area", () => {
    for (const missing of ["powerW", "areaUm2"] as const) {
      const a = row(), b = row("b");
      for (const r of [a, b]) { r.measured!.fmaxMHz = 100; delete r.measured![missing]; }
      expect(cellArchitecturePair(a, b).metrics).toHaveLength(3);
      expect(cellArchitecturePair(a, b).reason).toContain("All three PPA categories");
      const html = renderToStaticMarkup(createElement(DtcoCellArchitectureResults, { rows: [a, b], selectedIds: ["a", "b"] }));
      expect(html).not.toContain("comparison radar");
    }
    const a = row(), b = row("b");
    for (const r of [a, b]) { r.measured!.fmaxMHz = 100; delete r.measured!.delayNs; }
    expect(cellArchitecturePair(a, b).reason).toBeUndefined();
  });
  it("does not pass PPA reproducibility without measured performance", () => {
    const a = row(); delete a.measured!.delayNs;
    a.reproducibility = { first: { variables: { ...a.variables }, commonLockDigest: "lock", measured: { ...a.measured! } }, second: { variables: { ...a.variables }, commonLockDigest: "lock", measured: { ...a.measured! } } };
    expect(cellReproducibility(a)).toContain("Unavailable");
    a.reproducibility.first.measured.fmaxMHz = 86.81;
    a.reproducibility.second.measured.fmaxMHz = 86.81;
    expect(cellReproducibility(a)).toContain("Pass:");
    a.reproducibility.second.measured.fmaxMHz = 86.80;
    expect(cellReproducibility(a)).toContain("Fail:");
  });
  it("requires exact repeated KPIs and identical vectors and common lock", () => {
    const a = row();
    expect(cellReproducibility(a)).toContain("Unavailable");
    a.reproducibility = { first: { variables: { ...a.variables }, commonLockDigest: "lock", measured: { ...a.measured! } }, second: { variables: { ...a.variables }, commonLockDigest: "lock", measured: { ...a.measured! } } };
    expect(cellReproducibility(a)).toContain("Pass:");
    a.reproducibility.second.measured.powerW = 1.00000001;
    expect(cellReproducibility(a)).toContain("Fail:");
    a.reproducibility.second.variables.vth0Scale = 1.01;
    expect(cellReproducibility(a)).toContain("vector");
  });
  it("withholds interaction until both heights and scales have replicated crossed observations", () => {
    const crossed = ([7, 9] as const).flatMap(height => [.95, 1.05].flatMap(scale => [0, 1].map(seed => ({ ...row(`${height}-${scale}-${seed}`), variables: { ...row().variables, cell_height_tracks: height, vth0Scale: scale }, measured: { ...row().measured!, powerW: height * scale } }))));
    expect(cellHeightInteraction(crossed.slice(0, 7))).toHaveProperty("reason");
    expect(cellHeightInteraction(crossed)).toMatchObject({ contrastW: expect.any(Number), count: 8 });
    crossed[0].commonLockDigest = "other";
    expect(cellHeightInteraction(crossed)).toHaveProperty("reason");
  });
  it("keeps research warning visible and exposes native failure, actual GDS, missing PV and collapsed combined details", () => {
    const a = { ...row(), failure: "Native placement failed", gdsDownloadUrl: "/api/artifacts/actual/download", measuredRailLayer: "M1" };
    const html = renderToStaticMarkup(createElement(DtcoCellArchitectureResults, { rows: [a], selectedIds: ["a"] }));
    expect(html).toContain("Native placement failed");
    expect(html).toContain('href="/api/artifacts/actual/download"');
    expect(html).toContain("0 of 3 statuses recorded");
    expect(html).toContain("measured native 7T GDS has M1 rails");
    expect(html.indexOf("Research only:")).toBeLessThan(html.indexOf("<details"));
    expect(html).not.toContain("<details open");
    expect(html).not.toContain("PV: Pass");
  });
  it("disables unimplemented controls with explicit reasons and disables unavailable runtime submission", () => {
    const capabilities = { cell_height_tracks: { available: true }, pin_access_count: { available: false, reason: "Pin access not implemented" }, pin_offset_phase: { available: false }, tx_arrangement: { available: false }, vth0Scale: { available: false } };
    const html = renderToStaticMarkup(createElement(DtcoCellArchitectureInput, { available: false, capabilities, onSubmit() {} }));
    expect(html).toContain("Pin access not implemented");
    expect(html).toContain('min="0" max="2" step="1"');
    expect(html).toContain('type="submit" disabled=""');
    expect(html).toContain("Native execution unavailable");
  });
});
