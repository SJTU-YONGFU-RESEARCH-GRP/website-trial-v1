import { describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
vi.mock("../../../src/hooks/usePlotlyChart", () => ({ usePlotlyChart: () => ({ current: null }) }));
import { DtcoScanResults, RunArtifacts, scanMeasurements, scanRho } from "../../../src/pages/dtco/DtcoScanResults";
import type { DtcoScanRun } from "../../../src/pages/dtco/DtcoScanResults";

const run = (id: string, overrides: Partial<DtcoScanRun> = {}): DtcoScanRun => ({
  id, widthUm: 1, lengthUm: 2, seed: 3, status: "succeeded", wallClockSeconds: 10, ...overrides,
});

describe("scan results", () => {
  it("renders explicit unavailable states with no data", () => {
    const html = renderToStaticMarkup(createElement(DtcoScanResults, { runs: [] }));
    expect(html).toContain("No scan runs available.");
    expect(html).toContain("L1 and L3 score pairs");
    expect(html).toContain("At least six measurements");
  });
  it("labels official fixed layouts as electrically recharacterized, not layout verified", () => {
    const html=renderToStaticMarkup(createElement(DtcoScanResults,{runs:[run("fixed",{physicalMode:"fixed-official-layout-recharacterization"})]}));
    expect(html).toContain("Fixed official cell layouts");
    expect(html).toContain("resized transistor geometry is not layout-verified");
  });
  it("shows failed and unmeasured runs without creating metrics or previews", () => {
    const runs = [run("failed-run", { status: "failed", artifacts: [{ role: "DEF", href: "/def", sha256: "abc" }] })];
    const html = renderToStaticMarkup(createElement(DtcoScanResults, { runs }));
    expect(html).toContain("failed-run");
    expect(html).toContain("failed");
    expect(html).toContain("Unavailable");
    expect(html).not.toContain("<img");
    expect(scanMeasurements(runs)).toEqual([]);
  });
  it("shows a sanitized failed stage in selected run details", () => {
    const html = renderToStaticMarkup(createElement(RunArtifacts, { run: run("bad", { status: "failed", stages: [{ kind: "S4", status: "failed", errorCode: "DRC_LVS_FAIL" }] }) }));
    expect(html).toContain("<details>");
    expect(html).toContain("S4: failed");
    expect(html).toContain("DRC_LVS_FAIL");
  });
  it("excludes incomplete seed groups and labels the ranking provisional", () => {
    const measured = { wns: 1, power: 2, area: 3 };
    const runs = [0, 1, 2].map(seed => run(`good-${seed}`, { seed, measured })).concat([run("incomplete", { widthUm: 2, seed: 0, measured })]);
    const html = renderToStaticMarkup(createElement(DtcoScanResults, { runs }));
    expect(html).toContain("1 geometry means; 1 incomplete or invalid groups excluded");
    expect(html).toContain("Provisional — scan incomplete");
    expect(html).toContain("Measured ranking and Pareto analysis");
    expect(html).not.toContain("Measured Pareto scatter");
  });
  it("does not invent a dimensionless sensitivity at zero fitted WNS", () => {
    const runs = [1, 2, 3].flatMap(width => [1, 2, 3].flatMap(length => [0, 1, 2].map(seed => run(`${width}-${length}-${seed}`, { widthUm: width, lengthUm: length, seed, measured: { wns: 0, power: width + length, area: width * length } }))));
    const html = renderToStaticMarkup(createElement(DtcoScanResults, { runs }));
    expect(html).toContain("Dimensionless fitted sensitivity");
    expect(html).toContain("Unavailable:");
  });
  it("displays a failed signed correlation and reports missing scores", () => {
    const runs = [run("a", { l1Score: 1, l3Score: 2 }), run("b", { l1Score: 2, l3Score: 1 })];
    const html = renderToStaticMarkup(createElement(DtcoScanResults, { runs }));
    expect(html).toContain("ρ = -1.000");
    expect(html).toContain("Provisional");
    expect(html).not.toContain(" · Pass");
    expect(html).toContain("jobs-notice--error");
    expect(scanRho([...runs, run("missing")]).ok).toBe(false);
  });
  it("does not report acceptance for two successful runs and one failure", () => {
    const runs = [run("a", { l1Score: 1, l3Score: 1 }), run("b", { l1Score: 2, l3Score: 2 }), run("failed", { status: "failed" })];
    const html = renderToStaticMarkup(createElement(DtcoScanResults, { runs }));
    expect(html).toContain("ρ = 1.000");
    expect(html).toContain("2 successful runs of 3 recorded");
    expect(html).toContain("Provisional");
    expect(html).not.toContain(" · Pass");
  });
  it("reports acceptance only for the full valid 165-run scan", () => {
    const runs = Array.from({ length: 165 }, (_, i) => run(String(i), {
      widthUm: (i % 11 + 1) * .42, lengthUm: (Math.floor(i / 11) % 5 + 1) * .42, seed: Math.floor(i / 55),
      l1Score: i, l3Score: i, measured: { wns: i, power: i, area: i },
    }));
    const html = renderToStaticMarkup(createElement(DtcoScanResults, { runs }));
    expect(html).toContain("165 successful runs of 165 recorded");
    expect(html.match(/ · Pass/g)).toHaveLength(2);
    expect(html).toContain("WNS (ns)");
    expect(html).toContain("Power (W)");
    expect(html).toContain("Area (µm²)");
    const wrongAxes = runs.map((item, i) => ({ ...item, widthUm: (i % 55 + 1) * .42, lengthUm: .42 }));
    expect(renderToStaticMarkup(createElement(DtcoScanResults, { runs: wrongAxes }))).not.toContain(" · Pass");
    const varyingSeeds = runs.map((item, i) => ({ ...item, seed: Math.floor(i / 55) + (i % 11) * 3 }));
    expect(renderToStaticMarkup(createElement(DtcoScanResults, { runs: varyingSeeds }))).not.toContain(" · Pass");
    const duplicate = [...runs];
    duplicate[164] = { ...duplicate[164], seed: duplicate[109].seed };
    expect(renderToStaticMarkup(createElement(DtcoScanResults, { runs: duplicate }))).not.toContain(" · Pass");
  });
});
