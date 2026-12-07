/** Candidate construction is diagnostic; qualification is a separate admission gate. */
export type AcgCandidateStatus='queued'|'preparing'|'pending'|'constructed'|'failed'|'cancelled';
export interface AcgCandidateRequest {templateId:string;workflowIds:string[];idempotencyKey:string;}
export interface AcgCandidateTemplateOption {id:string;label:string;profile:string;gdsAssemblyConfigured:boolean;}
export interface AcgRecipeReadinessIssue {coordinate:string;master:string;code:string;message:string;}
export interface AcgRecipeReadiness {ready:boolean;issues:AcgRecipeReadinessIssue[];}
export interface AcgCandidateOptions {available:boolean;reason:string|null;templates:AcgCandidateTemplateOption[];interactionGroups?:Array<{id:string;label:string;readiness?:AcgRecipeReadiness}>;}
export interface AcgCandidatePreparation {
 id:string;retryOf:string|null;templateId:string;workflowIds:string[];status:AcgCandidateStatus;
 cancelRequested:boolean;eligibleForFlow:false;qualification:'NOT_EVALUATED';unappliedControls?:string[];
 phase:string;issues:Array<{code:string;message:string}>;
 result:null|{manifestSha256:string;stagedPlanSha256:string;qualificationPlanSha256:string};
 createdAt:string;updatedAt:string;
}

/** Results of the fixed admission verifier; construction never implies qualification. */
export interface AcgCandidateQualificationCheck {
 branch:'reference'|'treatment';capability:'selectedInterface'|'geometryPhysical'|'measuredCharacterization'|'sitePdn';
 status:'pass'|'missing'|'unsupported'|'mismatch';code:string;action:string;
 cellActions?:Array<{master:string;action:string}>;
}
export type AcgSitePdnJob = {
 branch:'reference'|'treatment';kind:'fixture'|'measurement';jobId:string;status:import('./v1').JobStatus;
}
export interface AcgLatchPulsePath {
 endpoint: 'held' | 'inconclusive' | 'failed to hold' | 'failed post-state';
 availablePs: number;
}
export interface AcgLatchPulseWindow {
 challengeDelayPs?:number;
 challengeSlewPs?:number;
 widthPs:number;
 requiredPs:number;
 direct:AcgLatchPulsePath;
 independent:AcgLatchPulsePath;
}
export interface AcgCandidateQualification {
 dffClockObservationGaps?:Array<{master:string;level:"high"|"low";failedPs:number;passedPs:number;requiredPs:number}>;
 latchPulseProgress?:{master:string;windows:AcgLatchPulseWindow[]};
 eventProgress?:Array<{master:string;measured:number;expected:number;releaseTimingPs?:{recovery:number;removal:number};dataTimingPs?:Partial<Record<'setup-rise'|'setup-fall'|'hold-rise'|'hold-fall',number>>}>;
 sitePdnJobs?:AcgSitePdnJob[];
 id:string;candidateId:string;status:'queued'|'checking'|'checked'|'failed'|'cancelled';
 available:boolean;eligibleForFlow:false;checks:AcgCandidateQualificationCheck[];
 createdAt:string;updatedAt:string;
}
