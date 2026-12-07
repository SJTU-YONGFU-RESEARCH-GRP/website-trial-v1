/** Immutable server-resolved candidate provenance for a staged enrollment. */
export const migration020={version:20,name:'staged_candidate_binding',sql:`
CREATE TABLE acg_paired_staged_candidate_bindings (
 run_id TEXT PRIMARY KEY REFERENCES acg_paired_staged_bindings(run_id),
 candidate_id TEXT NOT NULL REFERENCES acg_candidate_preparations(id), qualification_id TEXT NOT NULL,
 manifest_path TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
 plan_path TEXT NOT NULL, plan_sha256 TEXT NOT NULL,
 verification_path TEXT NOT NULL, verification_sha256 TEXT NOT NULL
) STRICT;
`} as const;
