import type {AcgWorkflowAttempt} from './acgCellgen.ts';
import type {AcgInteractionSummary} from './acgInteractionSummary.ts';
/** Public progress only: no configuration paths, private manifests, or raw errors. */
export interface AcgLibraryPreparationView {
 schemaVersion:'acg.library-preparation-view.v1';
 id:string;
 issue?:string|null;
 status:'queued'|'running'|'blocked'|'ready-for-assembly'|'constructed'|'failed'|'cancelling'|'cancelled';
 assembly:'pending'|'ready'|'constructed';
 items:Array<{master:string;function:string;status:'pending'|'running'|'complete'|'unsupported'|'failed'|'cancelled';issue:string|null;childWorkflowId:string|null}>;
}
/** Four distinct cell-generation coordinates; this is not whole-Ibex acceptance. */
export interface AcgInteractionSubmissionRequest {
 idempotencyKey:string;
 /** Optional opaque administrator group enabling the downstream candidate chain. */
 groupId?:string;
 cellName:'sky130_inverter'|'sky130_fd_sc_hd__nand2_2';
 txArrangement:'fold'|'interdigit';
 pinAccessCount:1|2;
 pinOffsetPhase:0|1;
}
export interface AcgInteractionSubmissionView {
 schemaVersion:'acg.interaction-submission.v1';
 id:string;
 scope:'cell-workflow-2x2';
 stage:'cell-workflows'|'candidate-chain'|'whole-ibex-summary';
 status:'partial'|'queued'|'running'|'blocked'|'awaiting-candidate-qualification'|'failed'|'cancelled'|'completed';
 fixed:Omit<AcgInteractionSubmissionRequest,'idempotencyKey'|'groupId'>;
 automation:{configured:boolean;groupId:string|null};
 children:Array<{
  coordinate:'h7-v095'|'h7-v105'|'h9-v095'|'h9-v105';
  cellHeightTracks:7|9;
  nfetVth0Scale:0.95|1.05;
  workflowId:string|null;
  status:'not-submitted'|AcgWorkflowAttempt['status'];
  automation:{
   phase:'cell-workflows'|'library-preparation'|'candidate'|'qualification'|'repeat'|'complete'|'blocked'|'failed'|'cancelled';
   libraryPreparation?:AcgLibraryPreparationView;
   candidateId:string|null;qualificationId:string|null;
   repeatFirstRunId:string|null;repeatSecondRunId:string|null;
   issues:Array<{code:'AUTOMATIC_HANDOFF_BLOCKED';message:string}>;
  };
 }>;
 wholeIbex:{status:'pending'|'completed';interaction:'pending'|'descriptive-available';reproducibility:'pending'|'verified'};
 summary?:AcgInteractionSummary;
 issues:Array<{code:'CHILD_RESERVATION_INCOMPLETE';message:string;retrySameRequest:true}>;
 qualified:false;
}
