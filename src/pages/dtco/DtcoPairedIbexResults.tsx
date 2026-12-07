import type { AcgPairedReadRun, AcgPairedReadBranch } from '../../../shared/contracts/acgPairedIbex';

type Selected = { run: AcgPairedReadRun; branch: AcgPairedReadBranch };

/** Official SKY130 HD TT liberty used by the official reference branch (documented frozen identity). */
export const OFFICIAL_HD_TT_LIBERTY_SHA256 = 'ec0e1067a35c8bf20b11e58d1e8ac53326067e4dac84a125cc1b917a3518d0d9';

/** Only selected, individually verified branches from the same immutable pair are comparable. */
export function pairedRadarEligible(rows: Selected[]): boolean {
  if (rows.length !== 2 || rows[0].run.id !== rows[1].run.id ||
      rows[0].run.planSha256 !== rows[1].run.planSha256 || rows[0].branch.kind === rows[1].branch.kind) return false;
  const [first, second] = rows.map(({ branch }) => branch.result);
  if (!first || !second || first.provenance.sdcSha256 !== second.provenance.sdcSha256 ||
      first.provenance.commonGdsSha256 !== second.provenance.commonGdsSha256 ||
      first.timing.clockName !== second.timing.clockName ||
      first.sharedLock?.commonSha256 !== second.sharedLock?.commonSha256 ||
      first.stagedFinal?.commonLockSha256 !== second.stagedFinal?.commonLockSha256 ||
      first.operatingMode?.activityPolicySha256 !== second.operatingMode?.activityPolicySha256 ||
      first.operatingMode?.activityModel !== second.operatingMode?.activityModel) return false;
  return rows.every(({ run, branch }) => {
    const result = branch.result;
    const metrics = result?.metrics;
    return branch.status === 'succeeded' && !!result && result.provenance.planSha256 === run.planSha256 && !!metrics &&
      result.artifacts.some(artifact => artifact.role === 'gds' && artifact.sizeBytes > 0) &&
      (!result.stagedFinal || result.stagedFinal.commonLockSha256 === result.sharedLock?.commonSha256) &&
      Number.isFinite(metrics.powerW) && metrics.powerW >= 0 && Number.isFinite(metrics.areaUm2) && metrics.areaUm2 > 0 &&
      Number.isFinite(metrics.fmaxMHz) && metrics.fmaxMHz > 0;
  });
}

/** Both branches bind the same official library: a control pair, not a research-library comparison. */
export function pairedControlLibrary(rows: Selected[]): boolean {
  if (rows.length !== 2) return false;
  const shas = rows.map(({ branch }) => branch.result?.provenance.libertySha256).filter((value): value is string => typeof value === 'string');
  return shas.length === 2 && shas[0] === shas[1] && shas[0] === OFFICIAL_HD_TT_LIBERTY_SHA256;
}

const fields = [
  ['WNS (ns)', 'wnsNs'], ['TNS (ns)', 'tnsNs'], ['Power (W)', 'powerW'],
  ['Area (µm²)', 'areaUm2'], ['IR drop (V)', 'irDropV'],
  ['STA minimum clock period (ns)', 'minimumClockPeriodNs'],
  ['STA estimated maximum frequency (MHz)', 'fmaxMHz'],
] as const;

