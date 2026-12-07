export const migration022={version:22,name:'acg_site_pdn_jobs',sql:`
CREATE TABLE acg_site_pdn_results (id TEXT PRIMARY KEY,owner_id TEXT REFERENCES users(id),lifecycle TEXT NOT NULL,record_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,published_at TEXT) STRICT;
CREATE TABLE acg_qualification_site_pdn_children (
 qualification_id TEXT NOT NULL REFERENCES acg_candidate_qualification(id),
 owner_id TEXT NOT NULL REFERENCES users(id), branch TEXT NOT NULL CHECK(branch IN ('reference','treatment')),
 kind TEXT NOT NULL CHECK(kind IN ('fixture','measurement')), job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id),
 claim_token TEXT NOT NULL, claim_fence TEXT NOT NULL, request_json TEXT NOT NULL, request_sha256 TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY(qualification_id,branch,kind,claim_token,claim_fence)
) STRICT;
`};
