/** Binds public submission identity to the private staged worker configuration. */
export const migration018={version:18,name:'staged_submission_binding',sql:`
CREATE TABLE acg_paired_staged_bindings (
 run_id TEXT PRIMARY KEY REFERENCES acg_paired_staged_enrollments(run_id),
 submission_plan_sha256 TEXT NOT NULL,
 worker_config_path TEXT NOT NULL,
 worker_config_sha256 TEXT NOT NULL,
 dispatch_mode TEXT NOT NULL CHECK(dispatch_mode='staged-v1')
) STRICT;
`} as const;
