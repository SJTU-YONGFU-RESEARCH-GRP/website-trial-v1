export const migration012 = { version:12, name:"acg_cellgen_workflow", sql:`
CREATE TABLE acg_cellgen_results (id TEXT PRIMARY KEY,owner_id TEXT REFERENCES users(id),lifecycle TEXT NOT NULL,record_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,published_at TEXT) STRICT;
CREATE TABLE acg_lef_writer_results (id TEXT PRIMARY KEY,owner_id TEXT REFERENCES users(id),lifecycle TEXT NOT NULL,record_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,published_at TEXT) STRICT;
CREATE TABLE acg_pv_results (id TEXT PRIMARY KEY,owner_id TEXT REFERENCES users(id),lifecycle TEXT NOT NULL,record_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,published_at TEXT) STRICT;
CREATE TABLE acg_char_bridge_results (id TEXT PRIMARY KEY,owner_id TEXT REFERENCES users(id),lifecycle TEXT NOT NULL,record_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,published_at TEXT) STRICT;
CREATE TABLE acg_model_variant_results (id TEXT PRIMARY KEY,owner_id TEXT REFERENCES users(id),lifecycle TEXT NOT NULL,record_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,published_at TEXT) STRICT;
CREATE TABLE acg_cellgen_workflows (id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES users(id),request_key TEXT NOT NULL,identity_json TEXT NOT NULL,snapshot_sha256 TEXT NOT NULL,status TEXT NOT NULL,cancel_requested INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,finished_at TEXT,UNIQUE(owner_id,request_key)) STRICT;
CREATE TABLE acg_cellgen_stages (id TEXT PRIMARY KEY,workflow_id TEXT NOT NULL REFERENCES acg_cellgen_workflows(id),ordinal INTEGER NOT NULL,kind TEXT NOT NULL,module_id TEXT NOT NULL,status TEXT NOT NULL,job_id TEXT UNIQUE REFERENCES jobs(id),artifacts_json TEXT,error_json TEXT,created_at TEXT NOT NULL,finished_at TEXT,UNIQUE(workflow_id,kind),UNIQUE(workflow_id,ordinal)) STRICT;
CREATE INDEX acg_cellgen_stages_workflow_idx ON acg_cellgen_stages(workflow_id,ordinal);
` } as const;
