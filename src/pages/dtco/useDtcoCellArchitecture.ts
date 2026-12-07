import {useDtcoCellMatrix} from './useDtcoCellMatrix';
import {validExperimentalOptions,experimentalDraft,type ExperimentalCell} from './experimentalCellOptions';
import {useDtcoCandidatePreparation} from './useDtcoCandidatePreparation';
import { requestCellWorkflowCancellation } from './cellWorkflowCancellation';
import {readOptionalCellInteractions} from './cellInteractionRequests';
import { CellArchitectureOwnerFence, pollCellWorkflows } from './cellArchitectureRequests';
import { ApiClientError } from "../../api/client";
import { ExperimentalSubmission } from './experimentalSubmission';
import { useEffect, useMemo, useRef, useState } from "react";
import type { AcgCellgenAttempt, AcgCellgenOptions, AcgWorkflowAttempt } from "../../../shared/contracts/acgCellgen";
import { readSampledLayouts, readFixedLayouts } from "../../api/cellArchitecture";
import type {DtcoSampledLayout} from '../../../shared/contracts/dtcoSampledLayout';
import { readCellArchitectureAttempts, readCellArchitectureOptions, readCellArchitectureWorkflows, cancelCellArchitectureWorkflow, readGoldenPvRegression, readExperimentalCellOptions, submitExperimentalCellWorkflow, readPairedIbexRuns, readResearchDiagnostics } from "../../api/cellArchitecture";
import { ACG_CELLGEN_VARIABLES } from "../../../shared/contracts/acgCellgen";
import type { CellArchitectureCapabilities, CellArchitectureResult } from "./cellArchitectureHelpers";

export function cellArchitectureCapabilities(options: AcgCellgenOptions | null): CellArchitectureCapabilities {
  return Object.fromEntries(ACG_CELLGEN_VARIABLES.map(key => [key, { available: Boolean(options?.available) && options?.controls[key] === "supported", reason: options?.reason ?? "Native capabilities have not been loaded." }])) as CellArchitectureCapabilities;
}
export function cellArchitectureAttemptRows(attempts: readonly AcgCellgenAttempt[]): CellArchitectureResult[] {
  return attempts.map(attempt => ({
    id: attempt.id, origin: "registry", label: `${attempt.cellName} · ${attempt.profile} · registry`, status: attempt.status, variables: attempt.variables,
    failure: attempt.status === "rejected" ? `${attempt.code}: ${attempt.diagnosis.issueCount} recorded issues; ${attempt.diagnosis.mismatches.length} characterization mismatches across ${attempt.diagnosis.metricCount} metrics.` : undefined,
  }));
}
export function cellArchitectureWorkflowRows(workflows: readonly AcgWorkflowAttempt[]): CellArchitectureResult[] {
  return workflows.map(workflow => {
    const failed = workflow.stages.filter(stage => stage.status === "failed" || stage.errorCode);
    const stages = workflow.stages.map(stage => ({ ...stage, artifacts: stage.artifacts.map(artifact => ({ ...artifact, downloadUrl: `/api/artifacts/${encodeURIComponent(artifact.id)}/download` })) }));
    const gds = stages.filter(stage => stage.kind === "generate" && stage.status === "succeeded").flatMap(stage => stage.artifacts).find(artifact => artifact.role === "gds");
    return { id: `workflow:${workflow.id}`, origin: "workflow", label: `${workflow.cellName} · ${workflow.profile} · workflow`, status: workflow.status, variables: workflow.variables, stages, characterization: workflow.characterization, appliedNativeParameters:workflow.appliedNativeParameters,
      failure: failed.length ? failed.map(stage => `${stage.kind}: ${stage.status}${stage.errorCode ? ` · ${stage.errorCode}` : ""}`).join("; ") : undefined,
      gdsArtifactId: gds?.id, gdsDownloadUrl: gds?.downloadUrl };
  });
}
export const pairedHistoryUnavailable = 'Paired history is unavailable. Refresh Results to retry.';
/** The same boundary validates initial reads and polling before replacing any retained rows. */
export async function readPairedHistory(signal: AbortSignal): Promise<import('../../../shared/contracts/acgPairedIbex').AcgPairedReadRun[]> {
  const result = await readPairedIbexRuns(signal);
  if (!Array.isArray(result.data)) throw new Error(pairedHistoryUnavailable);
  return result.data;
}
/** A transient failure keeps the last owner-scoped rows visible and reports stale history. */
export async function refreshPairedHistory(signal: AbortSignal, current: () => boolean, accept: (rows: import('../../../shared/contracts/acgPairedIbex').AcgPairedReadRun[]) => void, report: (error: string | null) => void): Promise<void> {
  try {
    const rows = await readPairedHistory(signal);
    if (signal.aborted || !current()) return;
    accept(rows); report(null);
  } catch {
    if (!signal.aborted && current()) report(pairedHistoryUnavailable);
  }
}
export async function refreshLayoutCatalog(
  read: (signal: AbortSignal) => Promise<{ data: DtcoSampledLayout[] }>,
  signal: AbortSignal,
  current: () => boolean,
  accept: (rows: DtcoSampledLayout[]) => void,
  report: (message: string | null) => void,
): Promise<void> {
  try {
    const { data } = await read(signal);
    if (!Array.isArray(data)) throw new Error('Expected a list of chip layouts.');
    if (signal.aborted || !current()) return;
    accept(data);
    report(null);
  } catch (error) {
    if (signal.aborted || !current()) return;
    accept([]);
    report(error instanceof Error ? error.message : String(error));
  }
}

