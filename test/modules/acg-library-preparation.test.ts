import {describe,it,expect,vi} from 'vitest';
import * as inputs from '../../server/modules/acgCellgen/candidateWorkflowInputs.ts';
import * as assembly from '../../server/modules/acgCellgen/researchLibraryAssembly.ts';
import {mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {LibraryPreparation} from '../../server/modules/acgCellgen/libraryPreparation.ts';
import type {AcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import type {StorageService} from '../../server/app/storage/storage.ts';
const ref={path:'/private/config',sha256:'a'.repeat(64)};
const cfg={imageDigest:'b'.repeat(64),nativeProfile:ref,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(k=>[k,ref]))};
const catalog={catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]])} as unknown as AcgExperimentalCatalog;
const settings={scale:1 as const,pinAccessCount:1 as const,pinOffsetPhase:0 as const,arrangement:'fold' as const,nativeProfiles:{}};
function fixture(){const db=new EdaDatabase(':memory:');db.migrate();const repos=makeRepositories(db);const owner=repos.users.create({username:'library-test',password:'valid test password',allowedModules:['acg','dtco']}).id;const dir=mkdtempSync(join(tmpdir(),'library-test-'));const file=join(dir,'manifest.json');const content=JSON.stringify({schemaVersion:'acg.research-library-manifest.v1',height:7,items:[{master:'sky130_inverter_w2_0',function:'INV',selector:'inverter'},{master:'seq',function:'DFF',selector:'unsupported'}]});writeFileSync(file,content);const manifest={path:file,sha256:createHash('sha256').update(content).digest('hex')};const api=new LibraryPreparation(repos,{} as StorageService,()=>true);return {db,repos,owner,dir,manifest,api};}
describe('durable research library preparation',()=>{
 it('reserves once, tracks supported work while blocked, freezes settings and cancels children',async()=>{const f=fixture();try{const key='library-test-key-001';const id=await f.api.create(f.owner,key,f.manifest,catalog,settings);expect(await f.api.create(f.owner,key,f.manifest,catalog,settings)).toBe(id);await expect(f.api.create(f.owner,key,f.manifest,catalog,{...settings,scale:.95})).rejects.toThrow(/conflict/);await f.api.tick(f.owner,id,catalog,()=>true);const p=f.api.get(f.owner,id)!;expect(p.preparation.status).toBe('blocked');const child=p.items.find(i=>i.master==='sky130_inverter_w2_0')!;expect(child.status).toBe('running');expect(p.items.find(i=>i.master==='seq')?.status).toBe('unsupported');expect(f.api.workflows.stages(f.owner,String(child.workflow_id))).toHaveLength(5);await f.api.tick(f.owner,id,catalog,()=>true);expect(f.api.get(f.owner,id)?.items.find(i=>i.master==='sky130_inverter_w2_0')?.workflow_id).toBe(child.workflow_id);f.api.cancel(f.owner,id);expect(f.api.get(f.owner,id)?.preparation.status).toBe('cancelled');expect(f.api.workflows.get(f.owner,String(child.workflow_id))?.status).toBe('cancelled');}finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}});
 it('resumes a stopped preparation once under the original request identity',async()=>{
  const f=fixture();
  try{
   const key='resumable-library-001';
   const id=await f.api.create(f.owner,key,f.manifest,catalog,settings);
   await f.api.tick(f.owner,id,catalog,()=>true);
   const child=f.api.get(f.owner,id)!.items.find(i=>i.workflow_id)!;
   f.api.fail(f.owner,id);
   expect(()=>f.api.retryStoppedPreparation(f.owner,id)).toThrow(/failed children/);
   // Represent a sibling that already passed matching before the coordinator stopped.
   f.db.sqlite.prepare("UPDATE acg_library_preparation_items SET status='complete' WHERE preparation_id=? AND master='seq'").run(id);
   f.api.retryStoppedPreparation(f.owner,id);
   expect(await f.api.create(f.owner,key,f.manifest,catalog,settings)).toBe(id);
   await f.api.tick(f.owner,id,catalog,()=>true);
   const items=f.api.get(f.owner,id)!.items;
   expect(items.find(i=>i.master==='seq')?.status).toBe('complete');
   const next=items.find(i=>i.master===child.master)!;
   expect(next.status).toBe('running');
   expect(next.workflow_id).not.toBe(child.workflow_id);
   expect(f.api.workflows.get(f.owner,String(child.workflow_id))?.status).toBe('cancelled');
   f.api.fail(f.owner,id);
   expect(()=>f.api.retryStoppedPreparation(f.owner,id)).toThrow(/ineligible/);
  }finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}
 });
 it('recovers only the timed-out characterization once and preserves completed siblings',async()=>{
  const f=fixture();
  try{
   const id=await f.api.create(f.owner,'library-timeout-recovery-01',f.manifest,catalog,settings);
   await f.api.tick(f.owner,id,catalog,()=>true);
   const child=String(f.api.get(f.owner,id)!.items.find(i=>i.workflow_id)!.workflow_id);
   const job=f.repos.jobs.createDraft(f.owner,'acg-char-bridge','run','test',{schemaVersion:'eda.input-manifest.v1',files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:new Date().toISOString()});
   const db=f.db.sqlite;
   db.prepare("UPDATE acg_library_preparation_items SET status='complete' WHERE preparation_id=? AND master='seq'").run(id);
   db.prepare("UPDATE acg_library_preparation_items SET status='failed',issue='Child workflow failed or unavailable' WHERE workflow_id=?").run(child);
   db.prepare("UPDATE acg_cellgen_workflows SET status='failed' WHERE id=?").run(child);
   db.prepare("UPDATE acg_cellgen_stages SET status='failed',job_id=? WHERE workflow_id=? AND kind='char-bridge'").run(job.id,child);
   db.prepare("INSERT INTO job_steps(id,job_id,ordinal,step_key,name,status,progress) VALUES ('timeout-step',?,0,'pex','test','failed',0)").run(job.id);
   const fail=(code:string,retryable:boolean)=>db.prepare("UPDATE jobs SET status='failed',error_json=? WHERE id=?").run(JSON.stringify({type:'timeout',code,retryable,stepId:'timeout-step'}),job.id);
   fail('TOOL_TIMEOUT',true);
   expect(f.api.canRetryCharacterizationTimeout(f.owner,id)).toBe(false);
   db.prepare("UPDATE job_steps SET step_key='char-bridge' WHERE job_id=?").run(job.id);
   fail('TOOL_TIMEOUT',false);
   expect(f.api.canRetryCharacterizationTimeout(f.owner,id)).toBe(false);
   fail('INVALID_OUTPUT',true);
   expect(()=>f.api.retryStoppedPreparation(f.owner,id)).toThrow(/ineligible/);
   fail('TOOL_TIMEOUT',true);
   expect(f.api.canRetryCharacterizationTimeout(f.owner,id)).toBe(true);
   f.api.retryStoppedPreparation(f.owner,id);
   expect(f.api.get(f.owner,id)?.items.find(i=>i.master==='seq')?.status).toBe('complete');
   await f.api.tick(f.owner,id,catalog,()=>true);
   expect(f.api.get(f.owner,id)?.items.find(i=>i.master!=='seq')?.workflow_id).not.toBe(child);
   expect(()=>f.api.retryStoppedPreparation(f.owner,id)).toThrow(/ineligible/);
  }finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}
 });
 it('rejects lost worker fence and rolls back a reservation when binding fails',async()=>{const f=fixture();try{const id=await f.api.create(f.owner,'library-test-key-002',f.manifest,catalog,settings);await expect(f.api.tick(f.owner,id,catalog,()=>false)).rejects.toThrow(/ownership/);expect(f.api.get(f.owner,id)?.items.every(i=>i.status==='pending')).toBe(true);const ident=(await import('../../server/modules/acgCellgen/experimentalCatalog.ts')).experimentalIdentity(catalog,7,1);expect(()=>f.api.workflows.reserve(f.owner,'library-reserve-key-001',ident,ref.sha256,catalog.catalogSha256,{guard:()=>{},bind:()=>{throw Error('lost');}})).toThrow('lost');expect(f.db.sqlite.prepare('SELECT count(*) AS n FROM acg_cellgen_workflows').get()).toMatchObject({n:0});f.api.cancel(f.owner,id);await f.api.tick(f.owner,id,catalog,()=>true);expect(f.db.sqlite.prepare('SELECT count(*) AS n FROM acg_cellgen_workflows').get()).toMatchObject({n:0});}finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}});
 it('requires both permissions on creation, including retries',async()=>{const f=fixture();try{const id=await f.api.create(f.owner,'library-test-key-003',f.manifest,catalog,settings);expect(id).toBeTruthy();f.db.sqlite.prepare("UPDATE users SET allowed_modules_json=? WHERE id=?").run(JSON.stringify(['acg']),f.owner);await expect(f.api.create(f.owner,'library-test-key-003',f.manifest,catalog,settings)).rejects.toThrow(/authorization/);}finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}});
 it('does not write after lost ownership during artifact verification',async()=>{const f=fixture();try{const id=await f.api.create(f.owner,'library-test-key-004',f.manifest,catalog,settings);await f.api.tick(f.owner,id,catalog,()=>true);const child=f.api.get(f.owner,id)!.items.find(i=>i.workflow_id)!;f.db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='awaiting-qualification' WHERE id=?").run(String(child.workflow_id));let live=true;const spy=vi.spyOn(inputs,'resolveCandidateWorkflowInputs').mockImplementation(async()=>{live=false;return {cells:[{masterName:child.master}]} as any;});await expect(f.api.tick(f.owner,id,catalog,()=>live)).rejects.toThrow(/ownership/);expect(f.api.get(f.owner,id)!.items.find(i=>i.workflow_id)?.status).toBe('running');spy.mockRestore();}finally{vi.restoreAllMocks();f.db.close();rmSync(f.dir,{recursive:true,force:true});}});
 it('hands only completed owned workflows and frozen profiles to real assembly boundary',async()=>{const f=fixture();try{const id=await f.api.create(f.owner,'library-test-key-005',f.manifest,catalog,{...settings,assembly:{expectedSite:'research',outputParent:f.dir,gds:{python:ref,sources:[],timeoutMs:1}}});await expect(f.api.assemble(f.owner,id,()=>true)).rejects.toThrow(/unavailable/);await f.api.tick(f.owner,id,catalog,()=>true);const p=f.api.get(f.owner,id)!;const child=p.items.find(i=>i.workflow_id)!;f.db.sqlite.prepare("UPDATE acg_library_preparation_items SET workflow_id=?,status='complete' WHERE preparation_id=? AND master='seq'").run(String(child.workflow_id),id);f.db.sqlite.prepare("UPDATE acg_library_preparation_items SET status='complete' WHERE preparation_id=?").run(id);f.db.sqlite.prepare("UPDATE acg_library_preparations SET status='ready-for-assembly' WHERE id=?").run(id);const extra=f.api.workflows.reserve(f.owner,'library-extra-workflow-001',(await import('../../server/modules/acgCellgen/experimentalCatalog.ts')).experimentalIdentity(catalog,7,1),ref.sha256,catalog.catalogSha256);f.db.sqlite.prepare("UPDATE acg_library_preparation_items SET workflow_id=? WHERE preparation_id=? AND master='seq'").run(extra,id);const spy=vi.spyOn(assembly,'assembleOwnedResearchLibrary').mockResolvedValue({status:'constructed',eligible:false,manifest:ref} as any);await f.api.assemble(f.owner,id,()=>true);expect(spy.mock.calls[0][2]).toMatchObject({ownerId:f.owner,workflowIds:[extra,child.workflow_id],requiredMasters:['seq',child.master],nativeProfiles:{}});expect(f.api.get(f.owner,id)?.preparation.status).toBe('constructed');spy.mockRestore();}finally{vi.restoreAllMocks();f.db.close();rmSync(f.dir,{recursive:true,force:true});}});
 it('cancels a pending assembly before it can publish constructed state',async()=>{const f=fixture();try{const id=await f.api.create(f.owner,'library-test-key-006',f.manifest,catalog,{...settings,assembly:{expectedSite:'research',outputParent:f.dir,gds:{python:ref,sources:[],timeoutMs:1}}});await f.api.tick(f.owner,id,catalog,()=>true);const p=f.api.get(f.owner,id)!;const child=p.items.find(i=>i.workflow_id)!;const extra=f.api.workflows.reserve(f.owner,'library-extra-workflow-002',(await import('../../server/modules/acgCellgen/experimentalCatalog.ts')).experimentalIdentity(catalog,7,1),ref.sha256,catalog.catalogSha256);f.db.sqlite.prepare("UPDATE acg_library_preparation_items SET workflow_id=?,status='complete' WHERE preparation_id=? AND master='seq'").run(extra,id);f.db.sqlite.prepare("UPDATE acg_library_preparation_items SET status='complete' WHERE preparation_id=?").run(id);f.db.sqlite.prepare("UPDATE acg_library_preparations SET status='ready-for-assembly' WHERE id=?").run(id);let release!:()=>void;const wait=new Promise<void>(r=>{release=r;});const spy=vi.spyOn(assembly,'assembleOwnedResearchLibrary').mockImplementation(async()=>{await wait;return {status:'constructed',eligible:false,manifest:ref} as any;});const promise=f.api.assemble(f.owner,id,()=>true);f.api.cancel(f.owner,id);release();await expect(promise).rejects.toThrow(/fence/);expect(f.api.view(f.owner,id)?.status).toBe('cancelled');spy.mockRestore();}finally{vi.restoreAllMocks();f.db.close();rmSync(f.dir,{recursive:true,force:true});}});
 it('runs the coordinator tick with server-bound catalog',async()=>{const f=fixture();try{const id=await f.api.create(f.owner,'library-test-key-007',f.manifest,catalog,settings);const {LibraryPreparationCoordinator}=await import('../../server/modules/acgCellgen/libraryPreparationCoordinator.ts');const c=new LibraryPreparationCoordinator(f.api,async()=>catalog,()=>true);await c.tickAll();expect(f.api.view(f.owner,id)?.status).toBe('blocked');expect(f.api.view(f.owner,id)?.items.some(i=>i.childWorkflowId)).toBe(true);}finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}});
 it('reuses a verified catalog within one tick and retries a failed load for the next preparation',async()=>{
  const f=fixture();
  try {
   for(const key of ['catalog-retry-first','catalog-retry-second','catalog-retry-third']){
    await f.api.create(f.owner,key,f.manifest,catalog,settings);
   }
   const load=vi.fn(async()=>catalog).mockRejectedValueOnce(new Error('Transient catalog read'));
   const {LibraryPreparationCoordinator}=await import('../../server/modules/acgCellgen/libraryPreparationCoordinator.ts');
   const failures=vi.fn();
   const coordinator=new LibraryPreparationCoordinator(f.api,load,()=>true,failures);
   await coordinator.tickAll();
   expect(load).toHaveBeenCalledTimes(2);
   expect(failures.mock.calls).toEqual([[{preparationId:expect.any(String),stage:'catalog',message:'Transient catalog read'}]]);
   const failed=f.db.sqlite.prepare("SELECT count(*) n FROM acg_library_preparations WHERE assembly_json IS NOT NULL").get();
   expect(failed?.n).toBe(1);
   await coordinator.tickAll();
   expect(load).toHaveBeenCalledTimes(3);
  } finally { f.db.close();rmSync(f.dir,{recursive:true,force:true}); }
 });
 it('does not let terminal blocked records starve later work and records assembly failure',async()=>{const f=fixture();try{
  for(let n=0;n<9;n++){const id=await f.api.create(f.owner,`blocked-record-${String(n).padStart(4,'0')}`,f.manifest,catalog,settings);f.db.sqlite.prepare("UPDATE acg_library_preparations SET status='blocked' WHERE id=?").run(id);f.db.sqlite.prepare("UPDATE acg_library_preparation_items SET status='unsupported' WHERE preparation_id=?").run(id);}
  const id=await f.api.create(f.owner,'later-work-record-0001',f.manifest,catalog,settings);const {LibraryPreparationCoordinator}=await import('../../server/modules/acgCellgen/libraryPreparationCoordinator.ts');const c=new LibraryPreparationCoordinator(f.api,async()=>catalog,()=>true);await c.tickAll();expect(f.api.get(f.owner,id)?.items.some(i=>i.workflow_id)).toBe(true);
  const ready=await f.api.create(f.owner,'assembly-failure-record',f.manifest,catalog,{...settings,assembly:{expectedSite:'research',outputParent:f.dir,gds:{python:ref,sources:[],timeoutMs:1}}});f.db.sqlite.prepare("UPDATE acg_library_preparations SET status='ready-for-assembly' WHERE id=?").run(ready);await c.tickAll();expect(f.api.get(f.owner,ready)?.preparation.status).toBe('blocked');expect(String(f.api.get(f.owner,ready)?.preparation.assembly_json)).toContain('Library assembly failed');
 }finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}});

 it('makes catalog drift visible without leaking errors or retrying indefinitely',async()=>{const f=fixture();try{
  const id=await f.api.create(f.owner,'catalog-drift-record-01',f.manifest,catalog,settings);let loads=0;const changed={...catalog,catalogSha256:'d'.repeat(64)};const {LibraryPreparationCoordinator}=await import('../../server/modules/acgCellgen/libraryPreparationCoordinator.ts');const c=new LibraryPreparationCoordinator(f.api,async()=>{loads++;return changed;},()=>true);await c.tickAll();expect(f.api.view(f.owner,id)).toMatchObject({status:'blocked',issue:'Library preparation could not verify its configured inputs or artifacts.'});await c.tickAll();expect(loads).toBe(1);
 }finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}});

 it('dispatches distinct frozen catalog entries and rejects a produced wrong master',async()=>{const f=fixture();try{
  const data=JSON.stringify({schemaVersion:'acg.research-library-manifest.v1',height:7,items:[{master:'m_a',function:'A',selector:'cell_a'},{master:'m_b',function:'B',selector:'cell_b'}]});writeFileSync(f.manifest.path,data);const manifest={...f.manifest,sha256:createHash('sha256').update(data).digest('hex')};
  const c={...catalog,cells:new Map([['cell_a',{id:'cell_a',master:'m_a',function:'A',subckt:'sub_a',height:7,ref,config:cfg}],['cell_b',{id:'cell_b',master:'m_b',function:'B',subckt:'sub_b',height:7,ref,config:cfg}]])} as unknown as AcgExperimentalCatalog;
  const id=await f.api.create(f.owner,'catalog-entry-test-0001',manifest,c,settings);await f.api.tick(f.owner,id,c,()=>true);const rows=f.api.get(f.owner,id)!.items;expect(rows.map(x=>x.status)).toEqual(['running','running']);expect(rows.map(x=>JSON.parse(String(f.api.workflows.get(f.owner,String(x.workflow_id))?.identity_json)).identity.cellName)).toEqual(['sub_a','sub_b']);
  const {experimentalSnapshotMatches}=await import('../../server/modules/acgCellgen/experimentalBootstrap.ts');const snapshot=JSON.parse(String(f.api.workflows.get(f.owner,String(rows[0].workflow_id))?.identity_json));expect(experimentalSnapshotMatches(c,snapshot)).toBe(true);expect(experimentalSnapshotMatches(c,{...snapshot,configSha256:'0'.repeat(64)})).toBe(false);
  const first=rows[0];f.db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='awaiting-qualification' WHERE id=?").run(String(first.workflow_id));vi.spyOn(inputs,'resolveCandidateWorkflowInputs').mockResolvedValue({cells:[{masterName:'wrong'}]} as any);await f.api.tick(f.owner,id,c,()=>true);expect(f.api.get(f.owner,id)!.items[0].status).toBe('failed');
 }finally{vi.restoreAllMocks();f.db.close();rmSync(f.dir,{recursive:true,force:true});}});
 it('cancels already reserved children on fatal catalog drift',async()=>{const f=fixture();try{const id=await f.api.create(f.owner,'catalog-drift-after-reserve',f.manifest,catalog,settings);await f.api.tick(f.owner,id,catalog,()=>true);const child=f.api.get(f.owner,id)!.items.find(i=>i.workflow_id)!;const {LibraryPreparationCoordinator}=await import('../../server/modules/acgCellgen/libraryPreparationCoordinator.ts');await new LibraryPreparationCoordinator(f.api,async()=>({...catalog,catalogSha256:'d'.repeat(64)}),()=>true).tickAll();expect(f.api.view(f.owner,id)?.status).toBe('blocked');expect(f.api.workflows.get(f.owner,String(child.workflow_id))?.status).toBe('cancelled');
  expect(f.api.get(f.owner,id)?.items.find(i=>i.master===child.master)?.status).toBe('cancelled');
  expect(f.api.view(f.owner,id)?.items.find(i=>i.master==='seq')?.status).toBe('unsupported');
  f.db.sqlite.prepare("UPDATE acg_library_preparation_items SET status='running',issue=NULL WHERE preparation_id=? AND master=?").run(id,String(child.master));
  expect(f.api.view(f.owner,id)?.items.find(i=>i.master===child.master)).toMatchObject({status:'cancelled',childWorkflowId:child.workflow_id});
  }finally{f.db.close();rmSync(f.dir,{recursive:true,force:true});}});

});
