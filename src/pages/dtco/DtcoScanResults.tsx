import { useMemo, useState } from "react";
import type { Config, Data, Layout } from "plotly.js";
import { usePlotlyChart } from "../../hooks/usePlotlyChart";
import { aggregateScanSeedMeasurements, rankScanMeasurements, quadraticCenterSensitivity, evaluateRhoGate, fitQuadraticResponseSurface, predictQuadraticResponse, summarizeWallClockSeconds } from "../../../shared/dtcoScanAnalysis";
import type { QuadraticResponseSurface, ScanMeasurement } from "../../../shared/dtcoScanAnalysis";

export interface DtcoScanArtifact {
  role: string;
  href: string;
  sha256: string;
  /** Actual rendered image URL, when a preview was produced for this artifact. */
  previewUrl?: string;
}
export interface DtcoScanRun {
  id: string;
  widthUm: number;
  lengthUm: number;
  seed: number;
  status: string;
  wallClockSeconds?: number | null;
  physicalMode?: "geometry-matched" | "fixed-official-layout-recharacterization";
  /** Measured WNS in ns, power in W, and area in µm². */
  measured?: { wns?: number | null; power?: number | null; area?: number | null } | null;
  l1Score?: number | null;
  l3Score?: number | null;
  artifacts?: readonly DtcoScanArtifact[];
  stages?: readonly { kind: string; status: string; errorCode?: string }[];
}
export interface DtcoScanResultsProps { runs: readonly DtcoScanRun[] }

type Metric = "wns" | "power" | "area";
const metricNames: Record<Metric, string> = { wns: "WNS (ns)", power: "Power (W)", area: "Area (µm²)" };
const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const display = (value: unknown): string => finite(value) ? String(value) : "Unavailable";

/** Only complete, successful, measured runs contribute to the surface. */
export function scanMeasurements(runs: readonly DtcoScanRun[]): ScanMeasurement[] {
  return runs.flatMap(run => {
    const m = run.measured;
    return run.status === "succeeded" && finite(run.widthUm) && finite(run.lengthUm) &&
      finite(m?.wns) && finite(m?.power) && finite(m?.area)
      ? [{ width: run.widthUm, length: run.lengthUm, wns: m.wns, power: m.power, area: m.area }] : [];
  });
}

/** Completeness requires 55 distinct geometry points, each with three distinct seeds. */
export function completeScan(runs: readonly DtcoScanRun[]): boolean {
  if (runs.length !== 165 || new Set(runs.map(run => run.id)).size !== 165 ||
      runs.some(run => run.status !== "succeeded" || ![run.widthUm, run.lengthUm].every(value => finite(value) && value > 0) || !Number.isSafeInteger(run.seed) || run.seed < 0)) return false;
  const points = new Map<string, Set<number>>();
  for (const run of runs) {
    const key = JSON.stringify([run.widthUm, run.lengthUm]);
    const seeds = points.get(key) ?? new Set<number>();
    seeds.add(run.seed);
    points.set(key, seeds);
  }
  return new Set(runs.map(run => run.widthUm)).size === 11 && new Set(runs.map(run => run.lengthUm)).size === 5 && new Set(runs.map(run => run.seed)).size === 3 && points.size === 55 && [...points.values()].every(seeds => seeds.size === 3);
}

/** Missing or invalid scores in any successful run make the gate unavailable. */
export function scanRho(runs: readonly DtcoScanRun[]) {
  const completed = runs.filter(run => run.status === "succeeded");
  if (completed.length < 2 || completed.some(run => !finite(run.l1Score) || !finite(run.l3Score))) {
    return { ok: false as const, reason: "At least two complete L1 and L3 score pairs are required for all successful runs." };
  }
  return evaluateRhoGate(completed.map(run => run.l1Score as number), completed.map(run => run.l3Score as number));
}

const plotConfig: Partial<Config> = { responsive: true, displayModeBar: false };
function Surface({ model, metric }: { model: QuadraticResponseSurface; metric: Metric }): JSX.Element {
  const data = useMemo<Data[]>(() => {
    const axis = Array.from({ length: 21 }, (_, i) => -1 + i / 10);
    const n = model.normalization;
    const z = axis.map(l => axis.map(w => {
      const prediction = predictQuadraticResponse(model, n.widthCenter + w * n.widthScale, n.lengthCenter + l * n.lengthScale);
      return prediction.ok ? prediction.value[metric] : null;
    }));
    return [{ type: "surface", x: axis, y: axis, z, colorscale: "Viridis" } as Data];
  }, [model, metric]);
  const layout = useMemo<Partial<Layout>>(() => ({
    autosize: true, margin: { l: 0, r: 0, t: 20, b: 0 },
    scene: { xaxis: { title: { text: "Normalized width" } }, yaxis: { title: { text: "Normalized length" } }, zaxis: { title: { text: metricNames[metric] } } },
  }), [metric]);
  const ref = usePlotlyChart(data, layout, plotConfig);
  return <div className="plot-host" aria-label={`Quadratic ${metricNames[metric]} response surface`}><div ref={ref} style={{ width: "100%", height: 420 }} /></div>;
}

