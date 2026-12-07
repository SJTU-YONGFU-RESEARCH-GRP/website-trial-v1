import type {DatabaseSync} from 'node:sqlite';
/** Mirrors the existing coordinator selectors. Terminal, draft and user-paused rows are allowed. */
const selectors:Record<string,string>={
 jobs:"SELECT count(*) n FROM jobs WHERE status IN ('queued','running')",
 pipeline:"SELECT count(*) n FROM dtco_pipeline_runs WHERE status IN ('preparing','queued','running')",
 optimization:"SELECT count(*) n FROM dtco_optimizations WHERE status IN ('running','stopping')",
 scan:"SELECT count(*) n FROM dtco_scan_batches WHERE status IN ('queued','running')",
 workflow:"SELECT count(*) n FROM acg_cellgen_workflows WHERE status IN ('queued','running')",
 candidate:"SELECT count(*) n FROM acg_candidate_preparations WHERE status IN ('queued','preparing')",
 qualification:"SELECT count(*) n FROM acg_candidate_qualification WHERE status IN ('queued','checking')",
 automaticQualification:"SELECT count(*) n FROM acg_candidate_preparations c WHERE c.status='constructed' AND NOT EXISTS(SELECT 1 FROM acg_candidate_qualification q WHERE q.candidate_id=c.id AND q.request_key='automatic')",
 staged:"SELECT count(*) n FROM acg_paired_ibex_runs r JOIN acg_paired_staged_enrollments e ON e.run_id=r.id LEFT JOIN acg_paired_staged_runs s ON s.run_id=r.id WHERE r.status IN ('queued','running') AND (s.run_id IS NULL OR s.state IN ('ready','attempted','cancel_pending','finalizing')) AND NOT EXISTS(SELECT 1 FROM acg_paired_staged_final_publications p WHERE p.run_id=r.id AND p.owner_id=r.owner_id)",
 interaction:"SELECT count(*) n FROM acg_interaction_submissions p JOIN acg_interaction_workflows s ON s.submission_id=p.id LEFT JOIN acg_cellgen_workflows w ON w.id=s.workflow_id WHERE p.cancel_requested=0 AND json_type(p.snapshot_json,'$.automation')='object' AND s.phase NOT IN ('complete','blocked','failed','cancelled') AND (s.workflow_id IS NULL OR w.status='awaiting-qualification')"
};
export function scheduledStartupWork(db:DatabaseSync):Record<string,number>{
 const out:Record<string,number>={};
 if(db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='acg_library_preparations'").get()){
  const n=Number(db.prepare("SELECT count(*) n FROM acg_library_preparations WHERE status IN ('queued','running','cancelling') OR (status='blocked' AND assembly_json IS NULL AND EXISTS (SELECT 1 FROM acg_library_preparation_items i WHERE i.preparation_id=acg_library_preparations.id AND i.status IN ('pending','running'))) OR (status='ready-for-assembly' AND json_type(settings_json,'$.assembly')='object')").get()!.n);if(n)out.libraryPreparation=n;
 }
 for(const [name,sql] of Object.entries(selectors)){const n=Number(db.prepare(sql).get()!.n);if(n)out[name]=n;}
 return out;
}
/** Invoked under the existing worker fence BEFORE recovery, publication reconciliation or timers. */
export function assertNoScheduledStartupWork(db:DatabaseSync):void{
 const work=scheduledStartupWork(db);if(Object.keys(work).length)throw Error('Worker startup has existing scheduled work: '+Object.entries(work).map(([k,n])=>k+'='+n).join(', ')+'. No work was resumed; use existing request cancellation/resume controls.');
}
