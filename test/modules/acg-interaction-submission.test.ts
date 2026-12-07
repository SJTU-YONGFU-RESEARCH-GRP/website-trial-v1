import {describe,it,expect,vi,beforeEach,afterEach} from 'vitest';
import Fastify from 'fastify';
import {randomUUID} from 'node:crypto';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {migrations} from '../../server/migrations/index.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
const f=vi.hoisted(()=>({catalog:vi.fn()}));
vi.mock('../../server/modules/acgCellgen/experimentalCatalog.ts',async original=>({...await original<typeof import('../../server/modules/acgCellgen/experimentalCatalog.ts')>(),loadAcgExperimentalCatalog:f.catalog}));
import {registerAcgCellgenRoutes} from '../../server/modules/acgCellgen/routes.ts';
import {AcgWorkflowRepository} from '../../server/modules/acgCellgen/workflowRepository.ts';
import {InteractionSubmissionService} from '../../server/modules/acgCellgen/interactionSubmission.ts';
import {canonical,digest} from '../../server/modules/acgCellgen/interactionSubmissionRepository.ts';
import {CandidateRepository} from '../../server/modules/acgCellgen/candidateRepository.ts';
import {summarizeInteraction} from '../../server/modules/acgCellgen/interactionSummary.ts';
import {CANDIDATE_REPEAT_METRICS} from '../../shared/contracts/acgCandidateRepeat.ts';
const ref={path:'/private',sha256:'a'.repeat(64)};
const cfg={imageDigest:'b'.repeat(64),nativeProfile:ref,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(k=>[k,ref]))};
const catalog=()=>({catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]])});
const payload={idempotencyKey:'interaction-token-0001',cellName:'sky130_inverter',txArrangement:'fold',pinAccessCount:1,pinOffsetPhase:0};
describe('durable four-coordinate submission using the real SQLite queue',()=>{
 let db:EdaDatabase,repos:ReturnType<typeof makeRepositories>,app:ReturnType<typeof Fastify>,owner:string,other:string,headers:Record<string,string>,foreign:Record<string,string>,previous:NodeJS.ProcessEnv;
 beforeEach(()=>{
  previous={...process.env};db=new EdaDatabase(':memory:');db.migrate();repos=makeRepositories(db);
  owner=repos.users.create({username:'matrix-owner',password:'test password',allowedModules:['acg','dtco']}).id;
  other=repos.users.create({username:'matrix-other',password:'test password',allowedModules:['acg','dtco']}).id;
  const session=repos.sessions.create(owner,1),second=repos.sessions.create(other,1);
  headers={'x-session':session.sessionId,'x-csrf-token':session.csrfToken};foreign={'x-session':second.sessionId,'x-csrf-token':second.csrfToken};
  process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS=owner+','+other;process.env.EDA_ACG_EXPERIMENTAL_CATALOG_PATH='/private/catalog';process.env.EDA_ACG_EXPERIMENTAL_CATALOG_SHA256='c'.repeat(64);
  f.catalog.mockResolvedValue(catalog());
  for(const [moduleId,toolId] of [['acg-cellgen','acg-cellgen-podman'],['acg-model-variant','acg-model-python'],['acg-lef-writer','acg-lef-podman'],['acg-pv','acg-pv-podman'],['acg-char-bridge','acg-pex-python'],['acg-char-bridge','acg-char-python']] as const){
   const t=repos.tools.save({toolId,moduleId,adapterId:toolId,adapterVersion:'1',enabled:true,rootPath:null,executablePath:'/bin/true',interpreterPath:null,entryPoint:null,workingDirectory:null,timeoutSeconds:1,maxConcurrency:1,environment:{},environmentNames:[],versionProbeArgv:[]});
   repos.tools.addHealth({id:randomUUID(),toolConfigurationId:t.id,status:'healthy',version:null,checkedAt:new Date().toISOString(),durationMs:0,message:'test',missingDependencies:[],selfTestPassed:true});
  }
  app=Fastify();app.decorateRequest('edaUser',null);app.decorateRequest('edaCsrfHash',null);app.addHook('onRequest',async req=>{const r=repos.sessions.resolve(String(req.headers['x-session']??''));req.edaUser=r?.user??null;req.edaCsrfHash=r?.csrfTokenHash??null;});registerAcgCellgenRoutes(app,repos);
 });
 afterEach(async()=>{vi.restoreAllMocks();await app.close();db.close();process.env=previous;});
 const count=(table:string)=>Number((db.sqlite.prepare('SELECT count(*) n FROM '+table).get() as {n:number}).n);
 const submit=(body:object=payload,h=headers)=>app.inject({method:'POST',url:'/api/acg-cellgen/interaction-workflows',headers:h,payload:body});
 const read=(id:string,h=headers)=>app.inject({method:'GET',url:'/api/acg-cellgen/interaction-workflows/'+id,headers:h});
 it('queues exactly four distinct immutable coordinates, remains cell-level, and GET never writes',async()=>{
  const a=await submit();expect(a.statusCode).toBe(200);const v=a.json().data;
  expect(v.children.map((x:any)=>[x.cellHeightTracks,x.nfetVth0Scale])).toEqual([[7,.95],[7,1.05],[9,.95],[9,1.05]]);
  expect(new Set(v.children.map((x:any)=>x.workflowId)).size).toBe(4);expect(v).toMatchObject({scope:'cell-workflow-2x2',status:'queued',qualified:false,automation:{configured:false},wholeIbex:{status:'pending',interaction:'pending',reproducibility:'pending'}});
  expect((await submit()).json().data.id).toBe(v.id);
  expect((await read(v.id)).json().data).toEqual(v);expect(count('acg_cellgen_workflows')).toBe(4);expect(count('acg_cellgen_stages')).toBe(20);expect(count('jobs')).toBe(0);
 });
 it('resumes only missing slots after partial reservation, including a new service instance',async()=>{
  const original=AcgWorkflowRepository.prototype.reserve;let calls=0;
  const spy=vi.spyOn(AcgWorkflowRepository.prototype,'reserve').mockImplementation(function(...args){if(++calls===2)throw Error('/private/sensitive failure');return original.apply(this,args);});
  const first=(await submit()).json().data;expect(first.status).toBe('partial');expect(first.issues[0]).toMatchObject({code:'CHILD_RESERVATION_INCOMPLETE',retrySameRequest:true});expect(JSON.stringify(first)).not.toContain('/private');
  spy.mockRestore();const resumed=await new InteractionSubmissionService(repos).reserve(owner,payload as any);
  expect(resumed.id).toBe(first.id);expect(resumed.children[0].workflowId).toBe(first.children[0].workflowId);expect(count('acg_cellgen_workflows')).toBe(4);
 });
 it('recovers a reserve-before-bind failure using its stable existing child key',async()=>{
  const original=AcgWorkflowRepository.prototype.reserve;let calls=0;
  const spy=vi.spyOn(AcgWorkflowRepository.prototype,'reserve').mockImplementation(function(...args){const id=original.apply(this,args);if(++calls===1)throw Error('after reserve');return id;});
  const first=(await submit()).json().data;expect(count('acg_cellgen_workflows')).toBe(1);expect(first.status).toBe('partial');spy.mockRestore();
  const before=db.sqlite.prepare('SELECT id FROM acg_cellgen_workflows').get() as {id:string};const next=(await submit()).json().data;
  expect(next.children[0].workflowId).toBe(before.id);expect(count('acg_cellgen_workflows')).toBe(4);
 });
 it('does not create replacements or remaining children after an existing child fails',async()=>{
  const original=AcgWorkflowRepository.prototype.reserve;let calls=0;
  const spy=vi.spyOn(AcgWorkflowRepository.prototype,'reserve').mockImplementation(function(...args){if(++calls===2)throw Error('partial');return original.apply(this,args);});
  const first=(await submit()).json().data;spy.mockRestore();db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='failed' WHERE id=?").run(first.children[0].workflowId);
  const next=(await submit()).json().data;expect(next.status).toBe('failed');expect(next.children[0].workflowId).toBe(first.children[0].workflowId);expect(count('acg_cellgen_workflows')).toBe(1);
 });
 it('cancels existing children durably and prevents future missing reservations',async()=>{
  const original=AcgWorkflowRepository.prototype.reserve;let calls=0;
  const spy=vi.spyOn(AcgWorkflowRepository.prototype,'reserve').mockImplementation(function(...args){if(++calls===2)throw Error('partial');return original.apply(this,args);});
  const first=(await submit()).json().data;spy.mockRestore();
  const cancelled=await app.inject({method:'POST',url:'/api/acg-cellgen/interaction-workflows/'+first.id+'/cancel',headers,payload:{}});
  expect(cancelled.json().data.status).toBe('cancelled');expect((await submit()).json().data.status).toBe('cancelled');expect(count('acg_cellgen_workflows')).toBe(1);
  expect((db.sqlite.prepare('SELECT status FROM acg_cellgen_workflows').get() as any).status).toBe('cancelled');
 });
 it('rejects an unsupported fourth/future combination before any parent or child exists',async()=>{
  const c=catalog();c.entries.delete(9);f.catalog.mockResolvedValue(c);
  expect((await submit()).statusCode).toBe(409);expect(count('acg_interaction_submissions')).toBe(0);expect(count('acg_cellgen_workflows')).toBe(0);
  f.catalog.mockResolvedValue(catalog());expect((await submit({...payload,cellName:'sky130_fd_sc_hd__nand2_2'})).statusCode).toBe(409);expect(count('acg_cellgen_workflows')).toBe(0);
 });
 it('fences owner, CSRF, exact body, and authorization after asynchronous catalog validation',async()=>{
  expect((await submit(payload,{'x-session':headers['x-session'],'x-csrf-token':'bad'})).statusCode).toBe(403);
  expect((await submit({...payload,sourcePath:'/evil'})).statusCode).toBe(400);
  const first=(await submit()).json().data;expect((await read(first.id,foreign)).statusCode).toBe(404);
  f.catalog.mockImplementation(async()=>{process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS=other;return catalog();});
  expect((await submit({...payload,idempotencyKey:'interaction-token-0002'})).statusCode).toBe(403);expect(count('acg_interaction_submissions')).toBe(1);
 });
 it('returns explicit conflict on same-key changed fixed inputs or catalog',async()=>{
  await submit();expect((await submit({...payload,pinOffsetPhase:1})).statusCode).toBe(409);
  f.catalog.mockResolvedValue({...catalog(),catalogSha256:'d'.repeat(64)});
  const changed=await submit();expect(changed.statusCode).toBe(409);expect(changed.json().code).toBe('IDEMPOTENCY_CONFLICT');expect(count('acg_cellgen_workflows')).toBe(4);
 });
 it('fails closed on snapshot or same-owner child-binding tampering',async()=>{
  const first=(await submit()).json().data;
  db.sqlite.prepare('UPDATE acg_interaction_workflows SET request_key=? WHERE submission_id=? AND ordinal=0').run('tampered-stable-key',first.id);
  expect((await read(first.id)).statusCode).toBe(409);
 });
 it('validates ordinal-coordinate uniqueness even with a recomputed snapshot hash',async()=>{
  const first=(await submit()).json().data,row=db.sqlite.prepare('SELECT snapshot_json FROM acg_interaction_submissions WHERE id=?').get(first.id) as {snapshot_json:string};
  const s=JSON.parse(row.snapshot_json);s.points[1]=s.points[0];const bytes=canonical(s);
  db.sqlite.prepare('UPDATE acg_interaction_submissions SET snapshot_json=?,snapshot_sha256=? WHERE id=?').run(bytes,digest(bytes),first.id);
  expect((await read(first.id)).statusCode).toBe(409);
 });
 it('rejects automatic submission without private storage/config or DTCO access before reserving anything',async()=>{
  expect((await submit({...payload,groupId:'configured-group'})).statusCode).toBe(409);
  expect(count('acg_interaction_submissions')).toBe(0);
  repos.users.patch(owner,{allowedModules:['acg']});
  expect((await submit({...payload,groupId:'configured-group'})).statusCode).toBe(403);
  expect(count('acg_cellgen_workflows')).toBe(0);
 });
 it('projects actual downstream phase and IDs with fixed public errors while GET stays read-only',async()=>{
  const v=(await submit()).json().data;
  db.sqlite.prepare("UPDATE acg_interaction_workflows SET phase='blocked',issues_json=? WHERE submission_id=? AND ordinal=0").run(JSON.stringify([{message:'/private/secret token=hidden'}]),v.id);
  const before=db.sqlite.prepare('SELECT * FROM acg_interaction_workflows WHERE submission_id=?').all(v.id);
  const out=(await read(v.id)).json().data;
  expect(out.children[0].automation).toMatchObject({phase:'blocked',candidateId:null,issues:[{code:'AUTOMATIC_HANDOFF_BLOCKED'}]});
  expect(JSON.stringify(out)).not.toContain('/private');expect(JSON.stringify(out)).not.toContain('token=');
  expect(db.sqlite.prepare('SELECT * FROM acg_interaction_workflows WHERE submission_id=?').all(v.id)).toEqual(before);
 });
 // Synthetic saved repeat records test only the read projection, never actual PPA availability.
 it('publishes only an exact slot-bound summary and hides it immediately on cancellation',async()=>{
  const v=(await submit()).json().data,candidates=new CandidateRepository(repos);
  for(const [i,child]of v.children.entries()){
   const candidate=candidates.reserve(owner,{templateId:'template',workflowIds:[child.workflowId],idempotencyKey:'summary-candidate-'+i},{config:ref,retryOf:null,selection:{profile:'sky130-legacy',cells:[]} as any});
   const ids=['first-'+i,'second-'+i],comparison={method:'exact-numeric-kpi',exact:true,nonLibraryLockSha256:ref.sha256,branches:Object.fromEntries(['reference','treatment'].map(b=>[b,Object.fromEntries(CANDIDATE_REPEAT_METRICS.map(k=>[k,{first:b==='reference'?1:i*i,second:b==='reference'?1:i*i,delta:0,exact:true}]))]))};
   db.sqlite.prepare("UPDATE acg_interaction_workflows SET phase='complete',candidate_id=?,repeat_first_run_id=?,repeat_second_run_id=?,result_json=? WHERE submission_id=? AND ordinal=?").run(candidate.id,...ids,JSON.stringify({id:ids[0],candidateId:candidate.id,runIds:ids,status:'completed',reproducibility:'verified',comparison}),v.id,i);
  }
  const service=new InteractionSubmissionService(repos),parent=service.repository.get(owner,v.id)!,slots=service.repository.slots(owner,v.id);
  db.sqlite.prepare('UPDATE acg_interaction_submissions SET summary_json=? WHERE id=?').run(JSON.stringify(summarizeInteraction(parent.snapshot_sha256,slots)),v.id);
  const out=(await read(v.id)).json().data;
  expect(out).toMatchObject({status:'completed',stage:'whole-ibex-summary',qualified:false,wholeIbex:{interaction:'descriptive-available',reproducibility:'verified'},summary:{statisticalValidation:false}});
  db.sqlite.prepare("UPDATE acg_interaction_workflows SET repeat_second_run_id='other' WHERE submission_id=? AND ordinal=0").run(v.id);
  expect((await read(v.id)).json().data.summary).toBeUndefined();
  db.sqlite.prepare('UPDATE acg_interaction_workflows SET repeat_second_run_id=? WHERE submission_id=? AND ordinal=0').run('second-0',v.id);
  const cancelled=await app.inject({method:'POST',url:'/api/acg-cellgen/interaction-workflows/'+v.id+'/cancel',headers,payload:{}});
  expect(cancelled.json().data.status).toBe('cancelled');expect(cancelled.json().data.summary).toBeUndefined();
 });
 it('reports completed cell workflows as awaiting candidate qualification, never whole-chip measured',async()=>{
  const v=(await submit()).json().data;db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='awaiting-qualification'").run();
  const out=(await read(v.id)).json().data;expect(out.status).toBe('awaiting-candidate-qualification');expect(out.wholeIbex.status).toBe('pending');expect(out.qualified).toBe(false);
 });
});

