import { useState } from "react";
import { cellArchitectureMetricLabels, displayCellMetric, cellArchitecturePair, cellReproducibility, cellHeightInteraction, type CellArchitectureResult } from "./cellArchitectureHelpers";
import { ResearchTemplateComplianceBanner } from "./ResearchTemplateComplianceBanner";

export interface DtcoCellArchitectureResultsProps {
  rows: readonly CellArchitectureResult[];
  selectedIds?: readonly string[];
  onSelect?(ids: string[]): void;
  embedded?: boolean;
  onCancelWorkflow?(id: string): void;
  cancellingWorkflowId?: string | null;
  cancellationError?: {id: string; message: string} | null;
}
function Radar({ rows }: { rows: [CellArchitectureResult, CellArchitectureResult] }): JSX.Element {
  const pair = cellArchitecturePair(...rows);
  if (pair.reason) return <p className="jobs-notice jobs-notice--warning">PPA radar unavailable: {pair.reason}</p>;
  const n = pair.metrics.length;
  const point = (i: number, radius: number) => { const angle = -Math.PI / 2 + i * Math.PI * 2 / n; return [160 + Math.cos(angle) * radius, 140 + Math.sin(angle) * radius]; };
  return <figure className="dtco-plot"><figcaption>PPA radar · each axis divided by the larger measured value</figcaption>
    <svg viewBox="0 0 320 290" role="img" aria-label="Authoritative common-lock PPA comparison radar">
      {pair.metrics.map((key, i) => { const end = point(i, 90), label = point(i, 118); return <g key={key}><line x1="160" y1="140" x2={end[0]} y2={end[1]} stroke="currentColor" opacity=".25" /><text x={label[0]} y={label[1]} textAnchor="middle">{cellArchitectureMetricLabels[key]}</text></g>; })}
      {rows.map((row, j) => <polygon key={row.id} points={pair.metrics.map((key, i) => { const max = Math.max(rows[0].measured![key]!, rows[1].measured![key]!); return point(i, max ? row.measured![key]! / max * 90 : 0).join(","); }).join(" ")} fill={j ? "#d97706" : "#2563eb"} fillOpacity=".12" stroke={j ? "#d97706" : "#2563eb"} strokeWidth="2" />)}
    </svg><p><span style={{ color: "#2563eb" }}>{rows[0].label}</span> · <span style={{ color: "#d97706" }}>{rows[1].label}</span></p><p className="hint">Power, area and delay: lower is better. Fmax: higher is better. This chart is not a combined score; absent metrics are omitted.</p>
  </figure>;
}
function GoldenPv({ row }: { row: CellArchitectureResult }): JSX.Element {
  return <><ul>{(row.goldenPv ?? []).map((pv, i) => <li key={pv.cellName + i}>{pv.cellName}: {pv.status}{pv.reason ? ` · ${pv.reason}` : ""}</li>)}</ul>{row.goldenPv?.length !== 3 ? <p>Three-golden-cell PV gate unavailable: {row.goldenPv?.length ?? 0} of 3 statuses recorded.</p> : null}</>;
}
function GenerationApplied({row}:{row:CellArchitectureResult}):JSX.Element {
  const generation=row.appliedNativeParameters?.generation;
  if(!generation?.pinAccess&&!generation?.arrangement)return <>Unavailable · no verified generation application metadata recorded.</>;
  return <>{generation.pinAccess?<p>Pin access count: {generation.pinAccess.count} · phase: {generation.pinAccess.phase}<small><a href={`/api/artifacts/${encodeURIComponent(generation.pinAccess.artifactId)}/download`}>Verified generation pin-access evidence</a> · SHA256 <code>{generation.pinAccess.sha256}</code></small></p>:<p>Pin access: no verified generation application metadata recorded.</p>}
    {generation.arrangement?<p>Transistor arrangement: {generation.arrangement.value} · order: {generation.arrangement.order}<small><a href={`/api/artifacts/${encodeURIComponent(generation.arrangement.artifactId)}/download`}>Verified generation arrangement evidence</a> · SHA256 <code>{generation.arrangement.sha256}</code></small></p>:<p>Arrangement: no verified generation application metadata recorded.</p>}
    <small>Verified generation sidecars only; these do not establish height or threshold-model application, routing application or library qualification.</small></>;
}
export function DtcoCellArchitectureResults({ rows, selectedIds, onSelect, embedded = false, onCancelWorkflow, cancellingWorkflowId, cancellationError }: DtcoCellArchitectureResultsProps): JSX.Element {
  const [localIds, setLocalIds] = useState<string[]>([]);
  const ids = selectedIds ?? localIds;
  const selected = embedded ? [...rows] : rows.filter(row => ids.includes(row.id));
  const select = (next: string[]) => { setLocalIds(next); onSelect?.(next); };
  const interaction = cellHeightInteraction(rows);
  const metricKeys = [...new Set(selected.flatMap(row => row.characterization?.metrics?.map(metric => metric.key) ?? []))];
  const stageKinds = [...new Set(selected.flatMap(row => row.stages?.map(stage => stage.kind) ?? []))];
  return <section className="jobs-card dtco-results" aria-labelledby="dtco-cell-architecture-results-title">
    {!embedded && <div className="jobs-card__heading"><div><h2 id="dtco-cell-architecture-results-title">Cell architecture results</h2><p>Choose native runs for a shared side-by-side comparison.</p></div></div>}
    {!embedded && <ResearchTemplateComplianceBanner />}
    {!rows.length ? <p className="jobs-empty">No recorded native cell architecture runs.</p> : <>
      {!embedded && <fieldset className="dtco-result-selection"><legend>Select results to compare</legend><div className="dtco-selection-evaluations">{rows.map(row => <label key={row.id}><input type="checkbox" checked={ids.includes(row.id)} onChange={event => select(event.target.checked ? [...ids, row.id] : ids.filter(id => id !== row.id))} />{row.label} · {row.status}</label>)}</div></fieldset>}
      {rows.filter(row => row.failure || row.status === "failed" || row.status === "rejected").map(row => <p key={row.id} className="jobs-notice jobs-notice--error">{row.label}: {row.failure ?? `Native branch ${row.status}; failure details unavailable.`}</p>)}
      {!selected.length ? <p>Select recorded runs to compare measurements and evidence.</p> : <>
        <div className="jobs-table-scroll"><table className="jobs-table dtco-detail-table"><thead><tr><th>Measurement / evidence</th>{selected.map(row => <th key={row.id}>{row.label}<small>{row.id}</small></th>)}</tr></thead>
          <tbody><tr><th>Record type</th>{selected.map(row => <td key={row.id}>{row.origin === "workflow" ? "Native workflow observation · qualification not established" : row.origin === "registry" ? "Cell registry evaluation" : "Recorded run"}</td>)}</tr>
          <tr><th>Status</th>{selected.map(row => <td key={row.id}>{row.status}{row.origin === "workflow" && onCancelWorkflow && ["queued", "running"].includes(row.status) ? <button type="button" className="jobs-secondary-button" disabled={!!cancellingWorkflowId} onClick={() => onCancelWorkflow(row.id.slice("workflow:".length))}>{cancellingWorkflowId === row.id.slice("workflow:".length) ? "Requesting cancellation…" : "Cancel workflow"}</button> : null}{row.origin === "workflow" && cancellationError?.id === row.id.slice("workflow:".length) ? <small role="alert">{cancellationError.message}</small> : null}</td>)}</tr>
          {stageKinds.map(kind => <tr key={kind}><th>Stage: {kind}</th>{selected.map(row => { const stage = row.stages?.find(item => item.kind === kind); return <td key={row.id}>{stage ? <>{stage.status}{stage.errorCode ? <small>Error: {stage.errorCode}</small> : null}</> : "Not recorded"}</td>; })}</tr>)}
          {(Object.keys(cellArchitectureMetricLabels) as (keyof typeof cellArchitectureMetricLabels)[]).map(key => <tr key={key}><th>{cellArchitectureMetricLabels[key]}</th>{selected.map(row => <td key={row.id}>{row.status === "succeeded" && row.measured?.authoritative && row.measured.consistent ? displayCellMetric(row.measured[key]) : "Unavailable"}</td>)}</tr>)}
          {metricKeys.length ? <tr><th>Characterization interpretation</th>{selected.map(row => <td key={row.id}>Cell-level direct SPICE / LibcharX pairs in recorded SI units. Signed internal energy is retained. These values are not chip PPA or library qualification.</td>)}</tr> : null}
          {metricKeys.map(key => { const reference = selected.flatMap(row => row.characterization?.metrics ?? []).find(metric => metric.key === key)!; return <tr key={key}><th>{reference.metric} ({reference.unit})<small>Input: {reference.input ?? "—"} · state: {reference.state ?? "—"} · fixed: {JSON.stringify(reference.fixed)}</small><small>Slew: {reference.slewSeconds ?? "—"} s · load: {reference.loadFarads ?? "—"} F</small></th>{selected.map(row => { const metric = row.characterization?.metrics?.find(item => item.key === key && item.unit === reference.unit); return <td key={row.id}>{metric ? <>Direct SPICE: {metric.direct.toExponential(6)} {metric.unit}<br />LibcharX: {metric.libcharx.toExponential(6)} {metric.unit}<small>Recorded cell: {metric.cellName}</small></> : "Unavailable · matching verified metric not retained"}</td>; })}</tr>; })}
          {metricKeys.length ? <tr><th>Verified characterization conditions</th>{selected.map(row => { const c = row.characterization?.conditions; return <td key={row.id}>{c ? <>{c.supplyVolts} V · {c.temperatureC} °C · section {c.modelSection}<small>Slew (s): {c.slewSeconds.join(", ")} · load (F): {c.loadFarads.join(", ")}</small><small>SPICE scale: {c.spiceScale ?? "not recorded"}</small><small>Conditions SHA256: <code>{c.conditionsSha256}</code></small><small>Model entry SHA256: <code>{c.modelEntrySha256}</code></small>{c.modelSha256.map(hash => <small key={hash}>Model SHA256: <code>{hash}</code></small>)}<small>These bindings do not establish application of every requested architecture control.</small></> : "Unavailable"}</td>; })}</tr> : null}
          <tr><th>Actual GDS</th>{selected.map(row => <td key={row.id}>{row.gdsDownloadUrl ? <a href={row.gdsDownloadUrl}>Download recorded GDS</a> : "Unavailable"}<small>Measured rail layer: {row.measuredRailLayer ?? "Unavailable"}</small></td>)}</tr>
          <tr><th>Golden-cell PV</th>{selected.map(row => <td key={row.id}><GoldenPv row={row} /></td>)}</tr>
          <tr><th>Reproducibility</th>{selected.map(row => <td key={row.id}>{cellReproducibility(row)}</td>)}</tr></tbody>
        </table></div>
        {selected.length === 2 && !cellArchitecturePair(selected[0], selected[1]).reason ? <Radar rows={[selected[0], selected[1]]} /> : <p>PPA radar not computed: two authoritative compatible measured runs are required.</p>}
        <details className="dtco-combined-details"><summary>Selected run details and provenance</summary>
          <div className="jobs-table-scroll"><table className="jobs-table dtco-detail-table"><thead><tr><th>Provenance</th>{selected.map(row => <th key={row.id}>{row.label}</th>)}</tr></thead><tbody>
            <tr><th>Requested architecture vector</th>{selected.map(row => <td key={row.id}><pre>{JSON.stringify(row.variables, null, 2)}</pre></td>)}</tr>
            <tr><th>Generation applied native parameters</th>{selected.map(row => <td key={row.id}><GenerationApplied row={row}/></td>)}</tr>
            <tr><th>Route applied native parameters</th>{selected.map(row => <td key={row.id}>Unavailable · no verified route application evidence recorded.</td>)}</tr>
            <tr><th>Common lock</th>{selected.map(row => <td key={row.id}><code>{row.commonLockDigest ?? "Unavailable"}</code></td>)}</tr>
            <tr><th>Native failure</th>{selected.map(row => <td key={row.id}>{row.failure ?? "No failure detail recorded."}</td>)}</tr>
            <tr><th>Retained stage artifacts</th>{selected.map(row => <td key={row.id}>{row.stages?.some(stage => stage.artifacts.length) ? <ul>{row.stages.flatMap(stage => stage.artifacts.map(artifact => <li key={`${stage.kind}-${artifact.id}`}><a href={artifact.downloadUrl}>{stage.kind}: {artifact.role}</a><small>{artifact.sizeBytes} bytes · SHA256 <code>{artifact.sha256}</code></small></li>))}</ul> : "No retained artifacts recorded."}</td>)}</tr>
          </tbody></table></div>
        </details>
      </>}
    </>}
    <section aria-label="Threshold scale and cell height interaction"><h3>vth0Scale × cell height</h3>
      {"contrastW" in interaction ? <p>Descriptive power difference-in-differences: {interaction.contrastW} W across scales {interaction.low}–{interaction.high} ({interaction.count} recorded observations). This contrast does not establish statistical significance.</p> : <p>{interaction.reason}</p>}
    </section>
  </section>;
}
