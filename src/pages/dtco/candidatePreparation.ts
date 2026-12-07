import type { AcgWorkflowAttempt } from '../../../shared/contracts/acgCellgen';
import type { AcgCandidateRequest } from '../../../shared/contracts/acgCandidates';

/** Comparison is unrestricted; only construction requires a compatible cell set. */
export function candidateSelection(ids: readonly string[], workflows: readonly AcgWorkflowAttempt[]): {workflowIds:string[];profile:string|null;reason:string|null} {
  const rows = ids.map(id => workflows.find(row => `workflow:${row.id}` === id));
  const invalid = (reason:string) => ({workflowIds:[],profile:null,reason});
  if (!rows.length) return invalid('Select completed cell workflow results above to prepare a candidate library.');
  if (rows.some(row => !row)) return invalid('Candidate preparation accepts cell workflow results only. Other results can still be compared.');
  const cells = rows as AcgWorkflowAttempt[];
  const stages = ['generate','model-variant','lef','pv','char-bridge'];
  if (cells.some(row => row.status !== 'awaiting-qualification' || stages.some(kind => !row.stages.some(stage => stage.kind === kind && stage.status === 'succeeded')))) return invalid('Each selected workflow must finish all five stages and await qualification.');
  const vector = (row:AcgWorkflowAttempt) => JSON.stringify(Object.entries(row.variables).sort(([a],[b]) => a.localeCompare(b)));
  if (cells.some(row => row.profile !== cells[0].profile || vector(row) !== vector(cells[0]))) return invalid('Use the same profile and variable settings (including height and vth) for one library. Different settings remain comparable.');
  if (new Set(cells.map(row=>row.cellName)).size !== cells.length) return invalid('Select one completed workflow per cell; duplicate cell names cannot form a library.');
  return {workflowIds:cells.map(row=>row.id),profile:cells[0].profile,reason:null};
}

/** Preserve an ambiguous submission key until the server acknowledges it. */
export class CandidateSubmission {
  private pending = new Map<string,string>();
  constructor(private key:()=>string = ()=>crypto.randomUUID()) {}
  async send<T>(identity:string, send:(key:string)=>Promise<T>):Promise<T> {
    const key = this.pending.get(identity) ?? this.key(); this.pending.set(identity,key);
    const result = await send(key); this.pending.delete(identity); return result;
  }
  prepare<T>(templateId:string,workflowIds:string[],send:(request:AcgCandidateRequest)=>Promise<T>):Promise<T> {
    const ids=[...workflowIds].sort();
    return this.send(JSON.stringify([templateId,ids]),key=>send({templateId,workflowIds:ids,idempotencyKey:key}));
  }
}

/** Every async boundary rechecks the owner; a failed refresh never discards retained history. */
export async function candidateMutation<T>(current:()=>boolean, mutate:()=>Promise<unknown>, read:()=>Promise<T>, accept:(value:T)=>void, report:(message:string)=>void):Promise<void> {
  if (!current()) return;
  try { await mutate(); if (!current()) return; const value=await read(); if (current()) accept(value); }
  catch (error) { if (current()) report(error instanceof Error ? error.message : String(error)); }
}
