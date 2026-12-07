/** Hash-only summary emitted by the reviewed current-run final verifier, never HTTP input. */
export type StagedFinalKind = 'reference'|'treatment';
export interface AcgStagedFinalSummary {
 schemaVersion:'acg.staged-final-summary.v1';
 runId:string; sourceRunSha256:string; recipeSha256:string; commonLockSha256:string;
 stages:Array<{stage:string;sealSha256:string;cleanupSha256:string}>;
 acceptance?:{status:'QUALIFIED_PAIRED_FINAL';repeatRunIds:[string,string];repeatEvidenceSha256:string;interactionEvidenceSha256:string};
 branches:Record<StagedFinalKind,{
  metrics:{wnsNs:number;tnsNs:number;powerW:number;areaUm2:number;irDropV:number;minimumClockPeriodNs:number;fmaxMHz:number};
  timing:{method:'static-timing-clock-minimum-period';clockName:string;artifactSha256:string};
  /** A budget estimate is supplementary; it cannot replace actual clock-minimum timing. */
  budgetEstimate?:{method:'fixed-clock-period-minus-slack';periodNs:number;slackNs:number;estimatedFmaxMHz:number};
  provenance:{libertySha256:string;lefSha256:string;commonGdsSha256:string;sdcSha256:string};
  sourceHashes:Record<string,string>;
  operatingMode:{notice:string;activityModel:string;activityPolicySha256:string;fullAsyncModeAvailable:false};
 }>;
}
/** Only the finalization transaction may persist this record, after owned artifact registration. */
export interface AcgStagedFinalPublication {
 schemaVersion:'acg.staged-final-publication.v1';
 /** Server journal identity; the scientific summary keeps its independent source UUID. */
 serverRunId:string;
 summary:AcgStagedFinalSummary;
 finalSeal:{artifactId:string;sha256:string};
 /** Separate authenticated two-run/interaction authority; a one-run scientific seal cannot supply it. */
 acceptanceSeal?:{artifactId:string;sha256:string};
 branches:Record<StagedFinalKind,{jobId:string;artifacts:Array<{artifactId:string;role:string;sha256:string;sizeBytes:number}>}>;
}
