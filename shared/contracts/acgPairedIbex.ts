/** Administrator-pinned inputs for an equal-conditions paired physical run. */
export interface AcgPairFile { path:string; sha256:string }
export interface AcgPairedIbexPlan {
 schemaVersion:'acg.paired-ibex-plan.v1';
 common: {rtl:AcgPairFile;sdc:AcgPairFile;toolchain:AcgPairFile;flow:AcgPairFile;technology:AcgPairFile;gds:AcgPairFile;masterList:AcgPairFile;activity:AcgPairFile};
 branches: {reference:{liberty:AcgPairFile;lef:AcgPairFile};treatment:{liberty:AcgPairFile;lef:AcgPairFile}};
}
export type AcgPairedIbexAvailability = {available:boolean; reasons:string[]; planSha256:string};
/** Owner-only inspection of retained native branch outputs. */
export interface AcgPairedReadArtifact { id:string; role:string; sha256:string; sizeBytes:number; downloadUrl:string }
export interface AcgPairedReadBranch {
 kind:'reference'|'treatment'; status:string; errorCode:string|null;
 result:null|{metrics:{wnsNs:number;tnsNs:number;powerW:number;areaUm2:number;irDropV:number;minimumClockPeriodNs:number;fmaxMHz:number};
 timing:{clockName:string;method:'static-timing-clock-minimum-period';periodUnit:'ns';frequencyUnit:'MHz';artifactSha256:string};
 stagedFinal?:{finalSealSha256:string;commonLockSha256:string;reproducibility:'pending'|'verified';interaction:'pending'|'verified';m2Acceptance:'pending'|'verified';repeatRunIds?:[string,string];budgetEstimate?:{method:'fixed-clock-period-minus-slack';periodNs:number;slackNs:number;estimatedFmaxMHz:number}};
 sharedLock?:{commonSha256:string};
 operatingMode?:{notice:string;activityModel:string;activityPolicySha256:string;fullAsyncModeAvailable:false};
 provenance:{planSha256:string;libertySha256:string;lefSha256:string;commonGdsSha256:string;sdcSha256:string};artifacts:AcgPairedReadArtifact[]};
}
export const scientificInputs = ['domain','constraints','power','latch'] as const;
export type ScientificInput = typeof scientificInputs[number];
export type MissingScientificInputs = {missingInputs:ScientificInput[]};
export interface AcgPairedStageEvent {missingInputs?:ScientificInput[];stage:string;at:string;outcome:'final-registry-unavailable'|'final-evidence-unavailable'|'prepare-failed'|'started'|'verified'|'cancelled'|'dispatch-failed'|'verification-failed'}
export interface AcgPairedReadRun {id:string;planSha256:string;status:string;createdAt:string;finishedAt:string|null;branches:AcgPairedReadBranch[];stagedProgress?:{events?:AcgPairedStageEvent[];state:string;currentStage:string;stages:Array<{stage:string;status:string}>}}

/** Authenticated submission selects only the server-configured immutable plan. */
export interface AcgPairedIbexOptions {available:boolean; reasons:string[]; planSha256:string|null; scopeNotice:string}
export interface AcgPairedIbexSubmission {planSha256:string; idempotencyKey:string}
export interface AcgPairedIbexSubmissionResult {id:string; status:string; planSha256:string}

/** A lightweight hint only; submission revalidates scientific qualification. */
export interface AcgCandidatePairedOptions { candidateId:string; available:boolean; reasons:string[]; }
