/** One immutable owner-bound publication; scientific authority is verified before insertion. */
export const migration015={version:15,name:'acg_staged_final_publication',sql:`
CREATE TABLE acg_paired_staged_final_publications (
 run_id TEXT PRIMARY KEY REFERENCES acg_paired_ibex_runs(id),
 owner_id TEXT NOT NULL REFERENCES users(id), record_json TEXT NOT NULL
) STRICT;
CREATE TRIGGER acg_staged_final_immutable BEFORE UPDATE ON acg_paired_staged_final_publications
 BEGIN SELECT RAISE(ABORT,'staged final publication is immutable'); END;
`} as const;
