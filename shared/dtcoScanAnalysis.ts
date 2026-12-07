/** Measured outputs for one width/length scan point. */
export interface ScanMeasurement {
  width: number;
  length: number;
  wns: number;
  power: number;
  area: number;
}

export type AnalysisFailure = { ok: false; reason: string };
export type AnalysisResult<T> = { ok: true; value: T } | AnalysisFailure;
export type QuadraticCoefficients = [number, number, number, number, number, number];

/** Coefficients use [1, w, l, w², w*l, l²] with normalized inputs. */
export interface QuadraticResponseSurface {
  normalization: { widthCenter: number; widthScale: number; lengthCenter: number; lengthScale: number };
  coefficients: { wns: QuadraticCoefficients; power: QuadraticCoefficients; area: QuadraticCoefficients };
  sampleCount: number;
}

const features = (w: number, l: number): QuadraticCoefficients => [1, w, l, w * w, w * l, l * l];

/**
 * Fit all three measured outputs by least squares. Width and length are centered
 * at their range midpoints and scaled by their half-ranges. Missing/non-finite
 * observations, fewer than six points and rank-deficient designs fail explicitly.
 */
export function fitQuadraticResponseSurface(samples: readonly ScanMeasurement[]): AnalysisResult<QuadraticResponseSurface> {
  if (samples.length < 6) return { ok: false, reason: "At least six measurements are required" };
  if (!Array.from(samples).every(s => s && [s.width, s.length, s.wns, s.power, s.area].every(Number.isFinite))) {
    return { ok: false, reason: "Every width, length, WNS, power and area measurement must be finite" };
  }
  const widths = samples.map(s => s.width);
  const lengths = samples.map(s => s.length);
  const widthMin = Math.min(...widths), widthMax = Math.max(...widths);
  const lengthMin = Math.min(...lengths), lengthMax = Math.max(...lengths);
  const widthCenter = widthMin / 2 + widthMax / 2, widthScale = widthMax / 2 - widthMin / 2;
  const lengthCenter = lengthMin / 2 + lengthMax / 2, lengthScale = lengthMax / 2 - lengthMin / 2;
  if (!(widthScale > 0) || !(lengthScale > 0) || !Number.isFinite(widthScale) || !Number.isFinite(lengthScale)) {
    return { ok: false, reason: "Width and length must each span a finite nonzero range" };
  }
  const rows = samples.map(s => features((s.width - widthCenter) / widthScale, (s.length - lengthCenter) / lengthScale));
  // Modified Gram-Schmidt QR avoids forming the less stable normal equations.
  const q: number[][] = [];
  const r = Array.from({ length: 6 }, () => Array<number>(6).fill(0));
  for (let j = 0; j < 6; j++) {
    const column = rows.map(row => row[j]);
    const originalNorm = Math.hypot(...column);
    for (let i = 0; i < j; i++) {
      r[i][j] = q[i].reduce((sum, value, k) => sum + value * column[k], 0);
      for (let k = 0; k < column.length; k++) column[k] -= r[i][j] * q[i][k];
    }
    r[j][j] = Math.hypot(...column);
    if (!Number.isFinite(r[j][j]) || r[j][j] <= 1e-10 * originalNorm) {
      return { ok: false, reason: "Scan design is rank deficient for a quadratic surface" };
    }
    q.push(column.map(value => value / r[j][j]));
  }
  const solve = (key: "wns" | "power" | "area"): QuadraticCoefficients => {
    const b = q.map(col => col.reduce((sum, value, k) => sum + value * samples[k][key], 0));
    const coefficients = Array<number>(6).fill(0);
    for (let i = 5; i >= 0; i--) {
      let value = b[i];
      for (let j = i + 1; j < 6; j++) value -= r[i][j] * coefficients[j];
      coefficients[i] = value / r[i][i];
    }
    return coefficients as QuadraticCoefficients;
  };
  const coefficients = { wns: solve("wns"), power: solve("power"), area: solve("area") };
  if (!Object.values(coefficients).flat().every(Number.isFinite)) {
    return { ok: false, reason: "Quadratic fit produced non-finite coefficients" };
  }
  return { ok: true, value: { normalization: { widthCenter, widthScale, lengthCenter, lengthScale }, coefficients, sampleCount: samples.length } };
}

