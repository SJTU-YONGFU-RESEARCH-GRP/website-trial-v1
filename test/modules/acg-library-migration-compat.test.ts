import {describe,it,expect} from 'vitest';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {scheduledStartupWork} from '../../server/worker/startupGuard.ts';
describe('library migration compatibility',()=>{
 for(const legacy of [true,false])it(legacy?'upgrades old applied 025 without losing rows':'keeps fresh 025 and reruns safely',()=>{
  const db=new EdaDatabase(':memory:');try{db.migrate();const repos=makeRepositories(db);const owner=repos.users.create({username:'migration-owner',password:'valid password',allowedModules:['acg','dtco']}).id;
   db.sqlite.prepare("INSERT INTO acg_library_preparations(id,owner_id,request_key,manifest_json,manifest_sha256,catalog_sha256,settings_json,status,created_at) VALUES('p',?,'key','{}','a','b','{}','queued','now')").run(owner);
   if(legacy){db.sqlite.exec('ALTER TABLE acg_library_preparations DROP COLUMN assembly_json; ALTER TABLE acg_library_preparations DROP COLUMN settings_json; ALTER TABLE acg_library_preparation_items DROP COLUMN binding_json; ALTER TABLE acg_library_preparation_items DROP COLUMN actual_master; DELETE FROM schema_migrations WHERE version IN (26,27)');}
   db.migrate();db.migrate();expect(db.sqlite.prepare("SELECT status,assembly_json FROM acg_library_preparations WHERE id='p'").get()).toMatchObject({status:'queued',assembly_json:null});expect(scheduledStartupWork(db.sqlite).libraryPreparation).toBe(1);
   expect(db.sqlite.prepare('PRAGMA table_info(acg_library_preparation_items)').all().map(x=>x.name)).toEqual(expect.arrayContaining(['actual_master','binding_json']));
  }finally{db.close();}
 });
});
