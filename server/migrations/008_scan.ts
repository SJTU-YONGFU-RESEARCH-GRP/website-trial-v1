export const migration008 = {
  version: 8,
  name: "dtco_scan_graph",
  sql: `
    CREATE TABLE dtco_scan_batches (
      id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), request_id TEXT NOT NULL,
      snapshot_json TEXT NOT NULL, snapshot_hash TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','cancelled','interrupted')),
      cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)), created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
      UNIQUE(owner_id,request_id)
    ) STRICT;
    CREATE TABLE dtco_scan_runs (
      id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES dtco_scan_batches(id), point_index INTEGER NOT NULL,
      width_um REAL NOT NULL, length_um REAL NOT NULL, seed INTEGER NOT NULL,
      UNIQUE(batch_id,point_index,seed)
    ) STRICT;
    CREATE TABLE dtco_scan_stages (
      id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES dtco_scan_batches(id), point_index INTEGER NOT NULL,
      run_id TEXT REFERENCES dtco_scan_runs(id), kind TEXT NOT NULL CHECK(kind IN ('S1','S2','benchmark-gate','S3','S4')),
      status TEXT NOT NULL CHECK(status IN ('pending','preparing','queued','running','succeeded','failed','cancelled','interrupted')),
      job_id TEXT UNIQUE REFERENCES jobs(id), artifacts_json TEXT NOT NULL DEFAULT '[]', error_json TEXT,
      created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
      UNIQUE(batch_id,point_index,kind,run_id)
    ) STRICT;
    CREATE UNIQUE INDEX dtco_scan_shared_stage ON dtco_scan_stages(batch_id,point_index,kind) WHERE run_id IS NULL;
    CREATE TABLE dtco_scan_dependencies (
      stage_id TEXT NOT NULL REFERENCES dtco_scan_stages(id), prerequisite_id TEXT NOT NULL REFERENCES dtco_scan_stages(id),
      PRIMARY KEY(stage_id,prerequisite_id), CHECK(stage_id<>prerequisite_id)
    ) STRICT;
    CREATE INDEX dtco_scan_stages_active ON dtco_scan_stages(batch_id,status,point_index);
  `,
} as const;
