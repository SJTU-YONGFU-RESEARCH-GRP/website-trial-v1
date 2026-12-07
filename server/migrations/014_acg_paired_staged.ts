export const migration014={version:14,name:'acg_paired_staged',sql:`
CREATE TABLE acg_paired_staged_enrollments (
 run_id TEXT PRIMARY KEY REFERENCES acg_paired_ibex_runs(id), controller_job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id), created_at TEXT NOT NULL
) STRICT;
CREATE TABLE acg_paired_staged_runs (
 run_id TEXT PRIMARY KEY REFERENCES acg_paired_ibex_runs(id),
 recipe_json TEXT NOT NULL, common_lock_sha256 TEXT NOT NULL,
 run_ref_json TEXT NOT NULL, current_stage TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('ready','attempted','cancel_pending','cancelled_clean','blocked','finalizing')),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE acg_paired_staged_attempts (
 run_id TEXT NOT NULL REFERENCES acg_paired_staged_runs(run_id), stage TEXT NOT NULL,
 intent_json TEXT NOT NULL, lease_json TEXT,
 state TEXT NOT NULL CHECK(state IN ('attempted','verified','failed_clean','cancelled_clean')),
 seal_json TEXT, cleanup_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY(run_id,stage)
) STRICT;
`};