export function useDtcoCellArchitecture(ownerId?: string) {
  const ownerFence = useRef(new CellArchitectureOwnerFence(ownerId));
  const ownerGeneration = ownerFence.current.select(ownerId);
  const [dataOwner, setDataOwner] = useState(ownerId);
  const currentOwner = () => ownerFence.current.current(ownerGeneration);
  const [experimentalOptions, setExperimentalOptions] = useState<import('../../../shared/contracts/acgCellgen').AcgExperimentalOptions | null>(null);
  const [experimentalError, setExperimentalError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [cancellingWorkflowId, setCancellingWorkflowId] = useState<string | null>(null);
  const [cancellationError, setCancellationError] = useState<{id: string; message: string} | null>(null);
  const cancelActive = useRef<number | null>(null);
  const [submissionError, setSubmissionError] = useState<string | null>(null);
  const busyRef = useRef<number | null>(null);
  const catalogSha256 = experimentalOptions?.catalogSha256;
  const submission = useMemo(() => {
    let storage: Storage | undefined;
    try { storage = typeof sessionStorage === 'undefined' ? undefined : sessionStorage; } catch { /* Use memory when storage is blocked. */ }
    return new ExperimentalSubmission(ownerId ?? 'unauthenticated', async request => (await submitExperimentalCellWorkflow(request, catalogSha256)).data, storage, catalogSha256);
  }, [ownerId, catalogSha256]);
  const [goldenPv, setGoldenPv] = useState<import('../../../shared/contracts/acgGoldenPv').AcgGoldenPvView>({ available: false, reason: 'Checker regression evidence has not been verified.', scope: 'checker-regression-official-controls', eligibleForCandidateQualification: false, cells: [] });
  const [options, setOptions] = useState<AcgCellgenOptions | null>(null);
  const [attempts, setAttempts] = useState<AcgCellgenAttempt[]>([]);
  const [fixedLayouts, setFixedLayouts] = useState<DtcoSampledLayout[]>([]);
  const [sampledLayouts, setSampledLayouts] = useState<DtcoSampledLayout[]>([]);
  const [fixedLayoutError, setFixedLayoutError] = useState<string | null>(null);
  const [sampledLayoutError, setSampledLayoutError] = useState<string | null>(null);
  const [researchDiagnostics, setResearchDiagnostics] = useState<import('../../../shared/contracts/acgResearchDiagnostic').AcgResearchDiagnostic[]>([]);
  const [cellInteractions, setCellInteractions] = useState<import('../../../shared/contracts/acgCellInteraction').AcgCellInteraction[]>([]);
  const [pairedReadError, setPairedReadError] = useState<string | null>(null);
  const [pairedRuns, setPairedRuns] = useState<import('../../../shared/contracts/acgPairedIbex').AcgPairedReadRun[]>([]);
  const [workflows, setWorkflows] = useState<AcgWorkflowAttempt[]>([]);
  const [workflowError, setWorkflowError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const candidatePreparation = useDtcoCandidatePreparation(ownerId, revision);
  const cellMatrix = useDtcoCellMatrix(ownerId, revision, () => { void refreshPairedHistory(new AbortController().signal, currentOwner, setPairedRuns, setPairedReadError); void readCellArchitectureWorkflows().then(result => { if(currentOwner()){setWorkflows(result.data);setWorkflowError(null);} }).catch(reason => { if(currentOwner())setWorkflowError(reason instanceof Error?reason.message:String(reason)); }); });
  useEffect(() => {
    setDataOwner(ownerId); setFixedLayoutError(null); setSampledLayoutError(null); setFixedLayouts([]); setSampledLayouts([]); setCellInteractions([]); setResearchDiagnostics([]); setPairedRuns([]); setWorkflows([]); setAttempts([]); setOptions(null); setExperimentalOptions(null);
    setCancellingWorkflowId(null); setCancellationError(null); setPairedReadError(null); setExperimentalError(null); setSubmissionError(null); setWorkflowError(null); setError(null); setReadError(null); setSubmitting(false);
    setGoldenPv({ available: false, reason: 'Checker regression evidence has not been verified.', scope: 'checker-regression-official-controls', eligibleForCandidateQualification: false, cells: [] });
  }, [ownerId]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    const request = async () => {
      await Promise.allSettled([
        readOptionalCellInteractions(controller.signal,currentOwner,setCellInteractions),
        refreshLayoutCatalog(readSampledLayouts, controller.signal, currentOwner, setSampledLayouts, setSampledLayoutError),
        refreshLayoutCatalog(readFixedLayouts, controller.signal, currentOwner, setFixedLayouts, setFixedLayoutError),
        readResearchDiagnostics(controller.signal).then(result => { if (!controller.signal.aborted && currentOwner()) setResearchDiagnostics(result.data.entries); }).catch(() => { if (!controller.signal.aborted && currentOwner()) setResearchDiagnostics([]); }),
        readExperimentalCellOptions(controller.signal).then(result => { const x = result.data; if (!validExperimentalOptions(x)) throw new Error('Experimental catalog response is unavailable.'); if (!controller.signal.aborted && currentOwner()) { setExperimentalOptions(result.data); setExperimentalError(null); } }).catch(reason => { if (!controller.signal.aborted && currentOwner()) { setExperimentalOptions(null); setExperimentalError(reason instanceof Error ? reason.message : String(reason)); } }),
        readGoldenPvRegression(controller.signal).then(result => {
          if (controller.signal.aborted || !currentOwner()) return;
          if (!result.data || typeof result.data.available !== 'boolean' || !Array.isArray(result.data.cells)) throw new Error('Checker regression response is unavailable.');
          setGoldenPv(result.data);
        }).catch(reason => { if (!controller.signal.aborted && currentOwner()) setGoldenPv({ available: false, reason: reason instanceof Error ? reason.message : String(reason), scope: 'checker-regression-official-controls', eligibleForCandidateQualification: false, cells: [] }); }),
        refreshPairedHistory(controller.signal, currentOwner, setPairedRuns, setPairedReadError),
        readCellArchitectureWorkflows(controller.signal).then(result => { if (!controller.signal.aborted && currentOwner()) { setWorkflows(result.data); setWorkflowError(null); } }).catch(reason => { if (!controller.signal.aborted && currentOwner()) setWorkflowError(reason instanceof Error ? reason.message : String(reason)); }),
        readCellArchitectureOptions(controller.signal).then(result => { if (!controller.signal.aborted && currentOwner()) { setOptions(result.data); setError(null); } }).catch(reason => { if (!controller.signal.aborted && currentOwner()) { setOptions(null); setError(reason instanceof Error ? reason.message : String(reason)); } }),
        readCellArchitectureAttempts(controller.signal).then(result => { if (!controller.signal.aborted && currentOwner()) { setAttempts(result.data); setReadError(null); } }).catch(reason => { if (!controller.signal.aborted && currentOwner()) setReadError(reason instanceof Error ? reason.message : String(reason)); }),
      ]);
      if (!controller.signal.aborted && currentOwner()) setLoading(false);
    };
    void Promise.resolve().then(() => { if (!controller.signal.aborted && currentOwner()) return request(); });
    return () => controller.abort();
  }, [revision, ownerId]);
  const hasActiveWorkflow = dataOwner === ownerId && workflows.some(row => row.status === 'queued' || row.status === 'running');
  useEffect(() => {
    if (!hasActiveWorkflow) return;
    return pollCellWorkflows({
      read: async signal => (await readCellArchitectureWorkflows(signal)).data,
      accept: rows => { setWorkflows(rows); setWorkflowError(null); },
      reject: reason => setWorkflowError(reason instanceof Error ? reason.message : String(reason)),
      active: rows => rows.some(row => row.status === 'queued' || row.status === 'running'),
      current: currentOwner,
    });
  }, [hasActiveWorkflow, ownerId]);
  const hasActivePair = dataOwner === ownerId && pairedRuns.some(row => row.status === 'queued' || row.status === 'running');
  useEffect(() => {
    if (!hasActivePair) return;
    return pollCellWorkflows({
      read: readPairedHistory,
      accept: rows => { setPairedRuns(rows); setPairedReadError(null); },
      reject: () => setPairedReadError(pairedHistoryUnavailable),
      active: rows => rows.some(row => row.status === 'queued' || row.status === 'running'),
      current: currentOwner,
    });
  }, [hasActivePair, ownerId]);
  const submit = async (variables: import('../../../shared/contracts/acgCellgen').AcgCellgenVariables, cellName:ExperimentalCell='sky130_inverter'): Promise<string | null> => {
    const draft=experimentalDraft(experimentalOptions,cellName,variables);
    if (busyRef.current === ownerGeneration || !ownerId || !currentOwner() || !draft) return null;
    busyRef.current = ownerGeneration; setSubmitting(true); setSubmissionError(null);
    try {
      const result = await submission.submit(draft);
      if (!currentOwner()) return null;
      try { const history = await readCellArchitectureWorkflows(); if (!currentOwner()) return null; setWorkflows(history.data); setWorkflowError(null); }
      catch (reason) { if (!currentOwner()) return null; setWorkflowError(`Submission recorded; refresh Results to reload its status. ${reason instanceof Error ? reason.message : String(reason)}`); }
      return result.id;
    } catch (reason) {
      if (!currentOwner()) return null;
      if (reason instanceof ApiClientError && reason.code === 'CATALOG_CHANGED') {
        setExperimentalOptions(null);
        try {
          const refreshed = (await readExperimentalCellOptions()).data;
          if (!currentOwner()) return null;
          if (!validExperimentalOptions(refreshed)) throw new Error('Experimental catalog response is unavailable.');
          setExperimentalOptions(refreshed);
          setExperimentalError(null);
          setSubmissionError('The catalog changed. Review the refreshed settings before submitting again.');
        } catch (refreshError) {
          if (currentOwner()) setExperimentalError(refreshError instanceof Error ? refreshError.message : String(refreshError));
        }
      } else {
        setSubmissionError(reason instanceof Error ? reason.message : String(reason));
      }
      return null;
    }
    finally { if (currentOwner()) { busyRef.current = null; setSubmitting(false); } }
  };
  const cancelWorkflow = async (id: string): Promise<void> => {
    if (!ownerId || dataOwner !== ownerId || !currentOwner() || cancelActive.current === ownerGeneration || !workflows.some(row => row.id === id && ['queued', 'running'].includes(row.status))) return;
    cancelActive.current = ownerGeneration; setCancellingWorkflowId(id); setCancellationError(null);
    try {
      await requestCellWorkflowCancellation({ id, current: currentOwner, cancel: cancelCellArchitectureWorkflow, read: readCellArchitectureWorkflows,
        accept: rows => { setWorkflows(rows); setWorkflowError(null); }, report: message => setCancellationError(message ? {id, message} : null) });
    } finally {
      if (cancelActive.current === ownerGeneration) cancelActive.current = null;
      if (currentOwner()) setCancellingWorkflowId(null);
    }
  };
  if (dataOwner !== ownerId) return { cellMatrix, candidatePreparation, cancelWorkflow, cancellingWorkflowId: null, cancellationError: null, experimentalOptions: null, experimentalError: null, submitting: false, submissionError: null, submit, goldenPv: { available: false as const, reason: 'Loading owner-scoped evidence.', scope: 'checker-regression-official-controls' as const, eligibleForCandidateQualification: false as const, cells: [] }, options: null, attempts: [], workflows: [], pairedRuns: [], pairedReadError: null, fixedLayoutError: null, sampledLayoutError: null, sampledLayouts: [], researchDiagnostics: [], cellInteractions: [], loading: true, error: null, readError: null, retry: () => setRevision(value => value + 1) };
  return { cellMatrix, candidatePreparation, cancelWorkflow, cancellingWorkflowId, cancellationError, experimentalOptions, experimentalError, submitting, submissionError, submit, cellInteractions, fixedLayoutError, sampledLayoutError, sampledLayouts: [...fixedLayouts, ...sampledLayouts], researchDiagnostics, goldenPv, options, attempts, workflows, pairedRuns, pairedReadError, loading, error, readError: [readError, workflowError ? `Workflow history: ${workflowError}` : null].filter(Boolean).join(" ") || null, retry: () => setRevision(value => value + 1) };
}