function ParetoPlot({ points }: { points: readonly (ScanMeasurement & { cost: number; pareto: boolean })[] }): JSX.Element {
  const data = useMemo<Data[]>(() => [false, true].map(pareto => {
    const selected = points.filter(point => point.pareto === pareto);
    return { type: "scatter", mode: "markers", name: pareto ? "Pareto" : "Other", x: selected.map(p => p.power), y: selected.map(p => p.wns), text: selected.map(p => `W ${p.width} µm, L ${p.length} µm, area ${p.area} µm²`), hovertemplate: "%{text}<br>Power %{x} W<br>WNS %{y} ns<extra></extra>" } as Data;
  }), [points]);
  const layout = useMemo<Partial<Layout>>(() => ({ autosize: true, xaxis: { title: { text: "Power (W)" } }, yaxis: { title: { text: "WNS (ns)" } }, margin: { l: 70, r: 20, t: 20, b: 60 } }), []);
  const ref = usePlotlyChart(data, layout, plotConfig);
  return <div className="plot-host" aria-label="Measured Pareto scatter: WNS versus power"><div ref={ref} style={{ width: "100%", height: 360 }} /></div>;
}

export function RunArtifacts({ run }: { run: DtcoScanRun }): JSX.Element {
  return <details>
    <summary>Details for run {run.id}</summary>
    <h4>Stages</h4>
    {!run.stages?.length ? <p>Stage status unavailable.</p> : <ul>{run.stages.map((stage, index) => <li key={`${stage.kind}-${index}`}>{stage.kind}: {stage.status}{stage.errorCode ? ` · ${stage.errorCode}` : ""}</li>)}</ul>}
    <h4>Artifacts</h4>
    {!run.artifacts?.length ? <p>Artifacts unavailable.</p> : <ul>{run.artifacts.map((artifact, index) => <li key={`${artifact.role}-${index}`}>
      <a href={artifact.href}>{artifact.role}</a> · SHA256 <code>{artifact.sha256}</code>
      {artifact.previewUrl ? <figure><img src={artifact.previewUrl} alt={`${artifact.role} preview for run ${run.id}`} loading="lazy" /><figcaption>{artifact.role} preview</figcaption></figure> : null}
    </li>)}</ul>}
  </details>;
}

