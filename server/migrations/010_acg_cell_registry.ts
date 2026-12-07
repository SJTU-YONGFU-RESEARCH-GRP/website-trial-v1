export const migration010 = {
 version: 10,
 name: "acg_cell_registry",
 sql: `CREATE TABLE acg_cell_registry (
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), profile TEXT NOT NULL CHECK(profile IN ('gf180-strict','sky130-legacy')),
 status TEXT NOT NULL CHECK(status IN ('rejected','eligible')), code TEXT NOT NULL CHECK(code IN ('PASS','TOOL_CRASH')),
 identity_json TEXT NOT NULL CHECK(json_valid(identity_json)), kpi_snapshot TEXT NOT NULL CHECK(json_valid(kpi_snapshot)), evidence_json TEXT CHECK(evidence_json IS NULL OR json_valid(evidence_json)),
 created_at TEXT NOT NULL, CHECK((status='eligible' AND code='PASS' AND evidence_json IS NOT NULL) OR (status='rejected' AND code='TOOL_CRASH'))
 ) STRICT;
 CREATE INDEX acg_cell_registry_owner_profile ON acg_cell_registry(owner_id,profile,status,created_at);`,
} as const;
