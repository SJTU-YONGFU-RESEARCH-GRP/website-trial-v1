import {DtcoCellMatrixProgress} from './DtcoCellMatrixProgress';
import type {CellMatrixState} from './useDtcoCellMatrix';
import {DtcoCandidatePreparation} from './DtcoCandidatePreparation';
import type {CandidatePreparationState} from './useDtcoCandidatePreparation';
import type {AcgWorkflowAttempt} from '../../../shared/contracts/acgCellgen';
import {DtcoCellInteractionEvidence,DtcoCellInteractionSummary} from './DtcoCellInteractionEvidence';
import type {AcgCellInteraction} from '../../../shared/contracts/acgCellInteraction';
import {DtcoPairedStageProgress,pairedStageSummary} from './DtcoPairedStageProgress';
import type {DtcoSampledLayout} from '../../../shared/contracts/dtcoSampledLayout';
import { DtcoResearchDiagnosticEvidence } from './DtcoResearchDiagnosticEvidence';
import type { AcgResearchDiagnostic } from '../../../shared/contracts/acgResearchDiagnostic';
import { DtcoPairedIbexResults } from './DtcoPairedIbexResults';
import type { AcgPairedReadRun, AcgPairedReadBranch } from '../../../shared/contracts/acgPairedIbex';
import type { AcgGoldenPvView } from '../../../shared/contracts/acgGoldenPv';
import { DtcoGoldenPvEvidence } from './DtcoGoldenPvEvidence';
import { ResearchLibraryBuildCard } from './ResearchLibraryBuildCard';
import { useEffect, useRef, useState } from "react";
import { DtcoPipelineResults, type DtcoPipelineEntry } from "./DtcoPipelineResults";
import { DtcoComparison } from "./DtcoComparison";
import { DtcoResultLayouts, RetainedGdsThumbnail } from "./DtcoResultLayouts";
import { toggleSavedMeasurement } from "./resultHelpers";

import { isSelectionResult, type DtcoSavedResult } from "./unifiedResultHelpers";
import { DtcoResultDetails } from "./DtcoResultDetails";
import { resultViews, resultScope, resultSource, type ScanResultEntry } from './resultViewHelpers';
import { cellArchitectureMetricLabels, displayCellMetric, type CellArchitectureResult } from './cellArchitectureHelpers';
import { ResearchTemplateComplianceBanner } from './ResearchTemplateComplianceBanner';
import { DtcoCellArchitectureResults } from './DtcoCellArchitectureResults';
import { DtcoScanResults } from './DtcoScanResults';

function SampledMeasurements({ layout }: { layout: DtcoSampledLayout }): JSX.Element {
  if (layout.stage !== 'finish') return <>Awaiting final routing measurements</>;
  if (!layout.metrics) return <>Final measurements unavailable</>;
  const { maxFrequencyMHz, powerW, areaUm2 } = layout.metrics;
  return <>STA estimated maximum frequency (MHz): {maxFrequencyMHz}<br />
    Power (W): {powerW}<br />Area (µm²): {areaUm2}
  </>;
}

function SampledComparison({ layout }: { layout: DtcoSampledLayout }): JSX.Element {
  if (layout.comparisonUrl) return <a href={layout.comparisonUrl}>Download paired PPA comparison</a>;
  const failure = layout.peerFailure;
  if (!failure) return <>Awaiting verified paired PPA report</>;
  const library = layout.branch === 'official' ? 'Research' : 'Official';
  const stage = { grt: 'global routing', route: 'detailed routing', finish: 'final GDS and PPA generation' }[failure.stage];
  if (failure.congestion) {
    const { code, totalOverflow } = failure.congestion;
    return <>Paired comparison unavailable<small>{library} library stopped during {stage} · Routing congestion ({code}){totalOverflow !== undefined && ` · Total overflow: ${totalOverflow}`}</small></>;
  }
  const reason = failure.type === 'TimeoutExpired' ? 'Timed out' : failure.type;
  return <>Paired comparison unavailable<small>{library} library stopped during {stage} · {reason}{failure.seconds !== undefined && ` (${failure.seconds} s)`}</small></>;
}