export function DtcoScanResults({ runs }: DtcoScanResultsProps): JSX.Element {
  const [metric, setMetric] = useState<Metric>("wns");
  const [analysisOpen, setAnalysisOpen] = useState(false);
  const [weights, setWeights] = useState<Record<Metric, number>>({ wns: 1, power: 1, area: 1 });
  const grouped = useMemo(() => aggregateScanSeedMeasurements(runs.map(run => ({ width: run.widthUm, length: run.lengthUm, seed: run.seed, status: run.status, wns: run.measured?.wns, power: run.measured?.power, area: run.measured?.area }))), [runs]);
  const fit = useMemo(() => fitQuadraticResponseSurface(grouped.points), [grouped]);
  const ranked = useMemo(() => rankScanMeasurements(grouped.points, weights), [grouped, weights]);
  const sensitivity = fit.ok ? quadraticCenterSensitivity(fit.value)[metric] : fit;
  const rho = useMemo(() => scanRho(runs), [runs]);
  const complete = useMemo(() => completeScan(runs), [runs]);
  const successfulCount = runs.filter(run => run.status === "succeeded").length;
  const timing = useMemo(() => runs.length && runs.every(run => finite(run.wallClockSeconds))
    ? summarizeWallClockSeconds(runs.map(run => run.wallClockSeconds as number))
    : { ok: false as const, reason: "Wall-clock duration is missing for one or more runs." }, [runs]);
  return <section aria-label="Scan results">
    <h3>Scan results</h3>
    {runs.some(run => run.physicalMode === "fixed-official-layout-recharacterization") && <p>Fixed official cell layouts · electrical recharacterization; resized transistor geometry is not layout-verified.</p>}
    {!runs.length ? <p>No scan runs available.</p> : <>
      <div style={{ overflowX: "auto" }}><table className="jobs-table"><thead><tr><th>Run</th><th>Width (µm)</th><th>Length (µm)</th><th>Seed</th><th>Status</th><th>Wall clock (s)</th><th>WNS (ns)</th><th>Power (W)</th><th>Area (µm²)</th><th>Stages / artifacts</th></tr></thead>
        <tbody>{runs.map(run => <tr key={run.id}><td>{run.id}</td>
          <td>{display(run.widthUm)}</td><td>{display(run.lengthUm)}</td><td>{display(run.seed)}</td><td>{run.status}</td><td>{display(run.wallClockSeconds)}</td>
          <td>{display(run.measured?.wns)}</td><td>{display(run.measured?.power)}</td><td>{display(run.measured?.area)}</td><td><RunArtifacts run={run} /></td></tr>)}</tbody></table></div>
    </>}
    <section aria-label="L1 and L3 rank correlation">
      <h4>L1 / L3 Spearman correlation</h4>
      <p>L1 is a predeclared calibrated cell-delay WNS heuristic; it assumes the baseline path scales with worst cell delay and is not full-chip timing analysis.</p>
      <p>{successfulCount} successful runs of {runs.length} recorded · acceptance requires 165 successful runs across 55 points with three unique seeds each.</p>
      {rho.ok ? <p className={rho.value.passed ? "jobs-notice" : "jobs-notice jobs-notice--error"} style={!rho.value.passed ? { color: "#b42318" } : undefined}>ρ = {rho.value.rho.toFixed(3)} · {complete ? (rho.value.passed ? "Pass" : "Fail") : "Provisional — scan incomplete or failed"} (threshold ≥ 0.8; correlation only, full acceptance requires verification)</p>
        : <p className="jobs-notice jobs-notice--warning">Unavailable: {rho.reason}</p>}
    </section>
    <section aria-label="Wall clock summary"><h4>Wall clock</h4>{timing.ok
      ? <p>Median {timing.value.median} s · P95 {timing.value.p95} s · {timing.value.count} runs · {complete ? (timing.value.passed ? "Pass" : "Fail") : "Provisional — scan incomplete or failed"} (median &lt; 480 s, P95 &lt; 900 s)</p>
      : <p>Unavailable: {timing.reason}</p>}</section>
    <details onToggle={event => setAnalysisOpen(event.currentTarget.open)}><summary>Measured ranking and Pareto analysis</summary>
      <p>{complete && grouped.points.length === 55 ? "Complete" : "Provisional — scan incomplete or measured seed groups missing"}: {grouped.points.length} geometry means; {grouped.excludedGroups} incomplete or invalid groups excluded; {grouped.excludedRows} rows with invalid geometry excluded. Each mean requires three distinct successful seeds with finite measurements.</p>
      <p>Weights are nonnegative. WNS is better when higher; power and area are better when lower. Each metric is normalized over the measured geometry-mean range; constant metrics contribute zero. Lower weighted cost is better. Pareto dominance uses all three measurements regardless of weights.</p>
      <div className="dtco-grid">{(["wns", "power", "area"] as Metric[]).map(name => <label key={name}>{metricNames[name]} weight <input type="number" min="0" step="any" value={weights[name]} onChange={event => { const value = event.currentTarget.valueAsNumber; if (Number.isFinite(value) && value >= 0) setWeights(old => ({ ...old, [name]: value })); }} /></label>)}</div>
      {ranked.ok ? <>{analysisOpen && <ParetoPlot points={ranked.value.points} />}<div style={{ overflowX: "auto" }}><table className="jobs-table"><thead><tr><th>Rank</th><th>Width (µm)</th><th>Length (µm)</th><th>WNS (ns)</th><th>Power (W)</th><th>Area (µm²)</th><th>Cost</th><th>Pareto</th></tr></thead><tbody>{[...ranked.value.points].sort((a, b) => a.cost - b.cost).map((p, i) => <tr key={`${p.width}-${p.length}`}><td>{i + 1}</td><td>{p.width}</td><td>{p.length}</td><td>{p.wns}</td><td>{p.power}</td><td>{p.area}</td><td>{p.cost.toFixed(4)}</td><td>{p.pareto ? "Yes" : "No"}</td></tr>)}</tbody></table></div></> : <p>Unavailable: {ranked.reason}</p>}
    </details>
    <section aria-label="Quadratic response surface"><h4>Quadratic response surface</h4>
      {fit.ok ? <><label>Metric <select value={metric} onChange={event => setMetric(event.target.value as Metric)}><option value="wns">WNS</option><option value="power">Power</option><option value="area">Area</option></select></label>
        <p>Fitted from {fit.value.sampleCount} complete three-seed geometry means. Axes are centered and scaled to the measured width and length ranges.</p><Surface model={fit.value} metric={metric} />
        <p>Dimensionless fitted sensitivity at the measured rectangle center (x/y · dy/dx): {sensitivity.ok ? `W ${sensitivity.value.width.toPrecision(4)} · L ${sensitivity.value.length.toPrecision(4)} (predicted ${metricNames[metric]} ${sensitivity.value.reference.toPrecision(4)})` : `Unavailable: ${sensitivity.reason}`}</p></>
        : <p>Unavailable: {fit.reason}</p>}
    </section>
  </section>;
}
