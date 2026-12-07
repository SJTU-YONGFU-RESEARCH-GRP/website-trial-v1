import { describe, expect, it, vi } from 'vitest';
import Fastify from 'fastify';
import { EdaDatabase } from '../../server/app/db/database.ts';
import { makeRepositories } from '../../server/app/db/repositories.ts';
import { registerAcgCellgenRoutes } from '../../server/modules/acgCellgen/routes.ts';

describe('paired owner read routes', () => {
 it('requires both permissions and hides other owners and raw failures', async () => {
  const db = new EdaDatabase(':memory:'); db.migrate(); const repos = makeRepositories(db);
  const owner = repos.users.create({username:'paired-owner',password:'test password',allowedModules:['acg','dtco']});
  const other = repos.users.create({username:'paired-other',password:'test password',allowedModules:['acg','dtco']});
  const restricted = repos.users.create({username:'paired-restricted',password:'test password',allowedModules:['acg']});
  db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'failed',?)").run('pair',owner.id,'key','a'.repeat(64),'{}','today');
  db.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,error_json,created_at) VALUES(?,?,'reference','failed',?,?)").run('branch','pair',JSON.stringify({code:'TOOL_CRASH',message:'/private/file'}),'today');
  const app=Fastify();app.decorateRequest('edaUser',null);app.addHook('onRequest',async req=>{req.edaUser=req.headers['x-owner']==='anonymous'?null:req.headers['x-owner']==='other'?other:req.headers['x-owner']==='restricted'?restricted:owner;});registerAcgCellgenRoutes(app,repos);
  try {
   const own=await app.inject({method:'GET',url:'/api/acg-cellgen/paired-runs'});expect(own.statusCode).toBe(200);expect(own.json().data[0].branches[0]).toMatchObject({status:'failed',errorCode:'TOOL_CRASH',result:null});expect(own.body).not.toContain('/private');
   expect((await app.inject({method:'GET',url:'/api/acg-cellgen/paired-runs/pair',headers:{'x-owner':'other'}})).statusCode).toBe(404);
   expect((await app.inject({method:'GET',url:'/api/acg-cellgen/paired-runs',headers:{'x-owner':'restricted'}})).statusCode).toBe(403);
   expect((await app.inject({method:'GET',url:'/api/acg-cellgen/paired-runs',headers:{'x-owner':'anonymous'}})).statusCode).toBe(401);
   const original=repos.users.get.bind(repos.users);let calls=0;const spy=vi.spyOn(repos.users,'get').mockImplementation(id=>{const user=original(id);return ++calls===1 ? user : user ? {...user,enabled:false} : user;});
   expect((await app.inject({method:'GET',url:'/api/acg-cellgen/paired-runs'})).statusCode).toBe(403);spy.mockRestore();
  } finally {await app.close();db.close();}
 });
});
