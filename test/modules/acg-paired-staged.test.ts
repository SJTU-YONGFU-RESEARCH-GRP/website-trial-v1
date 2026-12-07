import {migration017} from '../../server/migrations/017_staged_schema_compat.ts';
import {describe,it,expect,vi,afterEach} from 'vitest';
import {mkdtempSync,mkdirSync,rmSync,readFileSync,writeFileSync,symlinkSync,existsSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {AcgPairedIbexRepository} from '../../server/modules/acgCellgen/pairedRepository.ts';
import {readPairedRun} from '../../server/modules/acgCellgen/pairedReadModel.ts';
import {StagedJournal} from '../../server/modules/acgCellgen/stagedJournal.ts';
import {runStagedDiagnostic} from '../../server/modules/acgCellgen/stagedDiagnosticHarness.ts';
import {StagedCoordinator,type StagedRuntime} from '../../server/modules/acgCellgen/stagedCoordinator.ts';
const hash='a'.repeat(64),ref={path:'/internal/evidence',sha256:hash};
const tempRoots:string[]=[];afterEach(()=>{for(const root of tempRoots.splice(0))rmSync(root,{recursive:true,force:true});});
function setup(){
 const root=mkdtempSync(path.join(tmpdir(),'staged-journal-'));tempRoots.push(root);mkdirSync(path.join(root,'00-rtl-map'));
 const runRef={path:path.join(root,'run.json'),sha256:hash},bytes=Buffer.from('seal\n'),candidate={path:path.join(root,'00-rtl-map','verified.json'),sha256:createHash('sha256').update(bytes).digest('hex'),bytesBase64:bytes.toString('base64')};
 const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db);
 const owner=repos.users.create({username:'stage-owner',password:'valid test password'}).id;
 const other=repos.users.create({username:'stage-other',password:'valid test password'}).id;
 const pair=new AcgPairedIbexRepository(repos,{} as never);
 db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run('run',owner,'0123456789abcdef',hash,'{}',new Date().toISOString());
 let fence=true;const journal=new StagedJournal(pair,()=>fence);
 const runtime:StagedRuntime={initialize:vi.fn(async()=>({recipe:ref,commonLockSha256:hash,run:runRef})),prepare:vi.fn(async()=>({intent:ref,lease:ref})),dispatch:vi.fn(async()=>{}),requestCancel:vi.fn(async()=>{}),verifyCleanup:vi.fn(async()=>ref),verifyStage:vi.fn(async()=>candidate)};
 return {db,repos,owner,other,pair,journal,runtime,runRef,candidate,loseFence:()=>{fence=false;}};
}
describe('paired staged bridge',()=>{
 it('repairs an older migration 014 without losing existing staged data',()=>{const x=setup();x.db.sqlite.exec('DROP TABLE acg_paired_staged_enrollments; DELETE FROM schema_migrations WHERE version=16');x.db.migrate();expect(x.db.sqlite.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='acg_paired_staged_enrollments'").get()).toBeTruthy();expect(x.journal.enroll(x.owner,'run')).toBe(true);x.db.sqlite.exec('DELETE FROM schema_migrations WHERE version=16');x.db.migrate();expect(x.db.sqlite.prepare('SELECT count(*) AS n FROM acg_paired_staged_enrollments').get()).toEqual({n:1});expect(x.repos.jobs.recoverRunning()).toBe(0);x.db.close();});
 it('upgrades old 014 rows and accepts finalization and intent-only attempts',()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.journal.begin(x.owner,'run','rtl-map',ref,ref);x.db.sqlite.exec(`CREATE TABLE old_runs (run_id TEXT PRIMARY KEY REFERENCES acg_paired_ibex_runs(id),recipe_json TEXT NOT NULL,common_lock_sha256 TEXT NOT NULL,run_ref_json TEXT NOT NULL,current_stage TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('ready','attempted','cancel_pending','cancelled_clean','blocked')),created_at TEXT NOT NULL,updated_at TEXT NOT NULL) STRICT; INSERT INTO old_runs SELECT * FROM acg_paired_staged_runs; CREATE TABLE old_attempts (run_id TEXT NOT NULL REFERENCES old_runs(run_id),stage TEXT NOT NULL,intent_json TEXT NOT NULL,lease_json TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('attempted','verified','failed_clean','cancelled_clean')),seal_json TEXT,cleanup_json TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,PRIMARY KEY(run_id,stage)) STRICT; INSERT INTO old_attempts SELECT * FROM acg_paired_staged_attempts; DROP TABLE acg_paired_staged_attempts; DROP TABLE acg_paired_staged_runs; ALTER TABLE old_runs RENAME TO acg_paired_staged_runs; ALTER TABLE old_attempts RENAME TO acg_paired_staged_attempts;`);const beforeRun=x.db.sqlite.prepare('SELECT * FROM acg_paired_staged_runs').all(),beforeAttempt=x.db.sqlite.prepare('SELECT * FROM acg_paired_staged_attempts').all();x.db.transaction(()=>x.db.sqlite.exec(migration017.sql));expect(x.db.sqlite.prepare('SELECT * FROM acg_paired_staged_runs').all()).toEqual(beforeRun);expect(x.db.sqlite.prepare('SELECT * FROM acg_paired_staged_attempts').all()).toEqual(beforeAttempt);expect(x.db.sqlite.prepare("SELECT count(*) AS n FROM sqlite_master WHERE type='index' AND tbl_name IN ('acg_paired_staged_runs','acg_paired_staged_attempts')").get()).toEqual({n:2});expect(x.journal.attempt(x.owner,'run','rtl-map')?.lease_json).toBe(JSON.stringify(ref));x.db.sqlite.prepare("UPDATE acg_paired_staged_attempts SET lease_json=NULL WHERE run_id='run'").run();x.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='finalizing' WHERE run_id='run'").run();expect(x.db.sqlite.prepare('PRAGMA foreign_key_check').all()).toEqual([]);x.db.close();});
 it('runs exactly five verified stages through the real journal and stops before CTS',async()=>{const x=setup();const names=['rtl-map','initial-placement','repair','floorplan','placement'];x.runtime.verifyStage=vi.fn(async(_owner,_id,stage)=>{const index=names.indexOf(stage);const folder=path.join(path.dirname(x.runRef.path),`${String(index).padStart(2,'0')}-${stage}`);mkdirSync(folder,{recursive:true});const bytes=Buffer.from(`seal ${stage}\n`);return {path:path.join(folder,'verified.json'),sha256:createHash('sha256').update(bytes).digest('hex'),bytesBase64:bytes.toString('base64')};});const result=await runStagedDiagnostic(x.journal,new StagedCoordinator(x.journal,x.runtime),x.owner,'run');expect(result.status).toBe('FIVE_STAGE_DIAGNOSTIC_ONLY');expect(result.stages.map(s=>s.stage)).toEqual(names);expect(x.runtime.dispatch).toHaveBeenCalledTimes(5);expect(x.journal.get(x.owner,'run')).toMatchObject({state:'ready',current_stage:'cts'});x.db.close();});
 it('finalizes only a fenced authorized finalizing run and suppresses any published record',async()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='finalizing' WHERE run_id='run'").run();const finalizer={finalize:vi.fn(async()=> 'unavailable' as const)};const coordinator=new StagedCoordinator(x.journal,x.runtime,finalizer);await coordinator.tick(x.owner,'run');expect(finalizer.finalize).toHaveBeenCalledOnce();x.db.sqlite.prepare('INSERT INTO acg_paired_staged_final_publications VALUES(?,?,?)').run('run',x.owner,'invalid');await coordinator.tick(x.owner,'run');expect(finalizer.finalize).toHaveBeenCalledOnce();expect(x.journal.enroll(x.owner,'run')).toBe(false);expect(x.journal.begin(x.owner,'run','rtl-map',ref)).toBe(false);x.journal.requestCancel(x.owner,'run');expect(x.journal.get(x.owner,'run')?.state).toBe('finalizing');x.pair.cancel(x.owner,'run');expect(x.pair.get(x.owner,'run')?.status).toBe('queued');expect(x.runtime.dispatch).not.toHaveBeenCalled();x.db.close();});
 it('serves a later ready pair when eight older pairs await publication',async()=>{
  const x=setup();
  try{
   const insert=x.db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)");
   for(let i=0;i<9;i++){
    const id='pair-'+i;
    insert.run(id,x.owner,'request-key-'+i,hash,'{}','2026-01-01');
    expect(x.journal.enroll(x.owner,id)).toBe(true);
    if(i<8){
     x.journal.initialize(x.owner,id,ref,hash,x.runRef);
     x.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET current_stage='ppa',state='finalizing' WHERE run_id=?").run(id);
    }
   }
   x.db.sqlite.exec("UPDATE acg_paired_staged_enrollments SET created_at='2026-01-01'");
   const finalizer={finalize:vi.fn(async()=> 'unavailable' as const)};
   const coordinator=new StagedCoordinator(x.journal,x.runtime,finalizer);
   await coordinator.tickAll();
   expect(finalizer.finalize).toHaveBeenCalledTimes(8);
   expect(x.runtime.dispatch).not.toHaveBeenCalled();
   await coordinator.tickAll();
   expect(x.runtime.dispatch).toHaveBeenCalledWith(x.owner,'pair-8','rtl-map');
   expect(x.journal.get(x.owner,'pair-8')?.current_stage).toBe('initial-placement');
   x.pair.cancel(x.owner,'pair-0');
   expect(x.journal.get(x.owner,'pair-0')?.state).toBe('cancelled_clean');
   vi.spyOn(x.pair,'authorized').mockReturnValue(false);
   await coordinator.tick(x.owner,'pair-1');
   expect(x.journal.get(x.owner,'pair-1')?.state).toBe('cancelled_clean');
   expect(x.pair.get(x.owner,'pair-1')?.status).toBe('cancelled');
  }finally{x.db.close();}
 });
 it('does not finalize after losing worker authority',async()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET state='finalizing' WHERE run_id='run'").run();const finalizer={finalize:vi.fn(async()=> 'unavailable' as const)};x.loseFence();await new StagedCoordinator(x.journal,x.runtime,finalizer).tick(x.owner,'run');expect(finalizer.finalize).not.toHaveBeenCalled();x.db.close();});
 it('is disabled with no runtime and isolates the owner',async()=>{const x=setup();await new StagedCoordinator(x.journal,null).tick(x.owner,'run');expect(x.journal.get(x.owner,'run')).toBeNull();expect(x.journal.initialize(x.other,'run',ref,hash,x.runRef)).toBe(false);x.db.close();});
 it('reserves staged ownership before asynchronous initialization and prevents legacy claims',()=>{const x=setup();x.db.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES('b','run','reference','pending',?)").run(new Date().toISOString());expect(x.journal.enroll(x.owner,'run')).toBe(true);expect(x.pair.claim(x.owner,'run','reference')).toBeNull();expect(x.journal.enroll(x.other,'run')).toBe(false);x.db.close();});
 it('generic worker cannot claim a queued staged controller',()=>{const x=setup();expect(x.journal.enroll(x.owner,'run')).toBe(true);const entry=x.db.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get('run') as {controller_job_id:string};x.repos.jobs.start(entry.controller_job_id);expect(x.repos.jobs.claim('acg-paired-ibex')).toBeNull();expect(x.repos.jobs.get(entry.controller_job_id)?.status).toBe('queued');x.db.close();});
 it('tracks the real controller job through launch and verified failure',()=>{const x=setup();expect(x.journal.enroll(x.owner,'run')).toBe(true);const entry=x.db.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get('run') as {controller_job_id:string};expect(x.repos.jobs.get(entry.controller_job_id)).toMatchObject({ownerId:x.owner,status:'ready'});x.journal.initialize(x.owner,'run',ref,hash,x.runRef);expect(x.journal.begin(x.owner,'run','rtl-map',ref)).toBe(true);expect(x.repos.jobs.get(entry.controller_job_id)?.status).toBe('running');expect(x.pair.get(x.owner,'run')?.status).toBe('running');x.journal.finish(x.owner,'run','rtl-map',ref,null);expect(x.repos.jobs.get(entry.controller_job_id)?.status).toBe('failed');x.db.close();});
 it('reports missing paired final evidence once and rechecks after coordinator restart',async()=>{
  const x=setup();
  try{
   x.journal.enroll(x.owner,'run');
   x.journal.initialize(x.owner,'run',ref,hash,x.runRef);
   x.db.sqlite.prepare("UPDATE acg_paired_staged_runs SET current_stage='ppa',state='finalizing' WHERE run_id='run'").run();
   const finalizer={finalize:vi.fn(async()=> 'unavailable' as const)};
   for(let i=0;i<2;i++)await new StagedCoordinator(x.journal,x.runtime,finalizer).tick(x.owner,'run');
   const run=await readPairedRun(x.repos,undefined,x.owner,'run');
   expect(run?.stagedProgress?.events?.map(e=>[e.stage,e.outcome])).toEqual([['ppa','final-evidence-unavailable']]);
   expect(run?.stagedProgress?.state).toBe('finalizing');
   expect(finalizer.finalize).toHaveBeenCalledTimes(2);
   for(const outcome of ['registry-unavailable','registry-unavailable','unavailable'] as const){
    await new StagedCoordinator(x.journal,x.runtime,{finalize:async()=>outcome}).tick(x.owner,'run');
   }
   const updated=await readPairedRun(x.repos,undefined,x.owner,'run');
   expect(updated?.stagedProgress?.events?.map(e=>e.outcome)).toEqual([
    'final-evidence-unavailable','final-registry-unavailable','final-evidence-unavailable']);
   for(const roles of [['power','latch'],['power','latch'],['latch']] as const){
    await new StagedCoordinator(x.journal,x.runtime,{finalize:async()=>({missingInputs:[...roles]})}).tick(x.owner,'run');
   }
   const pending=await readPairedRun(x.repos,undefined,x.owner,'run');
   expect(pending?.stagedProgress?.events?.slice(3).map(event=>event.missingInputs)).toEqual([['power','latch'],['latch']]);
   expect(x.runtime.dispatch).not.toHaveBeenCalled();
  }finally{x.db.close();}
 });
 it('records a preparation failure once across restarts and resumes the same stage',async()=>{
  const x=setup();
  try{
   x.journal.enroll(x.owner,'run');
   const prepare=vi.mocked(x.runtime.prepare);
   prepare.mockRejectedValueOnce(Error('private preparation detail')).mockRejectedValueOnce(Error('private preparation detail'));
   for(let i=0;i<2;i++)await expect(new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run')).rejects.toThrow('private preparation detail');
   const read=async()=>(await readPairedRun(x.repos,undefined,x.owner,'run'))!.stagedProgress!;
   const waiting=await read();
   expect(waiting.state).toBe('ready');
   expect(waiting.events?.map(e=>e.outcome)).toEqual(['prepare-failed']);
   expect(JSON.stringify(waiting)).not.toContain('private preparation detail');
   expect(x.runtime.dispatch).not.toHaveBeenCalled();
   await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run');
   expect((await read()).events?.map(e=>e.outcome)).toEqual(['prepare-failed','started','verified']);
   expect(x.runtime.dispatch).toHaveBeenCalledTimes(1);
  }finally{x.db.close();}
 });
 it('publishes the enrolled controller log across a restart without dispatching a completed stage again',async()=>{
  const x=setup();x.journal.enroll(x.owner,'run');
  await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run');
  x.runtime.dispatch=vi.fn(async()=>{throw Error('private native failure');});
  x.runtime.verifyStage=vi.fn(async()=>{throw Error('absent checkpoint');});
  await expect(new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run')).rejects.toThrow('private native failure');
  const result=await readPairedRun(x.repos,undefined,x.owner,'run');
  const progress=result!.stagedProgress!;
  expect(progress).toMatchObject({state:'blocked',currentStage:'initial-placement',stages:[
   {stage:'rtl-map',status:'verified'},{stage:'initial-placement',status:'failed_clean'}]});
  expect(progress.events?.map(event=>event.outcome)).toEqual(['started','verified','started','dispatch-failed']);
  const entry=x.db.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get('run')!;
  const events=x.repos.jobs.events(String(entry.controller_job_id)).filter(log=>log.payload?.runId==='run');
  expect(events.map(event=>event.message)).toEqual(['Starting rtl-map','rtl-map · Checkpoint verified',
   'Starting initial-placement','initial-placement · Native dispatch failed and the stage output could not be verified']);
  expect(events[1].payload?.checkpointSha256).toBe(x.candidate.sha256);
  expect(JSON.stringify(events)).not.toContain('private native failure');
  expect(await readPairedRun(x.repos,undefined,x.other,'run')).toBeNull();
  expect(x.runtime.dispatch).toHaveBeenCalledTimes(1);
  const {createEdaApp}=await import('../../server/app/app.ts');
  const {loadConfig}=await import('../../server/app/config.ts');
  const app=await createEdaApp({database:x.db,config:loadConfig({NODE_ENV:'test',EDA_STORAGE_ROOT:path.dirname(x.runRef.path)}),startWorkers:false,serveFrontend:false,logger:false});
  try {
   const login=await app.inject({method:'POST',url:'/api/auth/login',payload:{username:'stage-owner',password:'valid test password'}});
   const cookie=login.cookies.map(c=>c.name+'='+c.value).join('; ');
   const response=await app.inject({method:'GET',url:'/api/acg-cellgen/paired-runs/run',headers:{cookie}});
   expect(response.statusCode).toBe(200);
   expect(response.json().data.stagedProgress.events).toEqual(progress.events);
   expect((await app.inject({method:'GET',url:'/api/acg-cellgen/paired-runs/run'})).statusCode).toBe(401);
   expect((await app.inject({method:'GET',url:'/api/jobs/'+entry.controller_job_id,headers:{cookie}})).statusCode).toBe(404);
  } finally {await app.close();}
 });
 it('cancels the enrolled controller before initialization without starting work',()=>{const x=setup();x.journal.enroll(x.owner,'run');const entry=x.db.sqlite.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get('run') as {controller_job_id:string};x.pair.cancel(x.owner,'run');expect(x.repos.jobs.get(entry.controller_job_id)?.status).toBe('cancelled');expect(x.pair.get(x.owner,'run')?.status).toBe('cancelled');x.db.close();});
 it('refuses staged enrollment after a legacy branch was claimed',()=>{const x=setup();x.db.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES('b','run','reference','preparing',?)").run(new Date().toISOString());expect(x.journal.enroll(x.owner,'run')).toBe(false);x.db.close();});
 it('persists exactly one attempt and advances only after verified cleanup and seal',async()=>{const x=setup(),c=new StagedCoordinator(x.journal,x.runtime);await c.tick(x.owner,'run');expect(x.runtime.dispatch).toHaveBeenCalledOnce();expect(readFileSync(x.candidate.path,'utf8')).toBe('seal\n');expect(x.journal.attempt(x.owner,'run','rtl-map')).toMatchObject({state:'verified'});expect(x.journal.get(x.owner,'run')).toMatchObject({state:'ready',current_stage:'initial-placement'});expect(x.journal.begin(x.owner,'run','rtl-map',ref,ref)).toBe(false);x.db.close();});
 it('records an intent-only attempt before dispatch owns a lease',()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);expect(x.journal.begin(x.owner,'run','rtl-map',ref)).toBe(true);expect(x.journal.attempt(x.owner,'run','rtl-map')).toMatchObject({state:'attempted',lease_json:null});x.db.close();});
 it('terminalizes a rejected launch only after affirmative cleanup evidence',async()=>{const x=setup();x.runtime.dispatch=vi.fn(async()=>{throw Error('prelaunch rejected');});x.runtime.verifyStage=vi.fn(async()=>{throw Error('no result');});await expect(new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run')).rejects.toThrow('prelaunch rejected');expect(x.runtime.verifyCleanup).toHaveBeenCalledOnce();expect(x.journal.attempt(x.owner,'run','rtl-map')?.state).toBe('failed_clean');x.db.close();});
 it('retains an attempted run when contention has no no-process proof',async()=>{const x=setup();x.runtime.dispatch=vi.fn(async()=>{throw Error('resource contention');});x.runtime.verifyCleanup=vi.fn(async()=>{throw Error('no cleanup proof');});const error=await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run').catch(e=>e);expect(error).toBeInstanceOf(AggregateError);expect(error.message).toContain('resource contention');expect(error.message).toContain('no cleanup proof');expect(error.errors.map((e:Error)=>e.message)).toEqual(['resource contention','no cleanup proof']);expect(x.journal.attempt(x.owner,'run','rtl-map')?.state).toBe('attempted');expect(x.runtime.verifyStage).not.toHaveBeenCalled();x.db.close();});
 it('does not redispatch after restart when cleanup is unknown',async()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.journal.begin(x.owner,'run','rtl-map',ref,ref);x.runtime.verifyCleanup=vi.fn(async()=>{throw Error('live group');});await expect(new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run')).rejects.toThrow('live group');expect(x.runtime.dispatch).not.toHaveBeenCalled();expect(x.journal.get(x.owner,'run')?.state).toBe('attempted');x.db.close();});
 it('keeps cancellation pending until cleanup and does not publish a seal',async()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.journal.begin(x.owner,'run','rtl-map',ref,ref);x.pair.cancel(x.owner,'run');expect(x.journal.get(x.owner,'run')?.state).toBe('cancel_pending');await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run');expect(x.journal.get(x.owner,'run')?.state).toBe('cancelled_clean');expect(x.journal.attempt(x.owner,'run','rtl-map')).toMatchObject({state:'cancelled_clean',seal_json:null});expect(x.runtime.dispatch).not.toHaveBeenCalled();expect(existsSync(x.candidate.path)).toBe(false);x.db.close();});
 it('does not start after authorization or fence changes during preparation',async()=>{const x=setup();x.runtime.prepare=vi.fn(async()=>{x.loseFence();return {intent:ref,lease:ref};});await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run');expect(x.runtime.dispatch).not.toHaveBeenCalled();expect(x.journal.attempt(x.owner,'run','rtl-map')).toBeNull();x.db.close();});
 it('records revocation during dispatch as cancellation after cleanup',async()=>{const x=setup();let permitted=true;vi.spyOn(x.pair,'authorized').mockImplementation(()=>permitted);x.runtime.dispatch=vi.fn(async()=>{permitted=false;await new Promise(r=>setTimeout(r,300));});await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run');expect(x.runtime.requestCancel).toHaveBeenCalledOnce();expect(x.journal.get(x.owner,'run')?.state).toBe('cancelled_clean');expect(x.pair.get(x.owner,'run')?.status).toBe('cancelled');expect(x.journal.attempt(x.owner,'run','rtl-map')?.seal_json).toBeNull();x.db.close();});
 it('catches revocation even when dispatch ends before the monitor tick',async()=>{const x=setup();let permitted=true;vi.spyOn(x.pair,'authorized').mockImplementation(()=>permitted);x.runtime.dispatch=vi.fn(async()=>{permitted=false;});await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run');expect(x.journal.get(x.owner,'run')?.state).toBe('cancelled_clean');expect(x.runtime.verifyStage).not.toHaveBeenCalled();x.db.close();});
 it('records revocation during stage verification as cancellation',async()=>{const x=setup();let permitted=true;vi.spyOn(x.pair,'authorized').mockImplementation(()=>permitted);x.runtime.verifyStage=vi.fn(async()=>{permitted=false;return x.candidate;});await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run');expect(x.journal.get(x.owner,'run')?.state).toBe('cancelled_clean');expect(x.pair.get(x.owner,'run')?.status).toBe('cancelled');expect(x.journal.attempt(x.owner,'run','rtl-map')?.seal_json).toBeNull();x.db.close();});
 it('terminates a ready run on revocation without requiring process cleanup',async()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);vi.spyOn(x.pair,'authorized').mockReturnValue(false);await new StagedCoordinator(x.journal,x.runtime).tick(x.owner,'run');expect(x.journal.get(x.owner,'run')?.state).toBe('cancelled_clean');expect(x.pair.get(x.owner,'run')?.status).toBe('cancelled');expect(x.runtime.verifyCleanup).not.toHaveBeenCalled();x.db.close();});
 it('exposes owner-scoped stage status without evidence paths',async()=>{const x=setup();expect((await readPairedRun(x.repos,undefined,x.owner,'run'))?.stagedProgress).toBeUndefined();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.journal.begin(x.owner,'run','rtl-map',ref,ref);const result=await readPairedRun(x.repos,undefined,x.owner,'run');expect(result?.stagedProgress).toEqual({state:'attempted',currentStage:'rtl-map',stages:[{stage:'rtl-map',status:'attempted'}]});expect(JSON.stringify(result)).not.toContain('/internal/evidence');expect(await readPairedRun(x.repos,undefined,x.other,'run')).toBeNull();x.db.close();});
 it('reconciles an identical seal left before database commit',()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.journal.begin(x.owner,'run','rtl-map',ref,ref);writeFileSync(x.candidate.path,'seal\n');expect(x.journal.finish(x.owner,'run','rtl-map',ref,x.candidate)).toBe(true);expect(x.journal.attempt(x.owner,'run','rtl-map')?.state).toBe('verified');x.db.close();});
 it('rejects different and symlinked existing seals without advancing',()=>{for(const symlink of [false,true]){const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.journal.begin(x.owner,'run','rtl-map',ref,ref);if(symlink)symlinkSync('/dev/null',x.candidate.path);else writeFileSync(x.candidate.path,'different');expect(()=>x.journal.finish(x.owner,'run','rtl-map',ref,x.candidate)).toThrow();expect(x.journal.attempt(x.owner,'run','rtl-map')?.state).toBe('attempted');x.db.close();}});
 it('rejects a forged seal path or content before publication',()=>{const x=setup();x.journal.initialize(x.owner,'run',ref,hash,x.runRef);x.journal.begin(x.owner,'run','rtl-map',ref,ref);expect(()=>x.journal.finish(x.owner,'run','rtl-map',ref,{...x.candidate,path:x.runRef.path})).toThrow();expect(()=>x.journal.finish(x.owner,'run','rtl-map',ref,{...x.candidate,bytesBase64:Buffer.from('forged').toString('base64')})).toThrow();expect(existsSync(x.candidate.path)).toBe(false);expect(x.journal.get(x.owner,'run')?.state).toBe('attempted');x.db.close();});
 it('rejects a different immutable staged identity',()=>{const x=setup();expect(x.journal.initialize(x.owner,'run',ref,hash,x.runRef)).toBe(true);expect(()=>x.journal.initialize(x.owner,'run',{...ref,sha256:'b'.repeat(64)},hash,x.runRef)).toThrow(/conflict/);x.db.close();});
});
