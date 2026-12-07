export const migration013={version:13,name:'acg_paired_ibex',sql:`
CREATE TABLE acg_paired_ibex_results (id TEXT PRIMARY KEY,owner_id TEXT REFERENCES users(id),lifecycle TEXT NOT NULL,record_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,published_at TEXT) STRICT;
CREATE TABLE acg_paired_ibex_runs (id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES users(id),request_key TEXT NOT NULL,plan_sha256 TEXT NOT NULL,plan_json TEXT NOT NULL,status TEXT NOT NULL,cancel_requested INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,finished_at TEXT,UNIQUE(owner_id,request_key)) STRICT;
CREATE TABLE acg_paired_ibex_branches (id TEXT PRIMARY KEY,run_id TEXT NOT NULL REFERENCES acg_paired_ibex_runs(id),kind TEXT NOT NULL CHECK(kind IN ('reference','treatment')),status TEXT NOT NULL,job_id TEXT UNIQUE REFERENCES jobs(id),artifacts_json TEXT,error_json TEXT,created_at TEXT NOT NULL,finished_at TEXT,UNIQUE(run_id,kind)) STRICT;
CREATE INDEX acg_paired_ibex_branches_run_idx ON acg_paired_ibex_branches(run_id);
`} as const;
