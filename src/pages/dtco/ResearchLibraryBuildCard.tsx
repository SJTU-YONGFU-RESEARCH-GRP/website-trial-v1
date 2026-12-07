import { useEffect, useRef, useState } from 'react';
import { architectureFields } from './cellArchitectureHelpers';
import { validNfetVth0Scale, type AcgCellgenVariables, type AcgWorkflowAttempt } from '../../../shared/contracts/acgCellgen';
import { ApiClientError, apiRequest } from '../../api/client';
import { ResearchTemplateComplianceBanner } from './ResearchTemplateComplianceBanner';

interface ResearchLibraryOptions {
  available: boolean;
  canSubmit?: boolean;
  configurationId?: string;
  supportsVariableRequests?: boolean;
  reason: string | null;
  groups?: { id: string; label: string; coordinates: string[] }[];
  recipe?: { path: string; sha256: string } | null;
  catalog?: { path: string; sha256: string } | null;
  researchNotice?: string;
}
interface PreparationItem {
  master: string;
  progress?: { completed: number; total: number; kind: string; status: string; jobId: string | null; message: string | null } | null;
  actualMaster?: string | null;
  function?: string;
  status: string;
  workflowId?: string | null;
  issue?: string | null;
}
interface PreparationAssembly {
  status?: string;
  eligible?: boolean;
  outputs?: Partial<Record<'liberty' | 'lef' | 'masterList' | 'commonGds', { path: string; sha256: string } | null>> | null;
  manifest?: unknown;
  limitations?: string[];
  dffTimingIssues?: { master: string; message: string }[] | null;
}
interface ResearchLibraryPreparation {
  id: string;
  status: string;
  settled?: boolean;
  issue?: string | null;
  groupId?: string;
  coordinate?: string | null;
  variables?: AcgCellgenVariables;
  items?: PreparationItem[];
  assembly?: PreparationAssembly;
  issues?: unknown[];
}
const stageLabels: Record<string, string> = { generate: 'Layout generation', 'model-variant': 'Model generation', lef: 'LEF generation', pv: 'Physical verification', 'char-bridge': 'Characterization' };
const terminal = new Set(['constructed', 'blocked', 'failed', 'cancelled']);

/**
 * Minimal M02-D demo entry point: trigger a REAL research-library preparation through the
 * task-23 web API and show the platform's real queued/running/final item and assembly state.
 * Preparation only: no qualification, Ibex PPA or scientific acceptance is implied.
 */
