import {CANDIDATE_REPEAT_METRICS,type AcgCandidateRepeatView} from '../../../shared/contracts/acgCandidateRepeat.ts';
import type {AcgInteractionSummary} from '../../../shared/contracts/acgInteractionSummary.ts';
import {createHash} from 'node:crypto';
import {canonical} from './pairedReports.ts';
const digest=(v:string)=>createHash('sha256').update(v).digest('hex');
const coords=['h7-v095','h7-v105','h9-v095','h9-v105'];
export interface InteractionSummarySlot {ordinal:number;phase:string;candidate_id:string|null;repeat_first_run_id:string|null;repeat_second_run_id:string|null;result_json:string|null}
/** Inputs are the worker's saved results from the existing authenticated repeat read model. */
function summarizeValidatedInteraction(parentSnapshotSha256:string,slots:InteractionSummarySlot[]):AcgInteractionSummary|null {
 if(slots.length!==4||!slots.every((s,i)=>s.ordinal===i&&s.phase==='complete'&&s.result_json))return null;
 const results=slots.map(s=>JSON.parse(s.result_json!) as AcgCandidateRepeatView);
 if(new Set(slots.map(s=>s.candidate_id)).size!==4)return null;
 const runIds:string[]=[];
 for(let i=0;i<4;i++){const r=results[i],s=slots[i];if(!r||r.status!=='completed'||r.reproducibility!=='verified'||!r.comparison?.exact||r.comparison.method!=='exact-numeric-kpi'||r.candidateId!==s.candidate_id||!s.candidate_id||!s.repeat_first_run_id||!s.repeat_second_run_id||r.id!==s.repeat_first_run_id||canonical(r.runIds)!==canonical([s.repeat_first_run_id,s.repeat_second_run_id]))return null;runIds.push(...r.runIds as string[]);
  for(const branch of ['reference','treatment'] as const){const m=r.comparison.branches[branch];if(!m||Object.keys(m).sort().join(',')!==[...CANDIDATE_REPEAT_METRICS].sort().join(','))return null;for(const k of CANDIDATE_REPEAT_METRICS){const v=m[k];if(!v||!v.exact||!Number.isFinite(v.first)||v.first!==v.second||v.delta!==0)return null;}}
 }
 if(new Set(runIds).size!==8)return null;
 const units={wnsNs:'ns',tnsNs:'ns',powerW:'W',areaUm2:'um2',irDropV:'V',minimumClockPeriodNs:'ns',fmaxMHz:'MHz'} as const;
 const metrics={} as AcgInteractionSummary['metrics'];
 for(const k of CANDIDATE_REPEAT_METRICS){const difference=(b:'reference'|'treatment')=>{const v=results.map(r=>r.comparison!.branches[b][k].first);return v[3]-v[2]-v[1]+v[0];};const reference=difference('reference'),treatment=difference('treatment');if(!Number.isFinite(reference)||!Number.isFinite(treatment))return null;metrics[k]={unit:units[k],reference,treatment};}
 return {schemaVersion:'acg.interaction-summary.v1',method:'descriptive-difference-in-differences',formula:'h9-v105 - h9-v095 - h7-v105 + h7-v095',scope:'four-actual-candidate-repeats',statisticalValidation:false,signoff:false,qualified:false,parentSnapshotSha256,sources:slots.map((s,i)=>({coordinate:coords[i],candidateId:s.candidate_id!,runIds:[s.repeat_first_run_id!,s.repeat_second_run_id!],resultSha256:digest(canonical(results[i]))})),metrics};
}
/** A damaged saved result makes only this parent's summary unavailable. */
export function summarizeInteraction(parentSnapshotSha256:string,slots:InteractionSummarySlot[]):AcgInteractionSummary|null {
 try{return summarizeValidatedInteraction(parentSnapshotSha256,slots);}catch{return null;}
}
export function readInteractionSummary(raw:string|null,parentSnapshotSha256:string,slots:InteractionSummarySlot[]):AcgInteractionSummary|null {
 if(!raw)return null;try{const expected=summarizeInteraction(parentSnapshotSha256,slots);return expected&&canonical(JSON.parse(raw))===canonical(expected)?expected:null;}catch{return null;}
}