function PairedLayout({ branch, active, title }: { branch: AcgPairedReadBranch; active: boolean; title: string }): JSX.Element {
  const gds = branch.result?.artifacts.find(artifact => artifact.role === 'gds');
  if (!gds) return <>GDS unavailable</>;
  return active
    ? <RetainedGdsThumbnail title={title} artifactId={gds.id} downloadUrl={gds.downloadUrl} />
    : <a href={gds.downloadUrl}>Download GDS</a>;
}

export function DtcoResults({ cellMatrix, candidatePreparation, candidateWorkflows = [], candidateReadOnly = false, onViewCandidatePair, onSelectLibrary, libraryOwner, rows, selectedIds, onSelect, active, pipelines = [], nativeRows = [], scans = [], onCancelScan, cancellingScan = false, goldenPv, pairedRuns = [], pairedReadError, sampledLayouts = [], researchDiagnostics = [], cellInteractions = [], onCancelPair, cancellingPair = false, onCancelCellWorkflow, cancellingCellWorkflowId, cellWorkflowCancellationError }: { cellMatrix?:CellMatrixState; candidatePreparation?:CandidatePreparationState; candidateWorkflows?:AcgWorkflowAttempt[]; candidateReadOnly?:boolean; onViewCandidatePair?(id:string):void; onSelectLibrary?(rows:AcgWorkflowAttempt[]):void; libraryOwner?:string; rows: DtcoSavedResult[]; selectedIds: string[]; onSelect(ids: string[]): void; active: boolean; pipelines?: DtcoPipelineEntry[]; nativeRows?: readonly CellArchitectureResult[]; scans?: ScanResultEntry[]; onCancelScan?(id: string): void; cancellingScan?: boolean; goldenPv?: AcgGoldenPvView; pairedRuns?: AcgPairedReadRun[]; pairedReadError?: string | null; sampledLayouts?: DtcoSampledLayout[]; researchDiagnostics?: AcgResearchDiagnostic[]; cellInteractions?: AcgCellInteraction[]; onCancelPair?(id:string):void; cancellingPair?:boolean; onCancelCellWorkflow?(id:string):void; cancellingCellWorkflowId?:string|null; cellWorkflowCancellationError?:{id:string;message:string}|null }): JSX.Element {
  const [query, setQuery] = useState(""), [mode, setMode] = useState(""), [origin, setOrigin] = useState("");
  const [open, setOpen] = useState(false), [baselineId, setBaselineId] = useState("");
  const dropdown = useRef<HTMLDivElement>(null);
  const views = resultViews(rows, nativeRows, scans, pipelines, goldenPv, pairedRuns, researchDiagnostics, cellInteractions, sampledLayouts);
  const filtered = views.filter(row => (!mode || row.scope === mode) && (!origin || row.source === origin) && (!query || [row.name, row.candidate, row.id, row.conditions, row.status, row.source].join(' ').toLowerCase().includes(query.toLowerCase())));
  const selected = selectedIds.flatMap(id => { const row = views.find(item => item.id === id); return row ? [row] : []; });
  const saved = selected.flatMap(row => row.saved ? [row.saved] : []);
  const native = selected.flatMap(row => row.native ? [row.native] : []);
  useEffect(() => {
    if (baselineId && !selectedIds.includes(baselineId)) setBaselineId("");
  }, [selectedIds, baselineId]);
  useEffect(() => {
    if (!open) return;
    const outside = (event: MouseEvent) => { if (dropdown.current && !dropdown.current.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, [open]);
  return <div className="dtco-results chart-card">
    <div className="digital-workflows__heading"><h2>DTCO results</h2><p>Select saved results to compare PPA and timing and inspect layouts, logs, and provenance. Selection never starts a calculation.</p></div>
    <ResearchTemplateComplianceBanner />
    {goldenPv ? <section className="jobs-card" id="dtco-golden-pv-regression" aria-labelledby="dtco-golden-pv-regression-title">
      <div className="jobs-card__heading"><div><h2 id="dtco-golden-pv-regression-title">Golden-cell PV checker regression</h2><p>Three official sky130 controls exercise the real physical-verification checker. Checker regression evidence only: it does not qualify generated candidates, the research library or foundry signoff.</p></div></div>
      <DtcoGoldenPvEvidence evidence={goldenPv} />
    </section> : null}
    <ResearchLibraryBuildCard key={libraryOwner} onSelectWorkflows={candidateReadOnly ? undefined : onSelectLibrary} />
    {pairedReadError ? <p className="jobs-notice jobs-notice--error" role="alert">Paired history could not be refreshed: {pairedReadError} Last loaded results remain visible and may be out of date. Use Refresh Results to retry.</p> : null}
    <fieldset className="dtco-result-selection"><legend>Results ({filtered.length} of {views.length} shown)</legend>
      <div ref={dropdown} className="dtco-multi-select" onKeyDown={event => { if (event.key === "Escape") setOpen(false); }}>
        <div className="dtco-result-filter-bar">
          <label>Search results<input type="search" aria-label="Search DTCO results" value={query} placeholder="Name, result ID, round or conditions" onChange={event => { setQuery(event.target.value); setOpen(true); }} onFocus={() => setOpen(true)} /></label>
          <label>Measurement scope<select aria-label="Filter measurement scope" value={mode} onChange={event => setMode(event.target.value)}><option value="">All scopes</option><option value="schematic">Schematic SPICE</option><option value="extracted">Extracted capacitance</option><option value="liberty">Pre-layout Liberty / OpenSTA</option><option value="native">Native workflow / registry</option><option value="scan">NMOS W/L scan</option><option value="pipeline">Platform pipeline</option><option value="golden-pv">Checker regression / official controls</option><option value="paired-ibex">Paired Ibex</option><option value="research-diagnostic">Research diagnostic</option><option value="cell-interaction">Cell interaction</option></select></label>
          <label>Source<select aria-label="Filter result source" value={origin} onChange={event => setOrigin(event.target.value)}><option value="">All sources</option><option value="optimization">Automatic optimization</option><option value="experiment">Batch experiment</option><option value="selection">Standard-cell selection</option><option value="cell-architecture">Cell architecture</option><option value="scan">NMOS W/L scan</option><option value="pipeline">Platform pipeline</option><option value="golden-pv">Checker regression / official controls</option><option value="paired-ibex">Paired Ibex</option><option value="research-diagnostic">Research diagnostic</option><option value="cell-interaction">Cell interaction</option></select></label>
          <button type="button" className="jobs-secondary-button" disabled={!selectedIds.length} onClick={() => { onSelect([]); setBaselineId(""); }}>Clear</button>
        </div>
        <button type="button" className="dtco-multi-select-trigger" aria-expanded={open} aria-controls="dtco-result-options" onClick={() => setOpen(current => !current)}>{selected.length ? `${selected.length} result${selected.length === 1 ? "" : "s"} selected` : "Select results…"}<span aria-hidden="true">{open ? "▲" : "▼"}</span></button>
        {open ? <div id="dtco-result-options" className="dtco-multi-select-dropdown">{filtered.map(row => <label key={row.id} className="dtco-multi-select-option"><input type="checkbox" name="dtco-result" aria-label={`Select ${row.name} · ${row.candidate} (${row.id})`} checked={selectedIds.includes(row.id)} onChange={() => onSelect(toggleSavedMeasurement(selectedIds, row.id))} /><span><strong>Name: {row.name}</strong><span>Candidate: {row.candidate}</span><span>Source: {resultSource(row.source)} · {resultScope(row.scope)}</span><span>Conditions: {row.conditions}</span><span>Status: {row.status}{row.paired&&pairedStageSummary(row.paired.run)?` · ${pairedStageSummary(row.paired.run)}`:null}</span></span></label>)}{!filtered.length ? <p>No saved results match these filters.</p> : null}</div> : null}
      </div>
    </fieldset>
    {cellMatrix?<DtcoCellMatrixProgress state={cellMatrix} readOnly={candidateReadOnly} onView={onSelect}/>:null}
    {candidatePreparation?<DtcoCandidatePreparation selectedIds={selectedIds} workflows={candidateWorkflows} state={candidatePreparation} readOnly={candidateReadOnly} onViewPair={onViewCandidatePair}/>:null}
    {!selected.length ? <p className="dtco-result-empty" role="status">Select results above to view reports. Completed standard-cell runs include all evaluated candidates, with their timing status.</p> : <>
      <section aria-label="Selected result comparison"><h3>Selected result comparison</h3>
        <p>Different scopes retain their recorded units and evidence. Missing measurements are not computed; failed workflows do not establish qualification.</p>
        <div className="jobs-table-scroll"><table className="jobs-table dtco-detail-table"><thead><tr><th>Measurement / evidence</th>{selected.map(row => <th key={row.id}>{row.name}<small>{row.candidate}</small></th>)}</tr></thead><tbody>
          <tr><th>Source / scope</th>{selected.map(row => <td key={row.id}>{resultSource(row.source)}<small>{resultScope(row.scope)}</small></td>)}</tr>
          <tr><th>Status</th>{selected.map(row => <td key={row.id}>{row.status}{row.paired?<DtcoPairedStageProgress run={row.paired.run} showLog/>:null}{row.goldenPv?.reason ? <small>{row.goldenPv.reason}</small> : null}{row.native?.failure ? <small className="jobs-error">{row.native.failure}</small> : null}{row.native?.origin === "workflow" && onCancelCellWorkflow && ["queued", "running"].includes(row.native.status) ? <button type="button" className="jobs-secondary-button" disabled={!!cancellingCellWorkflowId} onClick={() => onCancelCellWorkflow(row.native!.id.slice("workflow:".length))}>{cancellingCellWorkflowId === row.native.id.slice("workflow:".length) ? "Requesting cancellation…" : "Cancel workflow"}</button> : null}{row.native?.origin === "workflow" && cellWorkflowCancellationError?.id === row.native.id.slice("workflow:".length) ? <small role="alert">{cellWorkflowCancellationError.message}</small> : null}{row.paired?.branch.errorCode ? <small className="jobs-error">{row.paired.branch.errorCode}</small> : null}{row.paired && onCancelPair && ["queued","running"].includes(row.paired.run.status) && row.paired.run.stagedProgress?.state!=="cancel_pending" ? <button type="button" className="jobs-secondary-button" disabled={cancellingPair} onClick={()=>onCancelPair(row.paired!.run.id)}>Cancel paired run</button> : null}</td>)}</tr>
          <tr><th>Conditions / requested settings</th>{selected.map(row => <td key={row.id}>{row.conditions}{row.native ? <small>Generation applied native parameters: {row.native.appliedNativeParameters?.generation.pinAccess||row.native.appliedNativeParameters?.generation.arrangement?'verified sidecars recorded; see details':'unavailable · no application metadata recorded'}. Route application evidence: unavailable.</small> : null}</td>)}</tr>
          <tr><th>Recorded measurements</th>{selected.map(row => <td key={row.id}>{row.sampledLayout ? <SampledMeasurements layout={row.sampledLayout} /> : row.interaction ? <DtcoCellInteractionSummary evidence={row.interaction} /> : row.diagnostic ? <>Six physical signal escapes · dual-deck DRC: 0 / 0 markers · strict LVS: 8 exact port mappings<small>{row.diagnostic.scopeNotice}</small><small>PPA: unavailable · not computed. Flow / library eligibility: false.</small></> : row.saved ? isSelectionResult(row.saved) ? <>STA delay (ns): {row.saved.evaluation.pathDelayNs ?? 'Unavailable'}<br />Liberty area (µm²): {row.saved.evaluation.areaUm2 ?? 'Unavailable'}<br />Power: not characterized</> : <>Delay (ps): {row.saved.metrics.delayPs ?? 'Unavailable'}<br />Power (W): {row.saved.metrics.averagePowerW ?? 'Unavailable'}<br />Area (µm²): {row.saved.metrics.areaUm2 ?? 'Unavailable'}</> : row.paired ? row.paired.branch.result ? <>WNS (ns): {row.paired.branch.result.metrics.wnsNs}<br />Power (W): {row.paired.branch.result.metrics.powerW}<br />Area (µm²): {row.paired.branch.result.metrics.areaUm2}<br />STA estimated maximum frequency (MHz): {row.paired.branch.result.metrics.fmaxMHz}{row.paired.branch.result.operatingMode ? <small>{row.paired.branch.result.operatingMode.notice}</small> : null}{row.paired.branch.result.stagedFinal ? <small>Reproducibility: {row.paired.branch.result.stagedFinal.reproducibility} · Interaction: {row.paired.branch.result.stagedFinal.interaction} · M2 acceptance: {row.paired.branch.result.stagedFinal.m2Acceptance}</small> : null}</> : 'Unavailable · no verified paired native result' : row.goldenPv ? row.goldenPv.available ? <>{row.goldenPv.cells.map(cell => <small key={cell.cellName}>{cell.cellName}: {cell.status} · named ports {cell.namedPortsVerified ? 'verified' : 'unverified'} · pin cross-reference {cell.pinBindingsVerified ? 'verified' : 'unverified'}</small>)}</> : 'Unavailable · immutable regression evidence not verified' : row.native ? <>PPA: {row.native.status === 'succeeded' && row.native.measured?.authoritative && row.native.measured.consistent ? (Object.keys(cellArchitectureMetricLabels) as (keyof typeof cellArchitectureMetricLabels)[]).map(key => `${cellArchitectureMetricLabels[key]}: ${displayCellMetric(row.native!.measured![key])}`).join(' · ') : 'Unavailable · not computed'}<small>Three-golden-cell PV: {row.native.goldenPv?.length ?? 0} of 3 statuses recorded; qualification not established.</small></> : row.scan ? row.scan.detail ? <>{row.scan.detail.runs.length} recorded runs · {row.scan.detail.runs.filter(run => run.status === 'succeeded').length} succeeded<small>Individual measured WNS (ns), power (W), area (µm²) and seeds retained in details.</small></> : 'Loading scan measurements…' : 'See recorded child-job evidence'}</td>)}</tr>
          <tr><th>Paired comparison reports</th>{selected.map(row => <td key={row.id}>{row.sampledLayout ? <SampledComparison layout={row.sampledLayout} /> : row.paired ? row.paired.branch.result?.artifacts.some(a => a.role === 'shared-lock' || a.role === 'comparative-ppa') ? row.paired.branch.result.artifacts.filter(a => a.role === 'shared-lock' || a.role === 'comparative-ppa').map(a => <a key={a.id} href={a.downloadUrl}>{a.role === 'shared-lock' ? 'Download shared input lock' : 'Download paired PPA comparison'}</a>) : 'Unavailable · verified report artifacts have not been retained' : 'Not a paired run'}</td>)}</tr>
          <tr><th>Retained cell characterization / RC extraction</th>{selected.map(row => <td key={row.id}>{row.native?.characterization ? <>{row.native.characterization.metricCount} compared metrics · maximum relative difference {(row.native.characterization.maxRelativeDifference * 100).toFixed(3)}% · threshold {row.native.characterization.relativeDifferenceLimit * 100}%<small>Extracted RC: {row.native.characterization.resistorCount} resistors · {row.native.characterization.capacitorCount} capacitors</small><small>Diagnostic agreement only; qualification remains pending. These are cell measurements, not Ibex PPA.</small></> : 'Unavailable · no verified successful characterization evidence'}</td>)}</tr>
          <tr><th>Actual GDS / native stages</th>{selected.map(row => <td key={row.id}>{row.sampledLayout ? active ? <RetainedGdsThumbnail title={row.name + " · " + row.candidate + " · " + row.status} previewUrl={row.sampledLayout.previewUrl} downloadUrl={row.sampledLayout.downloadUrl} /> : <a href={row.sampledLayout.downloadUrl}>Download {row.status}</a> : row.interaction ? row.interaction.layouts.map(layout=>active?<RetainedGdsThumbnail key={layout.height} title={layout.height+'T inverter'} previewUrl={layout.previewUrl} downloadUrl={layout.downloadUrl}/>:<a key={layout.height} href={layout.downloadUrl}>Download {layout.height}T GDS</a>) : row.diagnostic ? active ? <RetainedGdsThumbnail title={row.name} previewUrl={row.diagnostic.previewUrl} downloadUrl={row.diagnostic.artifacts.find(a => a.role === 'gds')?.downloadUrl} /> : <a href={row.diagnostic.artifacts.find(a => a.role === 'gds')?.downloadUrl}>Download research GDS</a> : row.paired ? <PairedLayout branch={row.paired.branch} active={active} title={row.candidate} /> : row.native ? <>{row.native.gdsArtifactId && active ? <RetainedGdsThumbnail key={row.native.gdsArtifactId} title={row.candidate} artifactId={row.native.gdsArtifactId} /> : row.native.gdsDownloadUrl ? <a href={row.native.gdsDownloadUrl}>Download recorded GDS</a> : 'GDS unavailable'}{row.native.stages?.map(stage => <small key={stage.kind}>{stage.kind}: {stage.status}{stage.errorCode ? ` · ${stage.errorCode}` : ''}</small>)}</> : 'See retained artifacts in details'}</td>)}</tr>
        </tbody></table></div>
      </section>
      <details className="dtco-combined-details"><summary>Detailed comparison · parameters, measurements, layouts and provenance ({selected.length} results)</summary>
        {saved.length ? <>{active ? <DtcoResultLayouts rows={saved} /> : null}<DtcoComparison rows={saved} baselineId={baselineId} onBaselineChange={setBaselineId} /><DtcoResultDetails rows={saved} active={active} /></> : null}
        {selected.flatMap(row => row.goldenPv ? [<DtcoGoldenPvEvidence key={row.id} evidence={row.goldenPv} />] : [])}
        {selected.flatMap(row => row.interaction ? [<DtcoCellInteractionEvidence key={row.id} evidence={row.interaction} />] : [])}
        {selected.flatMap(row => row.diagnostic ? [<DtcoResearchDiagnosticEvidence key={row.id} evidence={row.diagnostic} />] : [])}
        <DtcoPairedIbexResults branches={selected.flatMap(row => row.paired ? [row.paired] : [])} />
        {native.length ? <DtcoCellArchitectureResults rows={native} embedded /> : null}
        {selected.filter(row => row.scan).map(row => <section key={row.id}><h4>{row.name} · {row.candidate}</h4>{onCancelScan && row.scan && ["queued", "running"].includes(row.status) ? <button type="button" className="jobs-secondary-button" disabled={cancellingScan} onClick={() => onCancelScan(row.scan!.id)}>Cancel scan</button> : null}{row.scan?.detail ? <DtcoScanResults runs={row.scan.detail.runs} /> : <p role="status">Scan details pending or unavailable.</p>}</section>)}
        <DtcoPipelineResults entries={selected.flatMap(row => row.pipeline ? [row.pipeline] : [])} active={active} />
      </details>
    </>}

  </div>;
}