export function DtcoPairedIbexResults({ branches }: { branches: Selected[] }): JSX.Element | null {
  if (!branches.length) return null;
  const groups = new Map<string, Selected[]>();
  for (const selected of branches) {
    const group = groups.get(selected.run.id);
    if (group) group.push(selected);
    else groups.set(selected.run.id, [selected]);
  }
  const sourceOf = ({ branch }: Selected): { source: string; alignment: string } => {
    const liberty = branch.result?.provenance.libertySha256;
    if (!liberty) return { source: 'Unavailable', alignment: 'Unavailable' };
    const official = liberty === OFFICIAL_HD_TT_LIBERTY_SHA256;
    return official
      ? { source: 'Official sky130_fd_sc_hd (official PDK library)', alignment: 'Aligned with the official sky130_fd_sc_hd library' }
      : { source: 'Selected Liberty library', alignment: 'See frozen library and LEF identities below' };
  };
  function relativeChange(selected: Selected, key: typeof fields[number][1]): string | null {
    const group = groups.get(selected.run.id)!;
    const reference = pairedRadarEligible(group)
      ? group.find(row => row.branch.kind === 'reference')?.branch.result
      : null;
    if (!reference || selected.branch.kind !== 'treatment' || !selected.branch.result ||
        (key !== 'powerW' && key !== 'areaUm2' && key !== 'fmaxMHz')) return null;
    const baseline = reference.metrics[key];
    if (baseline === 0) return 'Relative change unavailable (zero reference)';
    const change = (selected.branch.result.metrics[key] - baseline) / baseline;
    if (!Number.isFinite(change)) return null;
    return new Intl.NumberFormat('en', {style: 'percent', maximumFractionDigits: 2,
      signDisplay: 'exceptZero'}).format(change) + ' vs reference';
  }
  return <section aria-label="Dual-library KPI comparison and side-by-side PPA radar">
    <h4>Dual-library KPI comparison (side-by-side)</h4>
    <p>Static timing frequency is an estimate. All values are retained native results; unavailable branches are not inferred.</p>
    <div className="jobs-table-scroll"><table className="jobs-table">
      <thead><tr><th>Measurement / evidence</th>{branches.map((selected) => <th key={`${selected.run.id}:${selected.branch.kind}`}>{selected.run.id} · {selected.branch.kind}</th>)}</tr></thead>
      <tbody>
        <tr><th>Library source</th>{branches.map(selected => <td key={`${selected.run.id}:${selected.branch.kind}:source`}>{sourceOf(selected).source}</td>)}</tr>
        <tr><th>Library / PDK alignment</th>{branches.map(selected => <td key={`${selected.run.id}:${selected.branch.kind}:alignment`}>{sourceOf(selected).alignment}</td>)}</tr>
        {fields.map(([label, key]) => <tr key={key}><th>{label}</th>{branches.map(selected =>
          <td key={`${selected.run.id}:${selected.branch.kind}`}>{selected.branch.result ? selected.branch.result.metrics[key] : 'Unavailable'}<small>{relativeChange(selected, key)}</small></td>)}</tr>)}
        <tr><th>Timing method / source</th>{branches.map(selected => <td key={`${selected.run.id}:${selected.branch.kind}`}>
          {selected.branch.result ? <>{selected.branch.result.timing.method} · {selected.branch.result.timing.clockName}
            {selected.branch.result.artifacts.filter(artifact => artifact.role === 'sta' &&
              artifact.sha256 === selected.branch.result?.timing.artifactSha256).map(artifact =>
                <small key={artifact.id}><a href={artifact.downloadUrl}>Download source timing report</a></small>)}
            <small>STA SHA-256 {selected.branch.result.timing.artifactSha256}</small></> : 'Unavailable'}
        </td>)}</tr>
        <tr><th>Operating assumptions</th>{branches.map(selected => <td key={`${selected.run.id}:${selected.branch.kind}`}>
          {selected.branch.result?.operatingMode ? <>{selected.branch.result.operatingMode.notice}<small>{selected.branch.result.operatingMode.activityModel} · policy SHA-256 {selected.branch.result.operatingMode.activityPolicySha256}</small></> : selected.branch.result ? 'Historical declared activity; see retained artifacts' : 'Unavailable'}
        </td>)}</tr>
        <tr><th>Final staged evidence</th>{branches.map(selected => <td key={`${selected.run.id}:${selected.branch.kind}`}>{selected.branch.result?.stagedFinal ? <>Verified final artifacts · reproducibility: {selected.branch.result.stagedFinal.reproducibility} · interaction: {selected.branch.result.stagedFinal.interaction}<small>Current-run common input lock: {selected.branch.result.stagedFinal.commonLockSha256}</small>{selected.branch.result.stagedFinal.budgetEstimate ? <small>Separate fixed-clock budget estimate (MHz): {selected.branch.result.stagedFinal.budgetEstimate.estimatedFmaxMHz}. This is not the minimum-period measurement above.</small>:null}</> : 'Not a staged final result'}</td>)}</tr>
        <tr><th>Frozen inputs</th>{branches.map(selected => <td key={`${selected.run.id}:${selected.branch.kind}`}>
          {selected.branch.result ? Object.entries(selected.branch.result.provenance).map(([name, hash]) => <small key={name}>{name}: {hash}</small>) : 'Unavailable'}
        </td>)}</tr>
        <tr><th>Native artifacts</th>{branches.map(selected => <td key={`${selected.run.id}:${selected.branch.kind}`}>
          {selected.branch.result ? selected.branch.result.artifacts.map(artifact => <small key={artifact.id}><a href={artifact.downloadUrl}>Download {artifact.role}</a> · SHA-256 {artifact.sha256}</small>) : 'Unavailable'}
        </td>)}</tr>
      </tbody>
    </table></div>
    {Array.from(groups, ([id, group]) => (
      <PairedRadar key={id} branches={group} showRunId={groups.size > 1} />
    ))}
  </section>;
}

