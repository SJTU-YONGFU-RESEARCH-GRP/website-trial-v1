import { describe, expect, it } from "vitest";
import { evaluateRhoGate, fitQuadraticResponseSurface, predictQuadraticResponse, spearmanRho, summarizeWallClockSeconds } from "../../shared/dtcoScanAnalysis";

describe("quadratic scan response", () => {
  const output = (w: number, l: number) => 4 + 2*w - 3*l + 0.5*w*w + 0.25*w*l + 2*l*l;
  const samples = [-1, 0, 1].flatMap(w => [-1, 0, 1].map(l => ({
    width: 10 + 2*w, length: 20 + 4*l,
    wns: output(w, l), power: 2*output(w, l), area: 5-output(w, l),
  })));
  it("fits measured quadratic outputs and predicts an unseen point", () => {
    const fit = fitQuadraticResponseSurface(samples);
    expect(fit.ok).toBe(true);
    if (!fit.ok) return;
    const prediction = predictQuadraticResponse(fit.value, 11, 19);
    expect(prediction.ok).toBe(true);
    if (!prediction.ok) return;
    expect(prediction.value.wns).toBeCloseTo(output(0.5, -0.25), 10);
    expect(prediction.value.power).toBeCloseTo(2*output(0.5, -0.25), 10);
    expect(prediction.value.area).toBeCloseTo(5-output(0.5, -0.25), 10);
  });
  it("rejects insufficient, missing and rank-deficient data", () => {
    expect(fitQuadraticResponseSurface(samples.slice(0, 5)).ok).toBe(false);
    expect(fitQuadraticResponseSurface(samples.map((s, i) => i ? s : { ...s, power: NaN })).ok).toBe(false);
    expect(fitQuadraticResponseSurface(samples.map(s => ({ ...s, length: s.width }))).ok).toBe(false);
  });
});

describe("Spearman rank correlation", () => {
  it("uses average ranks for ties", () => {
    const result = spearmanRho([1, 2, 2, 3], [1, 2, 3, 4]);
    expect(result.ok).toBe(true);
    if (result.ok) expect(result.value).toBeCloseTo(0.948683298, 8);
  });
  it("rejects inverse ordering at the signed gate and undefined inputs", () => {
    expect(evaluateRhoGate([1, 2, 3], [3, 2, 1])).toEqual({ ok: true, value: { rho: -1, passed: false } });
    expect(evaluateRhoGate([1, 2, 3], [1, 2, 3])).toEqual({ ok: true, value: { rho: 1, passed: true } });
    expect(spearmanRho([1, 1], [1, 2]).ok).toBe(false);
    expect(spearmanRho([1, 2], [1]).ok).toBe(false);
    expect(spearmanRho([1, NaN], [1, 2]).ok).toBe(false);
    expect(spearmanRho([1, , 3], [1, 2, 3]).ok).toBe(false);
  });
});

describe("wall clock distribution in seconds", () => {
  it("uses all runs, median and nearest-rank P95", () => {
    const result = summarizeWallClockSeconds(Array.from({ length: 20 }, (_, i) => i + 1));
    expect(result).toEqual({ ok: true, value: { unit: "seconds", count: 20, median: 10.5, p95: 19, passed: true } });
    expect(summarizeWallClockSeconds([4, 1, 3]).ok).toBe(true);
  });
  it("enforces strict thresholds and rejects missing durations", () => {
    expect(summarizeWallClockSeconds([480])).toEqual({ ok: true, value: { unit: "seconds", count: 1, median: 480, p95: 480, passed: false } });
    expect(summarizeWallClockSeconds([1, 900])).toEqual({ ok: true, value: { unit: "seconds", count: 2, median: 450.5, p95: 900, passed: false } });
    expect(summarizeWallClockSeconds([479, 899]).ok).toBe(true);
    expect(summarizeWallClockSeconds([]).ok).toBe(false);
    expect(summarizeWallClockSeconds([1, , 3]).ok).toBe(false);
    expect(summarizeWallClockSeconds([-1]).ok).toBe(false);
  });
});

describe("measured seed aggregation and design tradeoffs", () => {
  it("only aggregates complete, distinct, successful finite seed groups", async () => {
    const {aggregateScanSeedMeasurements} = await import("../../shared/dtcoScanAnalysis");
    const row = (width:number, seed:number, status="succeeded", power:number|null=3) => ({width,length:1,seed,status,wns:seed,power,area:6});
    const rows=[row(1,1),row(1,2),row(1,3), row(2,1),row(2,2), row(3,1),row(3,1),row(3,2), row(4,1),row(4,2),row(4,3,"failed"), row(5,1),row(5,2),row(5,3,"succeeded",null),row(NaN,1)];
    expect(aggregateScanSeedMeasurements(rows)).toEqual({points:[{width:1,length:1,wns:2,power:3,area:6}],excludedGroups:4,excludedRows:1});
  });
  it("uses objective directions, retains exact ties and flips ranks with weights", async () => {
    const {rankScanMeasurements} = await import("../../shared/dtcoScanAnalysis");
    const points=[{width:1,length:1,wns:3,power:9,area:2},{width:2,length:1,wns:1,power:2,area:2},{width:3,length:1,wns:0,power:10,area:2},{width:4,length:1,wns:3,power:9,area:2}];
    const speed=rankScanMeasurements(points,{wns:1,power:0,area:0}), energy=rankScanMeasurements(points,{wns:0,power:1,area:0});
    expect(speed.ok && energy.ok).toBe(true);
    if (!speed.ok || !energy.ok) return;
    expect(speed.value.constantAxes).toEqual(["area"]);
    expect(speed.value.points.map(p=>p.pareto)).toEqual([true,true,false,true]);
    expect(speed.value.points[0].cost).toBeLessThan(speed.value.points[1].cost);
    expect(energy.value.points[0].cost).toBeGreaterThan(energy.value.points[1].cost);
    expect(speed.value.points[0].cost).toBe(speed.value.points[3].cost);
    expect(rankScanMeasurements(points,{wns:0,power:0,area:0}).ok).toBe(false);
    expect(rankScanMeasurements(points,{wns:1,power:-1,area:0}).ok).toBe(false);
    expect(rankScanMeasurements(points,{wns:1,power:NaN,area:0}).ok).toBe(false);
    expect(rankScanMeasurements([{...points[0],power:NaN}],{wns:1,power:1,area:1}).ok).toBe(false);
  });
  it("applies fitted derivative scaling at the midpoint and rejects a near-zero reference", async () => {
    const {quadraticCenterSensitivity} = await import("../../shared/dtcoScanAnalysis");
    const model={normalization:{widthCenter:10,widthScale:2,lengthCenter:20,lengthScale:4},coefficients:{wns:[4,2,-3,0,0,0] as [number,number,number,number,number,number],power:[0,2,1,0,0,0] as [number,number,number,number,number,number],area:[1e-15,1,1,0,0,0] as [number,number,number,number,number,number]},sampleCount:9};
    const s=quadraticCenterSensitivity(model);
    expect(s.wns).toEqual({ok:true,value:{reference:4,width:2.5,length:-3.75}});
    expect(s.power.ok).toBe(false); expect(s.area.ok).toBe(false);
  });
});