// Upgrade the real previously deployed 023 schema, not only a newly-created database.
it('upgrades deployed 023 in place, preserving existing parent and child keys',()=>{
 const db=new EdaDatabase(':memory:');try{
  db.sqlite.exec('CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,name TEXT NOT NULL,applied_at TEXT NOT NULL) STRICT;');
  for(const migration of migrations.filter(m=>m.version<=23)){
   db.sqlite.exec(migration.sql);db.sqlite.prepare('INSERT INTO schema_migrations VALUES(?,?,?)').run(migration.version,migration.name,new Date().toISOString());
  }
  const repos=makeRepositories(db),owner=repos.users.create({username:'upgrade',password:'test password',allowedModules:['acg']}).id;
  db.sqlite.prepare('INSERT INTO acg_interaction_submissions(id,owner_id,request_key,snapshot_json,snapshot_sha256,created_at) VALUES(?,?,?,?,?,?)').run('retained-parent',owner,'retained-key','{}','a'.repeat(64),'retained-time');
  db.sqlite.prepare('INSERT INTO acg_interaction_workflows(submission_id,ordinal,request_key) VALUES(?,?,?)').run('retained-parent',0,'retained-child-key');
  expect(db.sqlite.prepare('PRAGMA table_info(acg_interaction_workflows)').all()).toHaveLength(4);
  db.migrate();db.migrate();
  expect(db.sqlite.prepare('SELECT request_key,created_at,summary_json FROM acg_interaction_submissions').get()).toEqual({request_key:'retained-key',created_at:'retained-time',summary_json:null});
  expect(db.sqlite.prepare('SELECT request_key,workflow_id,candidate_id,phase,issues_json,result_json FROM acg_interaction_workflows').get()).toEqual({request_key:'retained-child-key',workflow_id:null,candidate_id:null,phase:'cell-workflows',issues_json:'[]',result_json:null});
  expect(db.sqlite.prepare('SELECT version FROM schema_migrations WHERE version=24').all()).toEqual([{version:24}]);
 }finally{db.close();}
});
