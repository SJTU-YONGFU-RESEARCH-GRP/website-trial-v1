import {it,expect} from 'vitest';
import {CANDIDATE_REPEAT_METRICS} from '../../shared/contracts/acgCandidateRepeat.ts';
import {summarizeInteraction,readInteractionSummary,type InteractionSummarySlot} from '../../server/modules/acgCellgen/interactionSummary.ts';
const hash='a'.repeat(64);
function slots():InteractionSummarySlot[]{return [1,3,4,10].map((value,ordinal)=>{const id='candidate-'+ordinal,runIds=['first-'+ordinal,'second-'+ordinal];const comparison={method:'exact-numeric-kpi',exact:true,nonLibraryLockSha256:String(ordinal).repeat(64),branches:Object.fromEntries(['reference','treatment'].map(branch=>[branch,Object.fromEntries(CANDIDATE_REPEAT_METRICS.map(metric=>[metric,{first:branch==='reference'?5:value,second:branch==='reference'?5:value,delta:0,exact:true}]))]))};return {ordinal,phase:'complete',candidate_id:id,repeat_first_run_id:runIds[0],repeat_second_run_id:runIds[1],result_json:JSON.stringify({id:runIds[0],candidateId:id,runIds,status:'completed',reproducibility:'verified',comparison})};});}
it('reports branch-specific descriptive differences with units and exact slot provenance',()=>{
 const s=slots(),summary=summarizeInteraction(hash,s)!;expect(summary.metrics.powerW).toEqual({unit:'W',reference:0,treatment:4});expect(summary.metrics.areaUm2.unit).toBe('um2');expect(summary).toMatchObject({statisticalValidation:false,signoff:false,qualified:false,parentSnapshotSha256:hash});expect(new Set(summary.sources.flatMap(s=>s.runIds)).size).toBe(8);expect(readInteractionSummary(JSON.stringify(summary),hash,s)).toEqual(summary);
});
it('rejects incomplete, nonverified, duplicate source and nonfinite comparisons',()=>{
 expect(summarizeInteraction(hash,slots().slice(1))).toBeNull();const a=slots();a[0].phase='repeat';expect(summarizeInteraction(hash,a)).toBeNull();
 for(const change of [(r:any)=>r.reproducibility='pending',(r:any)=>r.comparison.branches.treatment.powerW.second=9,(r:any)=>delete r.comparison.branches.reference.wnsNs]){const s=slots(),r=JSON.parse(s[0].result_json!);change(r);s[0].result_json=JSON.stringify(r);expect(summarizeInteraction(hash,s)).toBeNull();}
 const same=slots();same[1].candidate_id=same[0].candidate_id;expect(summarizeInteraction(hash,same)).toBeNull();
});
it('damaged saved results remain unavailable without blocking a later valid parent',()=>{
 for(const damaged of ['{','null',JSON.stringify({status:'completed',reproducibility:'verified',comparison:{exact:true,method:'exact-numeric-kpi'}})]){const s=slots();s[0].result_json=damaged;expect(()=>summarizeInteraction(hash,s)).not.toThrow();expect(summarizeInteraction(hash,s)).toBeNull();}
 expect(summarizeInteraction(hash,slots())?.metrics.powerW.treatment).toBe(4);
});
it('saved summary cannot survive changed parent, result or run binding',()=>{
 const s=slots(),raw=JSON.stringify(summarizeInteraction(hash,s));expect(readInteractionSummary(raw,'b'.repeat(64),s)).toBeNull();s[0].repeat_second_run_id='other';expect(readInteractionSummary(raw,hash,s)).toBeNull();
 const t=slots(),r=JSON.parse(t[0].result_json!);r.comparison.branches.treatment.areaUm2.first=3;r.comparison.branches.treatment.areaUm2.second=3;t[0].result_json=JSON.stringify(r);expect(readInteractionSummary(raw,hash,t)).toBeNull();
});
