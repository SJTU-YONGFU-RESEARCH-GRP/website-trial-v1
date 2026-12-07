import {describe,it,expect} from 'vitest';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {enqueuePipelineChild} from '../../server/modules/dtco/preparedModuleJob.ts';
import {PairedIbexCoordinator} from '../../server/modules/acgCellgen/pairedCoordinator.ts';
import {AcgPairedIbexRepository} from '../../server/modules/acgCellgen/pairedRepository.ts';

function setup(){
 const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db);
 const owner=repos.users.create({username:'pair-owner',password:'valid test password'}).id;
 const other=repos.users.create({username:'pair-other',password:'valid test password'}).id;
 const repo=new AcgPairedIbexRepository(repos,{} as never),now=new Date().toISOString();
 // Seed only the journal: production reservation cannot admit an unqualified library.
 db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run('run',owner,'request-key-123456','a'.repeat(64),'{}',now);
 for(const kind of ['reference','treatment'])db.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES(?,?,?,'pending',?)").run(kind,'run',kind,now);
 return {db,repos,owner,other,repo};
}
describe('paired Ibex journal fences',()=>{
 it('allocates each owned branch once and retains a partial failure',()=>{
  const {db,repos,owner,other,repo}=setup();
  expect(repo.claim(other,'run','reference')).toBeNull();
  const first=repo.claim(owner,'run','reference')!,second=repo.claim(owner,'run','treatment')!;
  expect(first.jobId).not.toBe(second.jobId);expect(repo.claim(owner,'run','reference')).toBeNull();
  db.sqlite.prepare("UPDATE jobs SET status='failed',error_json=? WHERE id=?").run(JSON.stringify({code:'TOOL_CRASH'}),first.jobId);
  repo.sync(owner,'run');expect(repo.get(owner,'run')?.status).toBe('running');
  expect(repo.branches(owner,'run').find(x=>x.kind==='reference')).toMatchObject({status:'failed',job_id:first.jobId});
  expect(repo.branches(owner,'run').find(x=>x.kind==='treatment')).toMatchObject({status:'preparing',job_id:second.jobId});
  expect(repos.jobs.get(second.jobId)?.status).toBe('draft');db.close();
 });
 it('fences cancellation, including drafts and repeated claims',()=>{
  const {db,owner,other,repo}=setup();const branch=repo.claim(owner,'run','reference')!;
  repo.cancel(other,'run');expect(repo.get(owner,'run')?.status).toBe('running');
  repo.cancel(owner,'run');expect(repo.get(owner,'run')?.status).toBe('cancelled');
  expect(repo.claim(owner,'run','treatment')).toBeNull();expect(repo.branches(owner,'run').every(x=>x.status==='cancelled')).toBe(true);
  expect(repo.branches(owner,'run').find(x=>x.kind==='reference')?.job_id).toBe(branch.jobId);db.close();
 });
 it('terminally records missing successful-child evidence without changing the child',async()=>{
  const {db,repos,owner,repo}=setup();const branch=repo.claim(owner,'run','reference')!;
  db.sqlite.prepare("UPDATE jobs SET status='succeeded' WHERE id=?").run(branch.jobId);
  const runtime={prepare:async()=>{throw new Error('missing frozen native inputs');},artifacts:async()=>{throw new Error('missing retained evidence');}};
  const coordinator=new PairedIbexCoordinator(repo,{} as never,{} as never,runtime,()=>true);
  await coordinator.tick(owner,'run');
  expect(repo.branches(owner,'run').find(x=>x.kind==='reference')).toMatchObject({status:'failed'});
  expect(repos.jobs.get(branch.jobId)?.status).toBe('succeeded');
  expect(repo.get(owner,'run')?.status).toBe('failed');db.close();
 });

 it('rechecks both permissions and cancellation atomically at enqueue',()=>{
  const {db,repos,owner,repo}=setup();const branch=repo.claim(owner,'run','reference')!;
  db.sqlite.prepare("UPDATE jobs SET status='ready' WHERE id=?").run(branch.jobId);
  repos.users.patch(owner,{allowedModules:['acg']});
  expect(()=>enqueuePipelineChild(repos,branch.jobId)).toThrow(/authorization/);
  expect(repos.jobs.get(branch.jobId)?.status).toBe('ready');
  repos.users.patch(owner,{allowedModules:['acg','dtco']});repo.cancel(owner,'run');
  expect(()=>enqueuePipelineChild(repos,branch.jobId)).toThrow(/cancelled/);
  expect(repos.jobs.get(branch.jobId)?.status).toBe('ready');db.close();
 });

 it('does not prepare or enqueue after permission is revoked during asynchronous preparation',async()=>{
  const {db,repos,owner,repo}=setup();const branch=repo.claim(owner,'run','reference')!;
  let release!:()=>void,entered!:()=>void;
  const waiting=new Promise<void>(resolve=>{release=resolve;}),started=new Promise<void>(resolve=>{entered=resolve;});
  const runtime={prepare:async()=>{entered();await waiting;return {inputs:[],parameters:{},configurationHash:'a'.repeat(64)};},artifacts:async()=>[]};
  const coordinator=new PairedIbexCoordinator(repo,{} as never,{} as never,runtime,()=>true);
  const ticking=coordinator.tick(owner,'run');await started;repos.users.patch(owner,{allowedModules:['acg']});release();await ticking;
  expect(repos.jobs.get(branch.jobId)?.status).toBe('draft');
  expect(repo.branches(owner,'run').find(x=>x.kind==='reference')?.status).toBe('preparing');db.close();
 });

});
