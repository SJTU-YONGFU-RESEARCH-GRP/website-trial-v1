export const migration025={version:25,name:'acg_library_preparation',sql:`
CREATE TABLE acg_library_preparations (
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), request_key TEXT NOT NULL,
 manifest_json TEXT NOT NULL, manifest_sha256 TEXT NOT NULL, catalog_sha256 TEXT NOT NULL, settings_json TEXT NOT NULL, assembly_json TEXT,
 status TEXT NOT NULL CHECK(status IN ('queued','running','blocked','ready-for-assembly','constructed','failed','cancelling','cancelled')),
 created_at TEXT NOT NULL, UNIQUE(owner_id,request_key)
) STRICT;
CREATE TABLE acg_library_preparation_items (
 preparation_id TEXT NOT NULL REFERENCES acg_library_preparations(id), master TEXT NOT NULL,
 function_name TEXT NOT NULL, selector TEXT NOT NULL, workflow_id TEXT REFERENCES acg_cellgen_workflows(id),
 status TEXT NOT NULL CHECK(status IN ('pending','running','complete','unsupported','failed','cancelled')),
 issue TEXT, PRIMARY KEY(preparation_id,master)
) STRICT;
ALTER TABLE acg_interaction_workflows ADD COLUMN research_bootstrap_json TEXT;
`};
