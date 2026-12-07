export const migration021={version:21,name:'acg_candidate_qualification',sql:`
CREATE TABLE acg_candidate_qualification (
 id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL REFERENCES acg_candidate_preparations(id),
 owner_id TEXT NOT NULL REFERENCES users(id), request_key TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('queued','checking','checked','failed','cancelled')),
 claim_token TEXT, claim_fence TEXT, checks_json TEXT NOT NULL DEFAULT '[]',
 result_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(candidate_id,request_key)
) STRICT;
CREATE INDEX acg_candidate_qualification_queue ON acg_candidate_qualification(status,created_at);
`};
