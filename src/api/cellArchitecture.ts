import { apiRequest } from "./client";
export const submitCellInteractionSubmission=(request:import('../../shared/contracts/acgInteractionSubmission').AcgInteractionSubmissionRequest)=>apiRequest<import('../../shared/contracts/acgInteractionSubmission').AcgInteractionSubmissionView>('/acg-cellgen/interaction-workflows',{method:'POST',body:JSON.stringify(request)});
export const readCellInteractionSubmission=(id:string,signal?:AbortSignal)=>apiRequest<import('../../shared/contracts/acgInteractionSubmission').AcgInteractionSubmissionView>(`/acg-cellgen/interaction-workflows/${encodeURIComponent(id)}`,{signal});
export const cancelCellInteractionSubmission=(id:string)=>apiRequest<import('../../shared/contracts/acgInteractionSubmission').AcgInteractionSubmissionView>(`/acg-cellgen/interaction-workflows/${encodeURIComponent(id)}/cancel`,{method:'POST',body:'{}'});
import type { AcgCellgenAttempt, AcgCellgenOptions, AcgWorkflowAttempt } from "../../shared/contracts/acgCellgen";

export const readCellArchitectureOptions = (signal?: AbortSignal) => apiRequest<AcgCellgenOptions>("/acg-cellgen/options", { signal });
export const readCellArchitectureAttempts = (signal?: AbortSignal) => apiRequest<AcgCellgenAttempt[]>("/acg-cellgen/attempts", { signal });

export const readCellArchitectureWorkflows = (signal?: AbortSignal) => apiRequest<AcgWorkflowAttempt[]>("/acg-cellgen/workflows", { signal });

export const readGoldenPvRegression = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/acgGoldenPv').AcgGoldenPvView>('/acg-cellgen/golden-pv', { signal });

export const readExperimentalCellOptions = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/acgCellgen').AcgExperimentalOptions>('/acg-cellgen/experimental-options', { signal });
export const submitExperimentalCellWorkflow = (request: import('../../shared/contracts/acgCellgen').AcgExperimentalSubmission, catalogSha256?: string) => apiRequest<import('../../shared/contracts/acgCellgen').AcgExperimentalSubmissionResult>('/acg-cellgen/experimental-workflows', { method: 'POST', headers: catalogSha256 ? { 'If-Match': '"' + catalogSha256 + '"' } : undefined, body: JSON.stringify(request) });

export const readPairedIbexRuns = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/acgPairedIbex').AcgPairedReadRun[]>('/acg-cellgen/paired-runs', { signal });

export const readResearchDiagnostics = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/acgResearchDiagnostic').AcgResearchDiagnosticCatalogView>('/acg-cellgen/research-diagnostics', { signal });

export const readPairedIbexOptions = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/acgPairedIbex').AcgPairedIbexOptions>('/acg-cellgen/paired-options', { signal });
export const submitPairedIbexRun = (request: import('../../shared/contracts/acgPairedIbex').AcgPairedIbexSubmission) => apiRequest<import('../../shared/contracts/acgPairedIbex').AcgPairedIbexSubmissionResult>('/acg-cellgen/paired-runs', { method:'POST', body:JSON.stringify(request) });
export const cancelPairedIbexRun = (id:string) => apiRequest<import('../../shared/contracts/acgPairedIbex').AcgPairedIbexSubmissionResult>(`/acg-cellgen/paired-runs/${encodeURIComponent(id)}/cancel`, { method:'POST' });

export const readCellInteractions = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/acgCellInteraction').AcgCellInteractionCatalog>('/acg-cellgen/cell-interactions', { signal });

export const cancelCellArchitectureWorkflow = (id: string) => apiRequest<import("../../shared/contracts/acgCellgen").AcgWorkflowCancellation>(`/acg-cellgen/workflows/${encodeURIComponent(id)}/cancel`, { method: "POST" });

export const readCandidateOptions = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/acgCandidates').AcgCandidateOptions>('/acg-cellgen/candidate-options', {signal});
export const readCandidatePreparations = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/acgCandidates').AcgCandidatePreparation[]>('/acg-cellgen/candidates', {signal});
export const prepareCandidateLibrary = (request: import('../../shared/contracts/acgCandidates').AcgCandidateRequest) => apiRequest<import('../../shared/contracts/acgCandidates').AcgCandidatePreparation>('/acg-cellgen/candidates', {method:'POST',body:JSON.stringify(request)});
export const cancelCandidatePreparation = (id:string) => apiRequest<import('../../shared/contracts/acgCandidates').AcgCandidatePreparation>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/cancel`, {method:'POST'});
export const retryCandidatePreparation = (id:string,idempotencyKey:string) => apiRequest<import('../../shared/contracts/acgCandidates').AcgCandidatePreparation>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/retry`, {method:'POST',body:JSON.stringify({idempotencyKey})});

export const readCandidateQualifications = (id:string,signal?:AbortSignal) => apiRequest<import('../../shared/contracts/acgCandidates').AcgCandidateQualification[]>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/qualification`, {signal});
export const checkCandidateQualification = (id:string,idempotencyKey:string) => apiRequest<import('../../shared/contracts/acgCandidates').AcgCandidateQualification>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/qualification`, {method:'POST',body:JSON.stringify({idempotencyKey})});
export const cancelCandidateQualification = (id:string,checkId:string) => apiRequest<import('../../shared/contracts/acgCandidates').AcgCandidateQualification>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/qualification/${encodeURIComponent(checkId)}/cancel`, {method:'POST'});

export const readCandidatePairedOptions = (id:string,signal?:AbortSignal) => apiRequest<import('../../shared/contracts/acgPairedIbex').AcgCandidatePairedOptions>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/paired-options`,{signal});
export const submitCandidatePairedRun = (id:string,idempotencyKey:string) => apiRequest<import('../../shared/contracts/acgPairedIbex').AcgPairedIbexSubmissionResult>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/paired-runs`,{method:'POST',body:JSON.stringify({idempotencyKey})});

export const submitCandidateRepeat = (id:string,idempotencyKey:string) => apiRequest<import('../../shared/contracts/acgCandidateRepeat').AcgCandidateRepeatView>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/paired-repeats`,{method:'POST',body:JSON.stringify({idempotencyKey})});
export const readLatestCandidateRepeat = (id:string,signal?:AbortSignal) => apiRequest<import('../../shared/contracts/acgCandidateRepeat').AcgCandidateRepeatView|null>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/paired-repeats`,{signal});
export const readCandidateRepeat = (id:string,runId:string,signal?:AbortSignal) => apiRequest<import('../../shared/contracts/acgCandidateRepeat').AcgCandidateRepeatView>(`/acg-cellgen/candidates/${encodeURIComponent(id)}/paired-repeats/${encodeURIComponent(runId)}`,{signal});

export const readSampledLayouts = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/dtcoSampledLayout').DtcoSampledLayout[]>('/dtco/sampled-layouts', { signal });
export const readFixedLayouts = (signal?: AbortSignal) => apiRequest<import('../../shared/contracts/dtcoSampledLayout').DtcoSampledLayout[]>('/dtco/fixed-layouts', { signal });