function PairedRadar({branches, showRunId}: {branches: Selected[]; showRunId: boolean}): JSX.Element {
  const eligible = pairedRadarEligible(branches);
  const controlPair = eligible && pairedControlLibrary(branches);
  const differentLibraries = eligible && branches[0].branch.result!.provenance.libertySha256 !== branches[1].branch.result!.provenance.libertySha256;
  const values = eligible ? branches.map(({ branch }) => {
    const metrics = branch.result!.metrics;
    return [metrics.powerW, metrics.areaUm2, metrics.fmaxMHz];
  }) : [];
  const maxima = eligible ? [0, 1, 2].map(i => Math.max(...values.map(value => value[i]))) : [];
  const point = (axis: number, ratio: number): [number, number] => {
    const angle = -Math.PI / 2 + axis * 2 * Math.PI / 3;
    return [150 + 100 * ratio * Math.cos(angle), 140 + 100 * ratio * Math.sin(angle)];
  };
  const coordinates = (value: number[]) => value.map((number, axis) => point(axis, maxima[axis] ? number / maxima[axis] : 0).join(',')).join(' ');
  const guide = [0, 1, 2].map(axis => point(axis, 1).join(',')).join(' ');

  return <section>
    <h4>Dual-library PPA radar (side-by-side, shared scale){showRunId && ` · ${branches[0].run.id}`}</h4>
    {controlPair ? <p className="jobs-notice jobs-notice--warning" role="note"><strong>Official-vs-official control pair (mechanism demonstration).</strong> Both branches use the official sky130_fd_sc_hd TT timing library. The table shows their measured values.</p>
      : eligible ? <p className="jobs-notice" role="note">{differentLibraries ? 'The selected branches use different timing libraries.' : 'Both branches use the same timing library.'}</p> : null}

    {eligible ? <div style={{ display: 'flex', flexWrap: 'wrap', gap: 16 }}>
      {values.map((value, index) => {
        const selected = branches[index];
        const kind = selected.branch.kind === 'reference' ? 'Reference' : 'Treatment';
        const label = selected.branch.result!.provenance.libertySha256 === OFFICIAL_HD_TT_LIBERTY_SHA256 ? kind + ' (official)' : kind;
        const color = index ? 'var(--muted)' : 'var(--accent)';
        return <figure key={branches[index].branch.kind} className="dtco-plot" style={{ flex: '1 1 260px', minWidth: 0, margin: 0 }}>
          <figcaption>{label} · PPA radar</figcaption>
          <svg viewBox="0 0 300 300" role="img" aria-label={`Same-plan paired Ibex PPA radar: ${label}`}
            style={{ display: 'block', width: '100%', maxWidth: 440, margin: '0 auto' }}>
            <polygon points={guide} fill="none" stroke="currentColor" opacity=".4" />
            {[0, 1, 2].map(axis => { const [x, y] = point(axis, 1); return <line key={axis} x1="150" y1="140" x2={x} y2={y} stroke="currentColor" opacity=".4" />; })}
            <text x="150" y="17" textAnchor="middle">Power (W)</text>
            <text x="290" y="235" textAnchor="end">Area (µm²)</text>
            <text x="10" y="235">Fmax (MHz)</text>
            <polygon points={coordinates(value)} fill={color} fillOpacity=".2" stroke={color} strokeWidth="2">
              <title>{`${label}: ${value.join(', ')}`}</title>
            </polygon>
          </svg>
        </figure>;
      })}
      <p className="hint" style={{ flexBasis: '100%' }}>Both charts use the same scale: each axis is divided by the larger measured value across the pair. Power and area: lower is better. Frequency: higher is better.</p>
    </div> : <p className="jobs-notice jobs-notice--warning">PPA radar unavailable: both branches need verified results from the same plan, matching physical inputs, activity assumptions and clock, and a retained final GDS on each side.</p>}
  </section>;
}
