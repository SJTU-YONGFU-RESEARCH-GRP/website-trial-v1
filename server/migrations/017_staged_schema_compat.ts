/** Preserve old 014 data while adding finalization and intent-only attempts. */
export const migration017={version:17,name:'staged_schema_compat',sql:`
CREATE TABLE acg_staged_runs_v17 (
 run_id TEXT PRIMARY KEY REFERENCES acg_paired_ibex_runs(id), recipe_json TEXT NOT NULL, common_lock_sha256 TEXT NOT NULL,
 run_ref_json TEXT NOT NULL, current_stage TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('ready','attempted','cancel_pending','cancelled_clean','blocked','finalizing')),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
) STRICT;
INSERT INTO acg_staged_runs_v17 SELECT * FROM acg_paired_staged_runs;
CREATE TABLE acg_staged_attempts_v17 (
 run_id TEXT NOT NULL REFERENCES acg_staged_runs_v17(run_id), stage TEXT NOT NULL,
 intent_json TEXT NOT NULL, lease_json TEXT,
 state TEXT NOT NULL CHECK(state IN ('attempted','verified','failed_clean','cancelled_clean')),
 seal_json TEXT, cleanup_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(run_id,stage)
) STRICT;
INSERT INTO acg_staged_attempts_v17 SELECT * FROM acg_paired_staged_attempts;
DROP TABLE acg_paired_staged_attempts;
DROP TABLE acg_paired_staged_runs;
ALTER TABLE acg_staged_runs_v17 RENAME TO acg_paired_staged_runs;
ALTER TABLE acg_staged_attempts_v17 RENAME TO acg_paired_staged_attempts;
`} as const;
