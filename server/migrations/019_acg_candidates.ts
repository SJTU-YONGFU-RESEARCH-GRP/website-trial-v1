export const migration019={version:19,name:'acg_candidate_preparation',sql:`
CREATE TABLE acg_candidate_preparations (
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), request_key TEXT NOT NULL,
 request_json TEXT NOT NULL, snapshot_json TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('queued','preparing','pending','constructed','failed','cancelled')),
 phase TEXT NOT NULL DEFAULT 'queued', cancel_requested INTEGER NOT NULL DEFAULT 0,
 claim_token TEXT, claim_fence TEXT, issues_json TEXT NOT NULL DEFAULT '[]', result_json TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(owner_id,request_key)
) STRICT;
CREATE INDEX acg_candidates_queue ON acg_candidate_preparations(status,created_at);
`};
