import {describe,it,expect,vi,beforeEach,afterEach} from 'vitest';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {InteractionSubmissionRepository} from '../../server/modules/acgCellgen/interactionSubmissionRepository.ts';
import {AcgWorkflowRepository} from '../../server/modules/acgCellgen/workflowRepository.ts';
import {CandidateRepository} from '../../server/modules/acgCellgen/candidateRepository.ts';
import {CandidateQualificationRepository} from '../../server/modules/acgCellgen/candidateQualificationRepository.ts';
import {CandidateRepeatService,candidateRepeatKeys} from '../../server/modules/acgCellgen/candidateRepeat.ts';
import {InteractionAdvancement,interactionChildKeys,cancelInteractionChildren} from '../../server/modules/acgCellgen/interactionAdvancement.ts';
const f=vi.hoisted(()=>({config:vi.fn(),selection:vi.fn()}));
vi.mock('../../server/modules/acgCellgen/candidateConfig.ts',()=>({loadCandidateConfiguration:f.config}));
vi.mock('../../server/modules/acgCellgen/candidateWorkflowInputs.ts',()=>({resolveCandidateWorkflowInputs:f.selection}));
const ref={path:'/server/fixed',sha256:'a'.repeat(64)},coordinates=['h7-v095','h7-v105','h9-v095','h9-v105'] as const;
describe('same-worker interaction advancement using durable existing child repositories',()=>{
 let db:EdaDatabase,repos:ReturnType<typeof makeRepositories>,owner:string,parent:string,parents:InteractionSubmissionRepository,live:boolean;
 const storage={} as any;
 beforeEach(()=>{
  db=new EdaDatabase(':memory:');db.migrate();repos=makeRepositories(db);owner=repos.users.create({username:'advance',password:'test password',allowedModules:['acg','dtco']}).id;live=true;
  parents=new InteractionSubmissionRepository(repos);const fixed={cellName:'sky130_inverter' as const,txArrangement:'fold' as const,pinAccessCount:1 as const,pinOffsetPhase:0 as const};
  const points=coordinates.map((coordinate,i)=>({coordinate,height:(i<2?7:9) as 7|9,scale:(i%2?1.05:.95) as .95|1.05,configSha256:ref.sha256,identity:{profile:'sky130-legacy' as const,cellName:fixed.cellName,variables:{cell_height_tracks:(i<2?7:9) as 7|9,vth0Scale:i%2?1.05:.95,pin_access_count:1 as const,pin_offset_phase:0 as const,tx_arrangement:'fold' as const},controls:{cell_height_tracks:'supported',vth0Scale:'supported',pin_access_count:'supported',pin_offset_phase:'supported',tx_arrangement:'supported'} as any,imageDigest:ref.sha256,nativeProfileSha256:ref.sha256,sourceHashes:{source:ref.sha256}}}));
  parent=parents.reserve(owner,'interaction-test-0001',{fixed,points,catalogSha256:ref.sha256,automation:{groupId:'group',templates:Object.fromEntries(coordinates.map(k=>[k,'template'])) as any,candidateConfigRef:ref,stagedConfigRef:ref}}).id;
  const workflows=new AcgWorkflowRepository(repos);for(const slot of parents.slots(owner,parent)){const p=points[slot.ordinal];workflows.reserve(owner,slot.request_key,p.identity,p.configSha256,ref.sha256);}parents.recover(owner,parent);
  db.sqlite.prepare("UPDATE acg_cellgen_workflows SET status='awaiting-qualification'").run();
  f.config.mockResolvedValue({templates:[{id:'template',profile:'sky130-legacy',nativeProfiles:{}}]});f.selection.mockResolvedValue({profile:'sky130-legacy',cells:[],variables:{},unappliedControls:[]});
 });
 afterEach(()=>{vi.restoreAllMocks();db.close();});
 const tick=()=>new InteractionAdvancement(repos,storage,()=>live).tick();
 const candidates=()=>db.sqlite.prepare('SELECT * FROM acg_candidate_preparations ORDER BY id').all() as any[];
 it('reserves four independent candidates and recovers reserve-before-bind without duplicates',async()=>{
  const original=CandidateRepository.prototype.reserve;let thrown=false;const spy=vi.spyOn(CandidateRepository.prototype,'reserve').mockImplementation(function(...args){const row=original.apply(this,args);if(!thrown){thrown=true;throw Error('crash after durable reserve');}return row;});
  await tick();expect(candidates()).toHaveLength(4);spy.mockRestore();db.sqlite.prepare("UPDATE acg_interaction_workflows SET phase='candidate' WHERE ordinal=0").run();await tick();
  expect(candidates()).toHaveLength(4);expect(parents.slots(owner,parent).every(s=>s.candidate_id)).toBe(true);
 });
 it('automatically binds the existing qualification and refuses missing evidence',async()=>{
  await tick();db.sqlite.prepare("UPDATE acg_candidate_preparations SET status='constructed'").run();await tick();
  expect(db.sqlite.prepare('SELECT count(*) n FROM acg_candidate_qualification').get()).toEqual({n:4});
  db.sqlite.prepare("UPDATE acg_candidate_qualification SET status='checked',checks_json='[]'").run();const reserve=vi.spyOn(CandidateRepeatService.prototype,'reserve');await tick();
  expect(reserve).not.toHaveBeenCalled();expect(parents.slots(owner,parent).every(s=>s.phase==='blocked')).toBe(true);
 });
 it('shows the saved qualification action only on its own blocked coordinate',async()=>{
  await tick();db.sqlite.prepare("UPDATE acg_candidate_preparations SET status='constructed'").run();await tick();
  const slot=parents.slots(owner,parent)[0];
  const action='Measure the minimum high gate pulse width for research_7t_latch_n_v1.';
  const checks=[{branch:'treatment',capability:'measuredCharacterization',status:'missing',code:'CHARACTERIZATION_COVERAGE_INCOMPLETE',action}];
  db.sqlite.prepare("UPDATE acg_candidate_qualification SET status='checked',checks_json=? WHERE id=?").run(JSON.stringify(checks),slot.qualification_id);
  await tick();
  const rows=parents.view(owner,parent)!.children;
  expect(rows[0].automation.issues).toEqual([{code:'AUTOMATIC_HANDOFF_BLOCKED',message:'Research library: '+action}]);
  expect(rows.slice(1).every(row=>row.automation.issues.length===0)).toBe(true);
  expect(rows[0].automation.repeatFirstRunId).toBeNull();
 });
 it('cancels a child created before binding when parent cancels during async validation',async()=>{
  f.selection.mockImplementation(async()=>{db.sqlite.prepare('UPDATE acg_interaction_submissions SET cancel_requested=1 WHERE id=?').run(parent);return {profile:'sky130-legacy',cells:[]};});
  await tick();expect(candidates()).toHaveLength(0);
  db.sqlite.prepare('UPDATE acg_interaction_submissions SET cancel_requested=0').run();f.selection.mockResolvedValue({profile:'sky130-legacy',cells:[]});
  const original=CandidateRepository.prototype.reserve;vi.spyOn(CandidateRepository.prototype,'reserve').mockImplementation(function(...args){const row=original.apply(this,args);db.sqlite.prepare('UPDATE acg_interaction_submissions SET cancel_requested=1').run();return row;});
  await tick();expect(candidates()).toHaveLength(1);expect(candidates()[0].status).toBe('cancelled');expect(parents.slots(owner,parent)[0].candidate_id).toBeNull();
 });
 it('does no reserve, bind or cancellation after fence loss during await',async()=>{
  const cancel=vi.spyOn(CandidateRepository.prototype,'cancel');f.selection.mockImplementation(async()=>{live=false;return {profile:'sky130-legacy',cells:[]};});await tick();
  expect(candidates()).toHaveLength(0);expect(parents.slots(owner,parent).every(s=>s.phase==='cell-workflows'&&s.candidate_id===null)).toBe(true);expect(cancel).not.toHaveBeenCalled();
 });
 it('automatically reserves repeats only after eight checks and reuses both runs on reentry',async()=>{
  await tick();db.sqlite.prepare("UPDATE acg_candidate_preparations SET status='constructed'").run();await tick();
  const checks=['reference','treatment'].flatMap(branch=>['selectedInterface','geometryPhysical','measuredCharacterization','sitePdn'].map(capability=>({branch,capability,status:'pass'})));
  db.sqlite.prepare("UPDATE acg_candidate_qualification SET status='checked',checks_json=?").run(JSON.stringify(checks));
  const value=(candidateId:string,ids:string[])=>({id:ids[0],candidateId,runIds:ids,runs:ids.map(id=>({id,status:'queued'})),status:'queued',reproducibility:'pending',interaction:'pending',m2Acceptance:'pending',comparison:null,code:null}) as any;
  const reserve=vi.spyOn(CandidateRepeatService.prototype,'reserve').mockImplementation(async(o,key,candidate)=>{const keys=candidateRepeatKeys(key),ids=keys.map(k=>'run-'+k);keys.forEach((k,i)=>db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run(ids[i],o,k,ref.sha256,'{}',new Date().toISOString()));return value(candidate,ids);});
  const read=vi.spyOn(CandidateRepeatService.prototype,'read').mockImplementation(async(_o,candidate,first)=>value(candidate,[first,first.replace('run-cr1_','run-cr2_')]));
  await tick();expect(reserve).toHaveBeenCalledTimes(4);expect(parents.slots(owner,parent).every(s=>s.phase==='repeat'&&s.repeat_second_run_id)).toBe(true);
  await tick();expect(reserve).toHaveBeenCalledTimes(4);expect(read).toHaveBeenCalledTimes(4);expect(db.sqlite.prepare('SELECT count(*) n FROM acg_paired_ibex_runs').get()).toEqual({n:8});
  read.mockImplementation(async(_o,candidate,first)=>({...value(candidate,[first,first.replace('run-cr1_','run-cr2_')]),status:'completed',reproducibility:'verified',comparison:{method:'exact-numeric-kpi',exact:true,nonLibraryLockSha256:ref.sha256,branches:Object.fromEntries(['reference','treatment'].map(branch=>[branch,Object.fromEntries(['wnsNs','tnsNs','powerW','areaUm2','irDropV','minimumClockPeriodNs','fmaxMHz'].map(k=>[k,{first:1,second:1,delta:0,exact:true}]))]))}}));
  await tick();const saved=db.sqlite.prepare('SELECT summary_json FROM acg_interaction_submissions WHERE id=?').get(parent) as {summary_json:string};expect(JSON.parse(saved.summary_json).metrics.powerW).toEqual({unit:'W',reference:0,treatment:0});
 });
 it('discovers unbound repeat slots by stable keys during parent cancellation',async()=>{
  const keys=candidateRepeatKeys(interactionChildKeys(parent,0).repeat);const add=db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)");
  keys.forEach((key,i)=>add.run('unbound-'+i,owner,key,ref.sha256,'{}',new Date().toISOString()));
  cancelInteractionChildren(repos,storage,owner,parent);expect(db.sqlite.prepare('SELECT status FROM acg_paired_ibex_runs').all()).toEqual([{status:'cancelled'},{status:'cancelled'}]);
 });
});
