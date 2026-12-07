export const migration023={version:23,name:'acg_interaction_submissions',sql:`
CREATE TABLE acg_interaction_submissions (
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), request_key TEXT NOT NULL,
 snapshot_json TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL,
 cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
 created_at TEXT NOT NULL, UNIQUE(owner_id,request_key)
) STRICT;
CREATE TABLE acg_interaction_workflows (
 submission_id TEXT NOT NULL REFERENCES acg_interaction_submissions(id),
 ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 3), request_key TEXT NOT NULL,
 workflow_id TEXT UNIQUE REFERENCES acg_cellgen_workflows(id),
 PRIMARY KEY(submission_id,ordinal)
) STRICT;
`};
