/** Repair databases that applied migration 014 before enrollment was introduced. */
export const migration016={version:16,name:'staged_enrollment_compat',sql:`
CREATE TABLE IF NOT EXISTS acg_paired_staged_enrollments (
 run_id TEXT PRIMARY KEY REFERENCES acg_paired_ibex_runs(id), controller_job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id), created_at TEXT NOT NULL
) STRICT;
`} as const;
