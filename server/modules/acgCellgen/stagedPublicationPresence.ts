import type {Repositories} from '../../app/db/repositories.ts';
/** Suppression only; this does not authenticate a scientific result. */
export function hasStagedFinalPublication(repos:Repositories,owner:string,id:string):boolean {
 const db=repos.database.sqlite;
 if(!db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='acg_paired_staged_final_publications'").get())return false;
 return !!db.prepare('SELECT 1 FROM acg_paired_staged_final_publications p JOIN acg_paired_ibex_runs r ON r.id=p.run_id WHERE p.run_id=? AND p.owner_id=? AND r.owner_id=?').get(id,owner,owner);
}