export function ResearchLibraryBuildCard({ onSelectWorkflows }: { onSelectWorkflows?(rows: AcgWorkflowAttempt[]): void } = {}): JSX.Element {
  const [options, setOptions] = useState<ResearchLibraryOptions | null>(null);
  const [optionsError, setOptionsError] = useState<string | null>(null);
  const [preferredGroup, setGroupId] = useState('ibex-core-required');
  const [draft, setDraft] = useState<Omit<AcgCellgenVariables, 'vth0Scale'>>({ cell_height_tracks: 9, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: 'fold' });
  const [scale, setScale] = useState('1');
  const [preferredCoordinate, setCoordinate] = useState('h9-v095');
  const [preparation, setPreparation] = useState<ResearchLibraryPreparation | null>(null);
  const [lookupId, setLookupId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const id = preparation?.id;
  const settled = preparation?.settled ?? terminal.has(preparation?.status ?? '');
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    apiRequest<ResearchLibraryOptions>('/acg-cellgen/research-library-options', { signal: controller.signal })
      .then(result => { if (mounted.current) setOptions(result.data); })
      .catch(reason => { if (mounted.current && !controller.signal.aborted) setOptionsError(reason instanceof Error ? reason.message : String(reason)); });
    return () => { mounted.current = false; controller.abort(); };
  }, []);

  useEffect(() => {
    if (!id || settled) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const result = await apiRequest<ResearchLibraryPreparation>(`/acg-cellgen/research-library-preparations/${encodeURIComponent(id)}`, {signal: controller.signal});
        if (controller.signal.aborted) return;
        setError(null);
        setPreparation(previous => previous?.id === id ? { ...previous, ...result.data } : previous);
        if (result.data.settled ?? terminal.has(result.data.status)) { setBusy(false); return; }
      } catch (reason) {
        if (controller.signal.aborted) return;
        setError(reason instanceof Error ? reason.message : String(reason));
      }
      timer = setTimeout(refresh, 5000);
    };
    timer = setTimeout(refresh, 5000);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [id, settled]);

  const groups = options?.groups ?? [];
  const group = groups.find(entry => entry.id === preferredGroup) ?? groups[0];
  const groupId = group?.id ?? '';
  const coordinates = group?.coordinates ?? [];
  const choices = options?.supportsVariableRequests ? [...coordinates, 'custom'] : coordinates;
  const coordinate = choices.includes(preferredCoordinate) ? preferredCoordinate : choices[0] ?? '';
  const custom = coordinate === 'custom';
  const validScale = validNfetVth0Scale(Number(scale));
  const submit = async (): Promise<void> => {
    if (busy || !options?.available || options.canSubmit === false || !groupId || !coordinate || (custom && !validScale)) return;
    setBusy(true); setError(null);
    try {
      const result = await apiRequest<ResearchLibraryPreparation>('/acg-cellgen/research-library-preparations', {
        method: 'POST', body: JSON.stringify(custom ? { groupId, variables: { ...draft, vth0Scale: Number(scale) } } : { groupId, coordinate }),
        headers: options.configurationId ? { 'If-Match': JSON.stringify(options.configurationId) } : undefined,
      });
      if (!mounted.current) return;
      setPreparation({ ...result.data, groupId, coordinate: custom ? result.data.coordinate : coordinate });
      if (result.data.settled ?? terminal.has(result.data.status)) setBusy(false);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : String(reason);
      const issues = reason instanceof ApiClientError ? reason.details?.issues : null;
      const cells = Array.isArray(issues) ? issues.flatMap(issue =>
        issue && typeof issue === 'object' && 'master' in issue && 'message' in issue
          ? [String(issue.master) + ': ' + String(issue.message)] : []) : [];
      setError([message, ...cells].join(' · '));
      setBusy(false);
    }
  };

  const openPreparation = async (): Promise<void> => {
    if (busy || !lookupId.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const result = await apiRequest<ResearchLibraryPreparation>(`/acg-cellgen/research-library-preparations/${encodeURIComponent(lookupId.trim())}`);
      if (mounted.current) setPreparation(result.data);
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  const items = preparation?.items ?? [];
  const assembly = preparation?.assembly;

  const workflowIds = items.flatMap(item => item.status === 'complete' && item.workflowId ? [item.workflowId] : []);
  const canSelect = preparation?.status === 'constructed' && assembly?.status === 'constructed' &&
    items.length > 0 && new Set(workflowIds).size === items.length;
  const selectLibrary = async () => {
    if (!canSelect || !onSelectWorkflows || busy) return;
    setBusy(true);
    setError(null);
    try {
      const rows = await Promise.all(workflowIds.map(async id => {
        const response = await apiRequest<AcgWorkflowAttempt>(`/acg-cellgen/workflows/${encodeURIComponent(id)}`);
        if (response.data.id !== id) throw new Error('The returned workflow does not match the preparation.');
        return response.data;
      }));
      if (mounted.current) onSelectWorkflows(rows);
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  return <section className="jobs-card" id="research-library-build" aria-labelledby="research-library-build-title" data-testid="research-library-build-card">
    <div className="jobs-card__heading"><div><h2 id="research-library-build-title">Build research library (research group + coordinate)</h2>
      <p>Trigger a real research-library preparation through the platform worker. Preparation only: not qualification, Ibex PPA, DOE or scientific acceptance.</p></div></div>
    <ResearchTemplateComplianceBanner />
    {!options && !optionsError ? <p role="status">Loading research-library options…</p> : null}
    {optionsError ? <p className="jobs-notice jobs-notice--error" role="alert">{optionsError}</p> : null}
    {options && !options.available ? <p className="jobs-notice jobs-notice--warning" role="status">Unavailable: {options.reason ?? 'The research library recipe or catalog is not configured.'}</p> : null}
    {options?.available ? <>
      <div className="dtco-grid">
        <label>Research group<select aria-label="Research group" value={groupId} onChange={event => setGroupId(event.target.value)}>
          {groups.map(group => <option key={group.id} value={group.id}>{group.label}</option>)}
        </select></label>
        <label>Coordinate<select aria-label="Coordinate" value={coordinate} onChange={event => setCoordinate(event.target.value)}>
          {coordinates.map(value => <option key={value} value={value}>{value}</option>)}
          {options.supportsVariableRequests && <option value="custom">Custom parameters</option>}
        </select></label>
        {custom && <>{architectureFields.map(field => <label key={field.key}>{field.label}
          <select value={draft[field.key]} onChange={event => {
            const value = field.values.find(option => String(option) === event.target.value);
            if (value !== undefined) setDraft(previous => ({ ...previous, [field.key]: value }));
          }}>{field.values.map(value => <option key={value} value={value}>{value}</option>)}</select>
        </label>)}
          <label>NMOS nominal vth0 scale<input type="number" min="0.95" max="1.05" step="any" value={scale} onChange={event => setScale(event.target.value)} /></label>
        </>}
      </div>
      {options.canSubmit === false && <p className="jobs-notice jobs-notice--warning" role="status">Building a research library requires ACG and DTCO access and an account configured for experimental runs.</p>}
      <button className="jobs-secondary-button" type="button" onClick={() => void submit()} disabled={busy || options.canSubmit === false || !groupId || !coordinate || (custom && !validScale)}>
        Build research library
      </button>
      <form onSubmit={event => { event.preventDefault(); void openPreparation(); }}>
        <label>Preparation ID<input value={lookupId} onChange={event => setLookupId(event.target.value)} /></label>
        <button className="jobs-secondary-button" type="submit" disabled={busy || !lookupId.trim()}>Open preparation</button>
      </form>
      {error ? <p className="jobs-notice jobs-notice--error" role="alert">{error}</p> : null}
      {preparation ? <div data-testid="research-library-build-status">
        <p><strong>Preparation {preparation.id}</strong> · status <code>{preparation.status}</code>{preparation.groupId && <> · group {preparation.groupId}</>}{preparation.coordinate && <> · coordinate {preparation.coordinate}</>}</p>
        {preparation.issue && <p className="jobs-notice jobs-notice--warning" role="status">{preparation.issue}</p>}
        {preparation.variables && <p>{preparation.variables.cell_height_tracks}T · NMOS scale {preparation.variables.vth0Scale} · {preparation.variables.tx_arrangement} · pin access {preparation.variables.pin_access_count} · phase {preparation.variables.pin_offset_phase}</p>}
        {items.length ? <div className="jobs-table-scroll"><table className="jobs-table"><thead><tr><th>Master</th><th>Function</th><th>Status</th><th>Stage</th><th>Workflow</th><th>Issue</th></tr></thead>
          <tbody>{items.map(item => <tr key={item.master}>
            <td>{item.actualMaster ?? item.master}</td><td>{item.function ?? ''}</td><td>{item.status}</td>
            <td>{item.progress && <>
              {item.progress.completed}/{item.progress.total} · {stageLabels[item.progress.kind] ?? item.progress.kind} · {item.progress.status}
              {item.progress.jobId && <> · <a className="jobs-link" href={`/jobs/${encodeURIComponent(item.progress.jobId)}`} target="_blank" rel="noreferrer">View job</a></>}
            </>}</td><td>{item.workflowId && <code>{item.workflowId}</code>}</td><td>{[...new Set([item.progress?.message, item.issue].filter(Boolean))].join(' · ')}</td>
          </tr>)}</tbody></table></div> : <p className="hint">No requirement items reported yet.</p>}
        <p>Assembly: <code>{assembly?.status ?? 'pending'}</code>{assembly?.eligible === undefined ? null : <> · eligible: {String(assembly.eligible)}</>}
        </p>
        {canSelect && onSelectWorkflows && <button type="button" className="jobs-secondary-button" disabled={busy} onClick={() => void selectLibrary()}>
          Select library workflows for qualification
        </button>}
        {assembly?.outputs && <details>
          <summary>Library files</summary>
          <dl>{Object.entries({liberty:'Liberty timing library',lef:'LEF abstract layout',masterList:'Master list',commonGds:'GDS layout'} as const).map(([role,label]) => {
            const file = assembly.outputs?.[role as keyof NonNullable<PreparationAssembly['outputs']>];
            return file && <div key={role}><dt>{label}</dt><dd><code>{file.path}</code><br />SHA-256 <code>{file.sha256}</code></dd></div>;
          })}</dl>
        </details>}
        {assembly?.dffTimingIssues?.length ? <div className="jobs-notice jobs-notice--warning" role="status">
          <strong>Flip-flop timing issues</strong>
          <ul>{assembly.dffTimingIssues.map(issue => <li key={issue.master + issue.message}>{issue.master}: {issue.message}</li>)}</ul>
        </div> : null}
        {settled ? null : <p className="hint">Polling the real platform state every 5 s…</p>}
      </div> : null}
    </> : null}
    <p className="hint">Entry: this card POSTs the platform research-library-preparation API; all displayed states are read from the platform database. A constructed preparation is evidence of assembly only, not of qualification or PPA.</p>
  </section>;
}
