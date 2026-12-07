export const migration007 = {
  version: 7,
  name: "scan_module_results",
  sql: `
    CREATE TABLE spice_iv_scan_results (id TEXT PRIMARY KEY, owner_id TEXT REFERENCES users(id), lifecycle TEXT NOT NULL, record_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, published_at TEXT) STRICT;
    CREATE TABLE cell_substitute_results (id TEXT PRIMARY KEY, owner_id TEXT REFERENCES users(id), lifecycle TEXT NOT NULL, record_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, published_at TEXT) STRICT;
    CREATE TABLE libcharx_lite_results (id TEXT PRIMARY KEY, owner_id TEXT REFERENCES users(id), lifecycle TEXT NOT NULL, record_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, published_at TEXT) STRICT;
    CREATE TABLE ibex_flow_results (id TEXT PRIMARY KEY, owner_id TEXT REFERENCES users(id), lifecycle TEXT NOT NULL, record_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, published_at TEXT) STRICT;
  `,
} as const;
