import type { CoreStepExecutionContextV1 } from "../../app/process/coreContext.ts";
import type { AcgCellgenIdentity } from "../../../shared/contracts/acgCellgen.ts";
import type { StructuredJobErrorV1 } from "../../../shared/contracts/v1.ts";
import { validateIdentity } from "./contracts.ts";
import { AcgBridgeOutcomeService } from "./bridgeOutcome.ts";

/** Called by a trusted adapter only for its server-planned char-bridge step. */
export async function executeAcgCharacterizationBridge(context: CoreStepExecutionContextV1, outcomes: AcgBridgeOutcomeService) {
  if(context.step.stepKey!=="char-bridge") throw new Error("Invalid bridge execution step");
  const identity:unknown=context.job.parameters.acgCellgenIdentity;
  validateIdentity(identity);
  const process=await context.runPlannedProcess();
  const outcome=await outcomes.record(context.job.ownerId,context.job.id,context.step.id,identity as AcgCellgenIdentity,process);
  if(outcome.kind==="rejected") {
    // The outcome transaction already marked the job/step failed. Throw so the
    // generic worker does not proceed to publish a successful result.
    throw {type:"tool_exit",code:"TOOL_CRASH",message:"Characterization bridge rejected the cell",stepId:context.step.id,retryable:false,details:{reportSha256:outcome.sha256,reportArtifactId:outcome.artifactId}} satisfies StructuredJobErrorV1;
  }
  return outcome;
}
