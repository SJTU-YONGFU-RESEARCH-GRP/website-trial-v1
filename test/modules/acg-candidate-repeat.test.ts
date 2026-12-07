import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import Fastify from 'fastify';
import {afterEach,describe,expect,it,vi} from 'vitest';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {StorageService} from '../../server/app/storage/storage.ts';
import {registerAcgCellgenRoutes} from '../../server/modules/acgCellgen/routes.ts';
import {AcgPairedIbexRepository} from '../../server/modules/acgCellgen/pairedRepository.ts';
import {CandidateRepeatService,compareCandidateRepeat,candidateRepeatKeys} from '../../server/modules/acgCellgen/candidateRepeat.ts';
import {STAGED_STEPS} from '../../server/modules/acgCellgen/stagedJournal.ts';
const f=vi.hoisted(()=>({candidate:vi.fn(),availability:vi.fn()}));
vi.mock('../../server/modules/acgCellgen/candidateQualification.ts',()=>({resolveQualifiedCandidate:f.candidate}));
vi.mock('../../server/modules/acgCellgen/pairedPlan.ts',async original=>({...await original<typeof import('../../server/modules/acgCellgen/pairedPlan.ts')>(),pairedIbexAvailability:f.availability}));
const h=(s:string)=>createHash('sha256').update(s).digest('hex');
const roots:string[]=[],dbs:EdaDatabase[]=[];
afterEach(async()=>{vi.restoreAllMocks();vi.unstubAllEnvs();for(const db of dbs.splice(0))db.close();for(const root of roots.splice(0))await fs.rm(root,{recursive:true,force:true});});
async function fixture(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'candidate-repeat-'));roots.push(root);const db=new EdaDatabase(':memory:');dbs.push(db);db.migrate();const repos=makeRepositories(db),storage=new StorageService(path.join(root,'storage'));await storage.initialize();
 const owner=repos.users.create({username:'repeat-owner',password:'valid test password',allowedModules:['acg','dtco']}),other=repos.users.create({username:'repeat-other',password:'valid test password',allowedModules:['acg','dtco']});
 const session=repos.sessions.create(owner.id,1),foreign=repos.sessions.create(other.id,1);
 const put=async(name:string,value:string)=>{const file=path.join(root,name);await fs.writeFile(file,value);return {path:file,sha256:h(value)};};
 const a=await put('asset.json','synthetic fixture; no measured qualification'),rtl=await put('top.v','module top; endmodule'),sdc=await put('clock.sdc','create_clock'),rc=await put('rc.tcl','rc');
 const ref={liberty:await put('r.lib','reference'),lef:await put('r.lef','reference')},treat={liberty:await put('t.lib','treatment'),lef:await put('t.lef','treatment')};
 const qual=await put('qualification.json',JSON.stringify({schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:a,sdc,toolchain:a,flow:a,technology:a,gds:a,masterList:a,activity:a},branches:{reference:ref,treatment:treat}}));
 const inputs={common:{rtl:[rtl],top:'top',sdc,rc,activity:a,case:a,technologyLef:a,commonGds:a,toolchain:a,tracks:a,floorplanFixture:a,physicalSupport:a},branches:{reference:ref,treatment:treat}};
 const plan={schemaVersion:'acg.staged-submission-plan.v1' as const,qualificationPlan:qual,inputs},planRef=await put('plan.json',JSON.stringify(plan));
 const manifest=await put('manifest.json','manifest'),verification=await put('verification.json','verification'),context={admission:a,python:a,verifier:a},now=new Date().toISOString();
 const config=await put('config.json',JSON.stringify({schemaVersion:'acg.staged-worker-config.v3',metadata:{},dispatch:{},runRoot:root,resourcePool:a}));
 const checks=['reference','treatment'].flatMap(branch=>['selectedInterface','geometryPhysical','measuredCharacterization','sitePdn'].map(capability=>({branch,capability,status:'pass'})));
 for(const id of ['candidate','different']){
  db.sqlite.prepare("INSERT INTO acg_candidate_preparations(id,owner_id,request_key,request_json,snapshot_json,snapshot_sha256,status,created_at,updated_at) VALUES(?,?,?,?,?,?,'constructed',?,?)").run(id,owner.id,id,'{}','{}',h('snapshot'),now,now);
  const result={candidateManifest:manifest,planRef,qualificationPlanRef:qual,verificationRef:verification,context};
  db.sqlite.prepare("INSERT INTO acg_candidate_qualification(id,candidate_id,owner_id,request_key,status,checks_json,result_json,created_at,updated_at) VALUES(?,?,?,?,'checked',?,?,?,?)").run('q-'+id,id,owner.id,id,JSON.stringify(checks),JSON.stringify(result),now,now);
 }
 // Positive dependency fixtures exercise queue/HTTP mechanics only, never production admission.
 f.candidate.mockReset();f.availability.mockReset();
 f.candidate.mockImplementation(async(_r:unknown,o:string,id:string)=>({available:o===owner.id,candidateId:id,qualificationId:'q-'+id,manifestRef:manifest,planRef,qualificationPlanRef:qual,verificationRef:verification}));
 f.availability.mockResolvedValue({available:true,reasons:[]});
 vi.stubEnv('EDA_ACG_STAGED_CONFIG_PATH',config.path);vi.stubEnv('EDA_ACG_STAGED_CONFIG_SHA256',config.sha256);
 const app=Fastify();app.decorateRequest('edaUser',null);app.decorateRequest('edaCsrfHash',null);app.addHook('onRequest',async req=>{const s=repos.sessions.resolve(String(req.headers['x-session']??''));req.edaUser=s?.user??null;req.edaCsrfHash=s?.csrfTokenHash??null;});registerAcgCellgenRoutes(app,repos,storage);
 const headers=(s=session)=>({'x-session':s.sessionId,'x-csrf-token':s.csrfToken}),service=new CandidateRepeatService(repos,storage);
 const post=(key='repeat-request-key-0001',candidate='candidate',extra={})=>app.inject({method:'POST',url:'/api/acg-cellgen/candidates/'+candidate+'/paired-repeats',headers:headers(),payload:{idempotencyKey:key,...extra}});
 const count=()=>Number((db.sqlite.prepare('SELECT count(*) n FROM acg_paired_ibex_runs').get() as {n:number}).n);
 return {root,db,repos,storage,owner,other,session,foreign,headers,app,post,service,config,plan,planRef,put,count};
}
describe('durable candidate repetition through existing queue',()=>{
 it('registers real POST/GET, creates only two enrolled pairs and preserves pending interaction',async()=>{const x=await fixture();try{
  const r=await x.post();expect(r.statusCode).toBe(200);const q=r.json().data;expect(q).toMatchObject({status:'queued',reproducibility:'pending',interaction:'pending',m2Acceptance:'pending',comparison:null});expect(q.runIds).toHaveLength(2);expect(new Set(q.runIds).size).toBe(2);
  expect(x.count()).toBe(2);expect(x.db.sqlite.prepare('SELECT count(*) n FROM acg_paired_staged_enrollments').get()).toEqual({n:2});expect(x.db.sqlite.prepare('SELECT count(*) n FROM acg_paired_ibex_branches').get()).toEqual({n:4});
  expect((await x.post()).json().data.runIds).toEqual(q.runIds);expect(x.count()).toBe(2);
  const read=await x.app.inject({url:'/api/acg-cellgen/candidates/candidate/paired-repeats/'+q.id,headers:x.headers()});expect(read.json().data).toEqual(q);expect(read.body).not.toContain(x.root);
 }finally{await x.app.close();}});
 it('restores the latest fully reserved repeat by owner and candidate without a browser key',async()=>{
  const x=await fixture();
  const url='/api/acg-cellgen/candidates/candidate/paired-repeats';
  try{
   expect((await x.app.inject({url,headers:x.headers()})).json().data).toBeNull();
   await x.post();
   const newest=(await x.post('repeat-request-key-0002')).json().data;
   expect((await x.app.inject({url,headers:x.headers()})).json().data).toEqual(newest);
   expect((await x.app.inject({url:url.replace('/candidate/','/different/'),headers:x.headers()})).json().data).toBeNull();
   expect((await x.app.inject({url,headers:x.headers(x.foreign)})).statusCode).toBe(404);
   expect(x.count()).toBe(4);
  }finally{await x.app.close();}
 });
 it('recovers slot one after temporary slot-two failure and never replaces failed children',async()=>{const x=await fixture();try{
  const original=AcgPairedIbexRepository.prototype.reserveCandidateStaged,keys=candidateRepeatKeys('recover-request-key-0001');let fail=true;
  vi.spyOn(AcgPairedIbexRepository.prototype,'reserveCandidateStaged').mockImplementation(async function(...args){if(args[1]===keys[1]&&fail){fail=false;throw Error('temporary dependency unavailable /private/secret');}return original.apply(this,args);});
  const first=await x.post('recover-request-key-0001');expect(first.statusCode).toBe(409);expect(first.body).not.toContain('/private/secret');expect(x.count()).toBe(1);
  const one=x.db.sqlite.prepare('SELECT id FROM acg_paired_ibex_runs').get() as {id:string};const second=await x.post('recover-request-key-0001');expect(second.statusCode).toBe(200);expect(second.json().data.runIds[0]).toBe(one.id);expect(x.count()).toBe(2);
  x.db.sqlite.prepare("UPDATE acg_paired_ibex_runs SET status='failed' WHERE id=?").run(one.id);const retry=await x.post('recover-request-key-0001');expect(retry.json().data.status).toBe('failed');expect(retry.json().data.runIds).toEqual(second.json().data.runIds);expect(x.count()).toBe(2);
 }finally{await x.app.close();}});
 it('deduplicates concurrent retries and conflicts on changed candidate',async()=>{const x=await fixture();try{
  const results=await Promise.all([x.post(),x.post()]);expect(results.map(r=>r.statusCode)).toEqual([200,200]);expect(results[0].json().data.runIds).toEqual(results[1].json().data.runIds);expect(x.count()).toBe(2);
  expect((await x.post('repeat-request-key-0001','different')).statusCode).toBe(409);expect(x.count()).toBe(2);
  x.db.sqlite.prepare("UPDATE acg_paired_ibex_runs SET status='cancelled'").run();expect((await x.post()).json().data.status).toBe('cancelled');expect(x.count()).toBe(2);
 }finally{await x.app.close();}});
 it('requires owned candidate, CSRF and exact request shape',async()=>{const x=await fixture();try{
  const url='/api/acg-cellgen/candidates/candidate/paired-repeats',payload={idempotencyKey:'repeat-request-key-0001'};
  expect((await x.app.inject({method:'POST',url,payload})).statusCode).toBe(401);
  expect((await x.app.inject({method:'POST',url,payload,headers:x.headers(x.foreign)})).statusCode).toBe(404);
  expect((await x.app.inject({method:'POST',url,payload,headers:{...x.headers(),'x-csrf-token':'bad'}})).statusCode).toBe(403);
  expect((await x.post(undefined,undefined,{pass:true})).statusCode).toBe(400);expect(x.count()).toBe(0);
  const q=(await x.post()).json().data;
  expect(await x.service.read(x.other.id,'candidate',q.id)).toBeNull();
 }finally{await x.app.close();}});
 it('stops after lost live fence without creating slot two; same key can recover later',async()=>{const x=await fixture();try{
  let live=true;const original=AcgPairedIbexRepository.prototype.reserveCandidateStaged;
  const spy=vi.spyOn(AcgPairedIbexRepository.prototype,'reserveCandidateStaged').mockImplementation(async function(...args){const id=await original.apply(this,args);live=false;return id;});
  await expect(x.service.reserve(x.owner.id,'fence-request-key-0001','candidate',x.config,()=>live)).rejects.toThrow('fence');expect(x.count()).toBe(1);spy.mockRestore();
  expect((await x.service.reserve(x.owner.id,'fence-request-key-0001','candidate',x.config)).runIds[1]).toBeTruthy();expect(x.count()).toBe(2);
 }finally{await x.app.close();}});
});
function numeric(){
 const ref=(name:string)=>({path:'/synthetic/'+name,sha256:h(name)}),plan:any={schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:ref('qualification'),inputs:{common:{sdc:ref('sdc'),commonGds:ref('gds'),rc:ref('rc'),activity:ref('activity'),policy:{exact:true}},branches:{reference:{liberty:ref('r.lib'),lef:ref('r.lef')},treatment:{liberty:ref('t.lib'),lef:ref('t.lef')}}}};
 const rows=()=>['reference','treatment'].map(kind=>({kind,status:'succeeded',errorCode:null,result:{metrics:{wnsNs:-.1,tnsNs:0,powerW:.01,areaUm2:10,irDropV:0,minimumClockPeriodNs:10,fmaxMHz:100},timing:{method:'static-timing-clock-minimum-period',clockName:'clk',periodUnit:'ns',frequencyUnit:'MHz',artifactSha256:h(randomUUID())},provenance:{planSha256:h('plan'),libertySha256:plan.inputs.branches[kind].liberty.sha256,lefSha256:plan.inputs.branches[kind].lef.sha256,sdcSha256:h('sdc'),commonGdsSha256:h('gds')},artifacts:[],stagedFinal:{commonLockSha256:h('lock')},operatingMode:{policy:'same'}}}));
 return {plans:[plan,structuredClone(plan)],branches:[rows(),rows()],scientificRunIds:['first-scientific','second-scientific']} as any;
}
describe('exact numeric repeat comparison (synthetic unit data, no admission)',()=>{
 it('compares all seven KPIs including zero and signed slack; does not compare per-run artifact digest',()=>{const q=compareCandidateRepeat(numeric());expect(q.exact).toBe(true);expect(Object.keys(q.branches.reference)).toHaveLength(7);expect(q.branches.reference.wnsNs).toEqual({first:-.1,second:-.1,delta:0,exact:true});});
 it('rejects even tiny numeric differences without silently adding tolerance',()=>{const x=numeric();x.branches[1][1].result.metrics.powerW+=1e-15;const q=compareCandidateRepeat(x);expect(q.exact).toBe(false);expect(q.branches.treatment.powerW.exact).toBe(false);});
 it.each(['sdc','commonGds','rc','activity','policy'])('rejects changed shared %s',key=>{const x=numeric();x.plans[1].inputs.common[key]={changed:true};expect(()=>compareCandidateRepeat(x)).toThrow('inputs differ');});
 it.each(['libertySha256','lefSha256','sdcSha256','commonGdsSha256','planSha256'])('rejects mismatched actual %s',key=>{const x=numeric();x.branches[1][0].result.provenance[key]=h('different');expect(()=>compareCandidateRepeat(x)).toThrow();});
 it('rejects nonfinite metrics, missing final, duplicate identities and mismatched locks',()=>{for(const change of [(x:any)=>x.branches[1][0].result.metrics.areaUm2=NaN,(x:any)=>delete x.branches[1][0].result.stagedFinal,(x:any)=>x.scientificRunIds[1]=x.scientificRunIds[0],(x:any)=>x.branches[1][0].result.stagedFinal.commonLockSha256=h('other')]){const x=numeric();change(x);expect(()=>compareCandidateRepeat(x)).toThrow();}});
});
// Complete synthetic publication files exercise the real production reader, not a mocked PASS.
async function publish(x:Awaited<ReturnType<typeof fixture>>,id:string,scientificId:string,powerW=.1){
 const now=new Date().toISOString(),db=x.db.sqlite,enrolled=db.prepare('SELECT controller_job_id FROM acg_paired_staged_enrollments WHERE run_id=?').get(id) as {controller_job_id:string},jobId=enrolled.controller_job_id;
 db.prepare("UPDATE jobs SET status='succeeded' WHERE id=?").run(jobId);db.prepare("UPDATE acg_paired_ibex_runs SET status='succeeded' WHERE id=?").run(id);db.prepare("UPDATE acg_paired_ibex_branches SET status='succeeded' WHERE run_id=?").run(id);
 const recipe=await x.put(id+'-recipe.json',JSON.stringify({common:x.plan.inputs.common,branches:x.plan.inputs.branches}));
 const source=await x.put(id+'-run.json',JSON.stringify({runId:scientificId,commonLockSha256:h('same-common-lock'),recipe}));
 db.exec('PRAGMA ignore_check_constraints=ON');
 db.prepare("INSERT INTO acg_paired_staged_runs VALUES(?,?,?,?,?,'finalizing',?,?)").run(id,JSON.stringify(recipe),h('same-common-lock'),JSON.stringify(source),'ppa',now,now);
 for(const stage of STAGED_STEPS)db.prepare("INSERT INTO acg_paired_staged_attempts VALUES(?,?,?,NULL,'verified',?,?,?,?)").run(id,stage,'{}',JSON.stringify({path:'/synthetic/seal',sha256:h(stage)}),JSON.stringify({path:'/synthetic/cleanup',sha256:h('cleanup'+stage)}),now,now);
 const summary:any={schemaVersion:'acg.staged-final-summary.v1',runId:scientificId,sourceRunSha256:source.sha256,recipeSha256:recipe.sha256,commonLockSha256:h('same-common-lock'),stages:STAGED_STEPS.map(stage=>({stage,sealSha256:h(stage),cleanupSha256:h('cleanup'+stage)})),branches:{}};
 const q:any={schemaVersion:'acg.staged-final-publication.v1',serverRunId:id,summary,finalSeal:{artifactId:id+'-seal',sha256:''},branches:{}};
 const files:Record<string,string>={};
 async function artifact(suffix:string,role:string,content:string){
  const aid=id+'-'+suffix,relativePath='jobs/'+jobId+'/artifacts/'+aid,file=await x.storage.safeDestination(relativePath);await fs.writeFile(file,content);files[suffix]=file;
  const a={id:aid,jobId,resultId:null,ownerId:x.owner.id,moduleId:'acg-paired-ibex' as const,stepId:null,role,relativePath,mediaType:'application/octet-stream',sizeBytes:Buffer.byteLength(content),sha256:h(content),visibility:'private' as const,createdAt:now};x.repos.artifacts.insert(a);return {artifactId:aid,role,sha256:a.sha256,sizeBytes:a.sizeBytes};
 }
 for(const kind of ['reference','treatment'] as const){
  const artifacts=[];for(const role of ['gds','def','spef','sta','route-drc-metrics','provenance','shared-lock'])artifacts.push(await artifact(kind+'-'+role,role,role==='sta'?'finish report_clock_min_period\ncore_clk period_min = 10.000000 fmax = 100.000000\n':JSON.stringify({synthetic:true,id,kind,role})));
  q.branches[kind]={jobId,artifacts};summary.branches[kind]={metrics:{wnsNs:-.1,tnsNs:0,powerW,areaUm2:12,irDropV:.01,minimumClockPeriodNs:10,fmaxMHz:100},timing:{method:'static-timing-clock-minimum-period',clockName:'core_clk',artifactSha256:artifacts.find(a=>a.role==='sta')!.sha256},provenance:{libertySha256:x.plan.inputs.branches[kind].liberty.sha256,lefSha256:x.plan.inputs.branches[kind].lef.sha256,commonGdsSha256:x.plan.inputs.common.commonGds.sha256,sdcSha256:x.plan.inputs.common.sdc.sha256},sourceHashes:Object.fromEntries(artifacts.map(a=>[a.role,a.sha256])),operatingMode:{notice:'Synthetic fixture; not actual PPA',activityModel:'scoped',activityPolicySha256:h('same-activity'),fullAsyncModeAvailable:false}};
 }
 q.finalSeal.sha256=(await artifact('seal','staged-final-seal',JSON.stringify({schemaVersion:'acg.fresh-paired-final.v1',scientificStatus:'SCIENTIFIC_PAIR_COMPLETE',result:summary}))).sha256;
 db.prepare('INSERT INTO acg_paired_staged_final_publications(run_id,owner_id,record_json) VALUES(?,?,?)').run(id,x.owner.id,JSON.stringify(q));
 return {q,files,source,recipe};
}
describe('real final-reader aggregation over complete synthetic publications',()=>{
 it('reaches exact completion through real GET while interaction and full acceptance stay pending',async()=>{const x=await fixture();try{
  const r=(await x.post()).json().data;await publish(x,r.runIds[0],'scientific-one');await publish(x,r.runIds[1],'scientific-two');
  const response=await x.app.inject({url:'/api/acg-cellgen/candidates/candidate/paired-repeats/'+r.id,headers:x.headers()});expect(response.statusCode).toBe(200);expect(response.json().data).toMatchObject({status:'completed',reproducibility:'verified',interaction:'pending',m2Acceptance:'pending',comparison:{method:'exact-numeric-kpi',exact:true}});expect(response.body).not.toContain(x.root);
 }finally{await x.app.close();}});
 it('exposes exact KPI deltas from real authenticated finals',async()=>{const x=await fixture();try{
  const r=(await x.post()).json().data;await publish(x,r.runIds[0],'scientific-one');await publish(x,r.runIds[1],'scientific-two',.11);
  const read=await x.service.read(x.owner.id,'candidate',r.id);expect(read).toMatchObject({status:'failed',reproducibility:'failed',code:'REPEAT_KPI_MISMATCH',interaction:'pending'});expect(read?.comparison?.branches.reference.powerW).toMatchObject({first:.1,second:.11,exact:false});
 }finally{await x.app.close();}});
 it('does not mistake missing finals or duplicated scientific source identity for a repeat',async()=>{const x=await fixture();try{
  const r=(await x.post()).json().data;await publish(x,r.runIds[0],'same-scientific');expect((await x.service.read(x.owner.id,'candidate',r.id))?.reproducibility).toBe('pending');
  await publish(x,r.runIds[1],'same-scientific');expect(await x.service.read(x.owner.id,'candidate',r.id)).toMatchObject({reproducibility:'failed',code:'REPEAT_INPUT_MISMATCH'});
 }finally{await x.app.close();}});
 it('keeps a tampered scientific run binding unavailable rather than trusting distinct summary strings',async()=>{const x=await fixture();try{
  const r=(await x.post()).json().data;await publish(x,r.runIds[0],'scientific-one');const second=await publish(x,r.runIds[1],'scientific-two');await fs.writeFile(second.source.path,'{}');
  expect((await x.service.read(x.owner.id,'candidate',r.id))?.reproducibility).toBe('pending');
 }finally{await x.app.close();}});
});