/** Evaluate a fitted model at finite dimensions; no measured values are synthesized. */
export function predictQuadraticResponse(model: QuadraticResponseSurface, width: number, length: number): AnalysisResult<{ wns: number; power: number; area: number }> {
  if (!Number.isFinite(width) || !Number.isFinite(length)) return { ok: false, reason: "Dimensions must be finite" };
  const n = model.normalization;
  const terms = features((width - n.widthCenter) / n.widthScale, (length - n.lengthCenter) / n.lengthScale);
  const evaluate = (c: QuadraticCoefficients) => c.reduce((sum, value, i) => sum + value * terms[i], 0);
  const value = { wns: evaluate(model.coefficients.wns), power: evaluate(model.coefficients.power), area: evaluate(model.coefficients.area) };
  return Object.values(value).every(Number.isFinite) ? { ok: true, value } : { ok: false, reason: "Prediction is non-finite" };
}

function averageRanks(values: readonly number[]): number[] {
  const sorted = values.map((value, index) => ({ value, index })).sort ( (a, b) => a.value - b.value);
  const ranks = Array<number>(values.length);
  for (let start = 0; start < sorted.length;) {
    let end = start + 1;
    while (end < sorted.length && sorted[end].value === sorted[start].value) end++;
    const rank = (start + 1 + end) / 2;
    for (let i = start; i < end; i++) ranks[sorted[i].index] = rank;
    start = end;
  }
  return ranks;
}

/** Pearson correlation of average tie ranks; rejects missing/constant inputs. */
export function spearmanRho(actual: readonly number[], predicted: readonly number[]): AnalysisResult<number> {
  if (actual.length !== predicted.length || actual.length < 2 ||
      !Array.from(actual).every(Number.isFinite) || !Array.from(predicted).every(Number.isFinite)) {
    return { ok: false, reason: "Paired finite values are required (at least two)" };
  }
  const a = averageRanks(actual), b = averageRanks(predicted);
  const mean = (actual.length + 1) / 2;
  let covariance = 0, varianceA = 0, varianceB = 0;
  for (let i = 0; i < a.length; i++) {
    const x = a[i] - mean, y = b[i] - mean;
    covariance += x * y;
    varianceA += x * x;
    varianceB += y * y;
  }
  if (varianceA === 0 || varianceB === 0) return { ok: false, reason: "Correlation is undefined for constant ranks" };
  return { ok: true, value: Math.max(-1, Math.min(1, covariance / Math.sqrt(varianceA * varianceB))) };
}

/** Signed correlation must be at least 0.8. */
export function evaluateRhoGate(actual: readonly number[], predicted: readonly number[]): AnalysisResult<{ rho: number; passed: boolean }> {
  const result = spearmanRho(actual, predicted);
  return result.ok ? { ok: true, value: { rho: result.value, passed: result.value >= 0.8 } } : result;
}

export interface WallClockSummary {
  unit: "seconds";
  count: number;
  median: number;
  p95: number;
  passed: boolean;
}

/**
 * Summarize every observed duration in seconds. Median is the middle value (or
 * mean of the two middle values); P95 uses the nearest-rank empirical quantile.
 * Both limits are strict: median < 480 seconds and P95 < 900 seconds.
 */
export function summarizeWallClockSeconds(durations: readonly number[]): AnalysisResult<WallClockSummary> {
  if (durations.length === 0 || !Array.from(durations).every(value => Number.isFinite(value) && value >= 0)) {
    return { ok: false, reason: "At least one finite nonnegative duration in seconds is required" };
  }
  const sorted = [...durations].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  const median = sorted.length % 2 ? sorted[mid] : sorted[mid - 1] / 2 + sorted[mid] / 2;
  const p95 = sorted[Math.ceil(0.95 * sorted.length) - 1];
  return { ok: true, value: { unit: "seconds", count: sorted.length, median, p95, passed: median < 480 && p95 < 900 } };
}

export interface ScanSeedMeasurement {
  width: number;
  length: number;
  seed: number;
  status: string;
  wns?: number | null;
  power?: number | null;
  area?: number | null;
}

/** Only complete geometry groups with exactly three distinct successful finite measurements qualify. */
export function aggregateScanSeedMeasurements(rows: readonly ScanSeedMeasurement[]): { points: ScanMeasurement[]; excludedGroups: number; excludedRows: number } {
  const groups = new Map<number, Map<number, ScanSeedMeasurement[]>>();
  let excludedRows = 0;
  for (const row of rows) {
    if (!row || !Number.isFinite(row.width) || !Number.isFinite(row.length)) { excludedRows++; continue; }
    let lengths = groups.get(row.width);
    if (!lengths) { lengths = new Map(); groups.set(row.width, lengths); }
    const group = lengths.get(row.length) ?? []; group.push(row); lengths.set(row.length, group);
  }
  const points: ScanMeasurement[] = [];
  let excludedGroups = 0;
  for (const [width, lengths] of groups) for (const [length, group] of lengths) {
    if (group.length !== 3 || new Set(group.map(r => r.seed)).size !== 3 || group.some(r => !Number.isInteger(r.seed) || r.status !== "succeeded" || ![r.wns, r.power, r.area].every(v => typeof v === "number" && Number.isFinite(v)))) { excludedGroups++; continue; }
    const mean = (key: "wns" | "power" | "area") => group.reduce((sum, row) => sum + (row[key] as number) / 3, 0);
    const point = { width, length, wns: mean("wns"), power: mean("power"), area: mean("area") };
    if ([point.wns, point.power, point.area].every(Number.isFinite)) points.push(point); else excludedGroups++;
  }
  return { points, excludedGroups, excludedRows };
}

