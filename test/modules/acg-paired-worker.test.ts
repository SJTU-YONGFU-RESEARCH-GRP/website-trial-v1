import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {describe, expect, it, vi} from 'vitest';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {StorageService} from '../../server/app/storage/storage.ts';
import {ModuleRegistry} from '../../server/app/modules/registry.ts';
import {loadConfig} from '../../server/app/config.ts';
import {WorkerSupervisor} from '../../server/worker/index.ts';

describe('paired worker runtime injection', () => {
 it('dispatches only under the worker fence and rechecks permissions after asynchronous preparation', async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'pair-worker-'));
  const db = new EdaDatabase(path.join(root, 'db')); db.migrate();
  const repos = makeRepositories(db), storage = new StorageService(path.join(root, 'storage'));
  await storage.initialize();
  const owner = repos.users.create({username:'pair-worker-owner',password:'valid test password'}).id;
  const now = new Date().toISOString();
  db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run('run',owner,'request-key-123456','a'.repeat(64),'{}',now);
  for (const kind of ['reference','treatment']) db.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES(?,?,?,'pending',?)").run(kind,'run',kind,now);
  let release!:()=>void;
  const wait = new Promise<void>(resolve => { release = resolve; });
  const prepare = vi.fn(async () => { await wait; return {inputs:[],parameters:{},configurationHash:'a'.repeat(64)}; });
  const worker = new WorkerSupervisor(repos,new ModuleRegistry(),storage,loadConfig().queueConcurrency,10_000,256*1024*1024,null,null,{prepare,artifacts:async()=>[]});
  try {
   await worker.start();
   await vi.waitFor(() => expect(prepare).toHaveBeenCalledTimes(1), {timeout:5000});
   const branch = db.sqlite.prepare("SELECT job_id FROM acg_paired_ibex_branches WHERE id='reference'").get() as {job_id:string};
   repos.users.patch(owner,{allowedModules:['acg']});
   release();
   await vi.waitFor(() => expect(repos.jobs.get(branch.job_id)?.status).toBe('draft'));
   await worker.stop();
   expect(repos.jobs.get(branch.job_id)?.status).toBe('draft');
   expect(db.sqlite.prepare("SELECT status FROM acg_paired_ibex_branches WHERE id='treatment'").get()).toMatchObject({status:'pending'});
  } finally { release(); await worker.stop(); db.close(); await fs.rm(root,{recursive:true,force:true}); }
 });
});
