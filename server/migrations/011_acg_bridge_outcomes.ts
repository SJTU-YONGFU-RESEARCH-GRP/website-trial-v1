export const migration011 = {
 version: 11,
 name: "acg_bridge_outcomes",
 sql: `CREATE TABLE acg_bridge_outcomes (
   job_id TEXT PRIMARY KEY REFERENCES jobs(id),
   step_id TEXT NOT NULL REFERENCES job_steps(id),
   registry_id TEXT NOT NULL REFERENCES acg_cell_registry(id),
   artifact_id TEXT NOT NULL REFERENCES artifacts(id),
   report_sha256 TEXT NOT NULL,
   process_id INTEGER NOT NULL,
   exit_code INTEGER NOT NULL,
   created_at TEXT NOT NULL
 ) STRICT;`,
} as const;
