import type {CandidateRepeatMetric} from './acgCandidateRepeat.ts';
export interface AcgInteractionSummary {
 schemaVersion:'acg.interaction-summary.v1';
 method:'descriptive-difference-in-differences';
 formula:'h9-v105 - h9-v095 - h7-v105 + h7-v095';
 scope:'four-actual-candidate-repeats';
 statisticalValidation:false;signoff:false;qualified:false;
 parentSnapshotSha256:string;
 sources:Array<{coordinate:string;candidateId:string;runIds:[string,string];resultSha256:string}>;
 metrics:Record<CandidateRepeatMetric,{unit:'ns'|'W'|'um2'|'V'|'MHz';reference:number;treatment:number}>;
}
