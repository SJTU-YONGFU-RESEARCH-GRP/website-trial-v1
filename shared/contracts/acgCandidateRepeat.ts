/** Two actual same-candidate pairs; this never establishes a 2×2 interaction. */
export const CANDIDATE_REPEAT_METRICS = [
 'wnsNs','tnsNs','powerW','areaUm2','irDropV','minimumClockPeriodNs','fmaxMHz',
] as const;
export type CandidateRepeatMetric = typeof CANDIDATE_REPEAT_METRICS[number];
export interface AcgCandidateRepeatComparison {
 method:'exact-numeric-kpi';
 exact:boolean;
 nonLibraryLockSha256:string;
 branches:Record<'reference'|'treatment',Record<CandidateRepeatMetric,{
  first:number;second:number;delta:number;exact:boolean;
 }>>;
}
export interface AcgCandidateRepeatView {
 id:string;
 candidateId:string;
 runIds:[string,string|null];
 runs:Array<{id:string;status:string}>;
 status:'queued'|'running'|'completed'|'failed'|'cancelled';
 reproducibility:'pending'|'verified'|'failed';
 interaction:'pending';
 m2Acceptance:'pending';
 comparison:AcgCandidateRepeatComparison|null;
 code:null|'REPEAT_INPUT_MISMATCH'|'REPEAT_KPI_MISMATCH';
}
