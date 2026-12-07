import type {AcgInteractionSubmissionView} from '../../../shared/contracts/acgInteractionSubmission';
/** Refresh the existing owner-scoped history when server-created child results appear. */
export function cellMatrixResultIds(rows:AcgInteractionSubmissionView[]){
 return rows.flatMap(row=>row.children.flatMap(child=>[
  child.workflowId,child.automation.repeatFirstRunId,child.automation.repeatSecondRunId,
  ...(child.automation.libraryPreparation?.items.map(item=>item.childWorkflowId)??[]),
 ])).filter((id):id is string=>typeof id==='string').sort().join('|');
}

export function pairedRepeatResultIds(child: AcgInteractionSubmissionView['children'][number]): string[] {
  const {repeatFirstRunId, repeatSecondRunId} = child.automation;
  return [repeatFirstRunId, repeatSecondRunId].flatMap(id =>
    id ? [`paired:${id}:reference`, `paired:${id}:treatment`] : []
  );
}