export type ScanMetric = "wns" | "power" | "area";
export type ScanWeights = Record<ScanMetric, number>;
export interface RankedScanMeasurement extends ScanMeasurement { cost: number; pareto: boolean }
/** Equal axes normalize to zero, and do not discriminate between geometries. */
export function rankScanMeasurements(points: readonly ScanMeasurement[], weights: ScanWeights): AnalysisResult<{points: RankedScanMeasurement[]; constantAxes: ScanMetric[]}> {
  const keys: ScanMetric[] = ["wns", "power", "area"];
  if (!weights || keys.some(k => !Number.isFinite(weights[k]) || weights[k] < 0) || !keys.some(k => weights[k] > 0)) return {ok:false,reason:"Weights must be finite, nonnegative, and have a positive sum"};
  if (!points.length || Array.from(points).some(p => !p || ![p.width,p.length,p.wns,p.power,p.area].every(Number.isFinite))) return {ok:false,reason:"Finite measured geometry points are required"};
  const values = (p: ScanMeasurement, k: ScanMetric) => k === "wns" ? -p.wns : p[k];
  const limits = Object.fromEntries(keys.map(k => { const a=points.map(p=>values(p,k)); return [k,{min:Math.min(...a),max:Math.max(...a)}]; })) as Record<ScanMetric,{min:number;max:number}>;
  const constantAxes = keys.filter(k => limits[k].min === limits[k].max);
  const largestWeight = Math.max(...keys.map(k => weights[k]));
  const scaled = keys.map(k => weights[k] / largestWeight), total = scaled.reduce((a,b)=>a+b,0);
  const ranked = points.map(p => {
    const cost = keys.reduce((sum,k,i) => {
      const {min,max}=limits[k];
      // Scaling before subtraction avoids overflow for opposite-sign extrema.
      const range = max - min;
      const normalized = min === max ? 0 : Number.isFinite(range) ? (values(p,k)-min)/range : (values(p,k)/2-min/2)/(max/2-min/2);
      return sum + scaled[i]/total*normalized;
    },0);
    const pareto = !points.some(other => other !== p && other.wns >= p.wns && other.power <= p.power && other.area <= p.area && (other.wns > p.wns || other.power < p.power || other.area < p.area));
    return {...p,cost,pareto};
  });
  return ranked.every(p=>Number.isFinite(p.cost)) ? {ok:true,value:{points:ranked,constantAxes}} : {ok:false,reason:"Normalized cost is non-finite"};
}

export interface CenterSensitivity { reference: number; width: number; length: number }
/** Relative derivatives at the midpoint of the fitted measurement rectangle. */
export function quadraticCenterSensitivity(model: QuadraticResponseSurface): Record<ScanMetric, AnalysisResult<CenterSensitivity>> {
  const n=model.normalization;
  const calculate = (metric: ScanMetric): AnalysisResult<CenterSensitivity> => {
    const c=model.coefficients[metric], reference=c[0];
    const magnitude=Math.max(...c.map(Math.abs));
    if (![...c,n.widthCenter,n.widthScale,n.lengthCenter,n.lengthScale].every(Number.isFinite) || n.widthScale <= 0 || n.lengthScale <= 0) return {ok:false,reason:"Fitted surface is invalid"};
    if (Math.abs(reference) <= magnitude * 1e-12) return {ok:false,reason:"Dimensionless sensitivity is unavailable because the center prediction is near zero"};
    const width=(n.widthCenter / n.widthScale) * (c[1] / reference), length=(n.lengthCenter / n.lengthScale) * (c[2] / reference);
    return [width,length].every(Number.isFinite) ? {ok:true,value:{reference,width,length}} : {ok:false,reason:"Dimensionless sensitivity is non-finite"};
  };
  return {wns:calculate("wns"),power:calculate("power"),area:calculate("area")};
}
