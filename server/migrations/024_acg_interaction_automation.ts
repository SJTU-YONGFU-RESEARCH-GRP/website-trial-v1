/** Preserve the already-deployed 023 parent/slot rows while adding automatic handoff state. */
export const migration024={version:24,name:'acg_interaction_automation',sql:`
ALTER TABLE acg_interaction_submissions ADD COLUMN summary_json TEXT;
ALTER TABLE acg_interaction_workflows ADD COLUMN candidate_id TEXT REFERENCES acg_candidate_preparations(id);
ALTER TABLE acg_interaction_workflows ADD COLUMN qualification_id TEXT REFERENCES acg_candidate_qualification(id);
ALTER TABLE acg_interaction_workflows ADD COLUMN repeat_first_run_id TEXT;
ALTER TABLE acg_interaction_workflows ADD COLUMN repeat_second_run_id TEXT;
ALTER TABLE acg_interaction_workflows ADD COLUMN phase TEXT NOT NULL DEFAULT 'cell-workflows';
ALTER TABLE acg_interaction_workflows ADD COLUMN issues_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE acg_interaction_workflows ADD COLUMN result_json TEXT;
`};
