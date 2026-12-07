import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import {lstatSync,realpathSync} from 'node:fs';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {AcgPairFile,AcgPairedReadBranch} from '../../../shared/contracts/acgPairedIbex.ts';
import {CANDIDATE_REPEAT_METRICS,type AcgCandidateRepeatComparison,type AcgCandidateRepeatView} from '../../../shared/contracts/acgCandidateRepeat.ts';
import {AcgPairedIbexRepository} from './pairedRepository.ts';
import {readStagedFinal} from './stagedFinalReadModel.ts';
import type {StagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {canonical} from './pairedReports.ts';

type Row=Record<string,unknown>;
const hash=(x:string)=>createHash('sha256').update(x).digest('hex');
const kinds=['reference','treatment'] as const;
const terminalBad=['failed','cancelled','interrupted'];
/** Only the original request key determines the slots, so changing candidate cannot evade conflict. */
export function candidateRepeatKeys(key:string):[string,string] {
 if(!/^[A-Za-z0-9_-]{16,128}$/.test(key))throw Error('Invalid repeat request key');
 const h=hash('acg.candidate-repeat.v1:'+key);return ['cr1_'+h,'cr2_'+h];
}
function same(a:unknown,b:unknown):boolean{return canonical(a)===canonical(b);}
/** Numeric comparison only. Callers must authenticate each final; this pure function grants no admission. */
export function compareCandidateRepeat(input:{
 plans:[StagedSubmissionPlan,StagedSubmissionPlan];
 branches:[AcgPairedReadBranch[],AcgPairedReadBranch[]];
 scientificRunIds:[string,string];
}):AcgCandidateRepeatComparison {
 const [a,b]=input.plans;
 if(!input.scientificRunIds.every(x=>typeof x==='string'&&x.length>0)||input.scientificRunIds[0]===input.scientificRunIds[1])throw Error('Independent run identities required');
 if(!same(a,b)||a.schemaVersion!=='acg.staged-submission-plan.v1')throw Error('Repeat inputs differ');
 const sha=(value:unknown):string=>{const r=value as Partial<AcgPairFile>|null;if(!r||typeof r.path!=='string'||typeof r.sha256!=='string'||!/^[a-f0-9]{64}$/.test(r.sha256))throw Error('Invalid repeat source');return r.sha256;};
 const comparison:AcgCandidateRepeatComparison={method:'exact-numeric-kpi',exact:true,nonLibraryLockSha256:hash(canonical(a.inputs.common)),branches:{} as AcgCandidateRepeatComparison['branches']};
 let commonLock:string|undefined;
 for(const kind of kinds) {
  const select=(rows:AcgPairedReadBranch[])=>{if(rows.length!==2||rows.filter(x=>x.kind===kind).length!==1)throw Error('Incomplete repeat branches');const v=rows.find(x=>x.kind===kind)!;if(v.status!=='succeeded'||!v.result?.stagedFinal)throw Error('Actual staged finals required');return v.result;};
  const first=select(input.branches[0]),second=select(input.branches[1]);
  const selected=a.inputs.branches[kind] as {liberty:unknown;lef:unknown};
  if(!selected||typeof selected!=='object')throw Error('Missing repeat library');
  for(const r of [first,second]) {
   if(r.provenance.libertySha256!==sha(selected.liberty)||r.provenance.lefSha256!==sha(selected.lef)||r.provenance.sdcSha256!==sha(a.inputs.common.sdc)||r.provenance.commonGdsSha256!==sha(a.inputs.common.commonGds))throw Error('Repeat result source differs');
   if(!/^[a-f0-9]{64}$/.test(r.provenance.planSha256)||r.provenance.planSha256!==first.provenance.planSha256)throw Error('Repeat submission plan differs');
   const lock=r.stagedFinal!.commonLockSha256;
   if(!/^[a-f0-9]{64}$/.test(lock)||commonLock!==undefined&&commonLock!==lock)throw Error('Repeat common lock differs');
   commonLock=lock;
  }
  if(!same(first.operatingMode,second.operatingMode)||!same({...first.timing,artifactSha256:null},{...second.timing,artifactSha256:null}))throw Error('Repeat operating policy differs');
  const values={} as AcgCandidateRepeatComparison['branches'][typeof kind];
  for(const metric of CANDIDATE_REPEAT_METRICS){const x=first.metrics[metric],y=second.metrics[metric];if(!Number.isFinite(x)||!Number.isFinite(y)||!Number.isFinite(y-x))throw Error('Invalid repeat KPI');const exact=x===y;values[metric]={first:x,second:y,delta:y-x,exact};comparison.exact&&=exact;}
  comparison.branches[kind]=values;
 }
 return comparison;
}
type FileSnapshot={file:string;size:number;mtimeMs:number;ctimeMs:number;ino:number;dev:number};
function fenceFiles(files:FileSnapshot[]):void {
 for(const f of files){const s=lstatSync(f.file);if(!s.isFile()||realpathSync(f.file)!==f.file||s.size!==f.size||s.mtimeMs!==f.mtimeMs||s.ctimeMs!==f.ctimeMs||s.ino!==f.ino||s.dev!==f.dev)throw Error('Repeat source changed');}
}
/** No new scheduler or campaign: two existing durable queue slots, with existing qualification. */
export class CandidateRepeatService {
 private readonly journal:AcgPairedIbexRepository;
 constructor(private readonly repos:Repositories,private readonly storage:StorageService){this.journal=new AcgPairedIbexRepository(repos,storage);}
 private binding(owner:string,candidateId:string,id:string):Row|null {
  const r=this.journal.get(owner,id);if(!r)return null;
  const b=this.repos.database.sqlite.prepare('SELECT * FROM acg_paired_staged_candidate_bindings WHERE run_id=?').get(id) as Row|undefined;
  return b?.candidate_id===candidateId?b:null;
 }
 private check(owner:string,live:()=>boolean):void {if(!live()||!this.journal.authorized(owner))throw Error('Repeat authorization or worker fence lost');}
 async reserve(owner:string,key:string,candidateId:string,config:AcgPairFile,live:()=>boolean=()=>true):Promise<AcgCandidateRepeatView> {
  this.check(owner,live);const keys=candidateRepeatKeys(key);
  // Each slot is atomic in the existing repository. A crash after slot one resumes that same slot.
  const first=await this.journal.reserveCandidateStaged(owner,keys[0],candidateId,config);this.check(owner,live);
  const second=await this.journal.reserveCandidateStaged(owner,keys[1],candidateId,config);this.check(owner,live);
  const a=this.binding(owner,candidateId,first),b=this.binding(owner,candidateId,second);
  if(first===second||!a||!b)throw Error('Repeat slot identity differs');
  const one=this.journal.get(owner,first)!,two=this.journal.get(owner,second)!;
  if(one.plan_sha256!==two.plan_sha256||!same(JSON.parse(String(one.plan_json)),JSON.parse(String(two.plan_json)))||a.manifest_sha256!==b.manifest_sha256||a.verification_sha256!==b.verification_sha256)throw Error('Repeat candidate inputs changed');
  const result=await this.read(owner,candidateId,first,live);this.check(owner,live);
  if(!result||result.runIds[1]!==second)throw Error('Repeat reservation changed');return result;
 }
 async latest(owner:string,candidateId:string,live:()=>boolean=()=>true):Promise<AcgCandidateRepeatView|null> {
  this.check(owner,live);
  const row=this.repos.database.sqlite.prepare(`
   SELECT first.id FROM acg_paired_ibex_runs first
   JOIN acg_paired_staged_candidate_bindings binding ON binding.run_id=first.id
   JOIN acg_paired_ibex_runs second ON second.owner_id=first.owner_id
    AND second.request_key='cr2_' || substr(first.request_key,5)
   JOIN acg_paired_staged_candidate_bindings sibling ON sibling.run_id=second.id AND sibling.candidate_id=binding.candidate_id
   WHERE first.owner_id=? AND binding.candidate_id=? AND first.request_key GLOB 'cr1_*'
   ORDER BY first.created_at DESC,first.rowid DESC LIMIT 1
  `).get(owner,candidateId) as {id:string}|undefined;
  return row ? this.read(owner,candidateId,row.id,live) : null;
 }
 async read(owner:string,candidateId:string,firstId:string,live:()=>boolean=()=>true):Promise<AcgCandidateRepeatView|null> {
  this.check(owner,live);
  const first=this.journal.get(owner,firstId),binding=this.binding(owner,candidateId,firstId);
  if(!first||!binding||!/^cr1_[a-f0-9]{64}$/.test(String(first.request_key)))return null;
  const second=this.journal.findRequest(owner,'cr2_'+String(first.request_key).slice(4));
  if(second&&!this.binding(owner,candidateId,String(second.id)))throw Error('Repeat candidate differs');
  const runs=[first,...(second?[second]:[])],ids=runs.map(r=>String(r.id));
  const view:AcgCandidateRepeatView={id:firstId,candidateId,runIds:[firstId,second?String(second.id):null],runs:runs.map(r=>({id:String(r.id),status:String(r.status)})),status:runs.some(r=>r.status==='cancelled')?'cancelled':runs.some(r=>terminalBad.includes(String(r.status)))?'failed':runs.some(r=>r.status!=='queued')?'running':'queued',reproducibility:'pending',interaction:'pending',m2Acceptance:'pending',comparison:null,code:null};
  if(!second)return view;
  const db=this.repos.database.sqlite;
  const publication=(id:string)=>db.prepare('SELECT * FROM acg_paired_staged_final_publications WHERE run_id=? AND owner_id=?').get(id,owner) as Row|undefined;
  const hasFinalTable=!!db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='acg_paired_staged_final_publications'").get();
  if(!hasFinalTable||runs.some(r=>r.status!=='succeeded'))return view;
  const publications=ids.map(publication);if(publications.some(p=>!p))return view;
  const records=publications.map(p=>JSON.parse(String(p!.record_json)));
  const artifactIds=records.flatMap(q=>[q.finalSeal.artifactId,...(q.acceptanceSeal?[q.acceptanceSeal.artifactId]:[]),...kinds.flatMap(k=>q.branches[k].artifacts.map((a:{artifactId:string})=>a.artifactId))]);
  const jobIds=records.flatMap(q=>kinds.map(k=>q.branches[k].jobId));
  const capture=()=>canonical({
   user:this.repos.users.get(owner),
   runs:ids.map(id=>this.journal.get(owner,id)),
   bindings:ids.map(id=>this.binding(owner,candidateId,id)),
   publications:ids.map(publication),
   staged:ids.map(id=>db.prepare('SELECT * FROM acg_paired_staged_runs WHERE run_id=?').get(id)),
   attempts:ids.map(id=>db.prepare('SELECT * FROM acg_paired_staged_attempts WHERE run_id=? ORDER BY stage').all(id)),
   enrollments:ids.map(id=>db.prepare('SELECT * FROM acg_paired_staged_enrollments WHERE run_id=?').get(id)),
   dispatchBindings:ids.map(id=>db.prepare('SELECT * FROM acg_paired_staged_bindings WHERE run_id=?').get(id)),
   artifacts:artifactIds.map(id=>this.repos.artifacts.get(id)),
   jobs:jobIds.map(id=>this.repos.jobs.get(id)),
  });
  const initial=capture(),files:FileSnapshot[]=[];
  const snapshot=async(file:string)=>{if(await fs.realpath(file)!==file)throw Error('Noncanonical repeat evidence');const s=await fs.lstat(file);if(!s.isFile())throw Error('Invalid repeat evidence');files.push({file,size:s.size,mtimeMs:s.mtimeMs,ctimeMs:s.ctimeMs,ino:s.ino,dev:s.dev});};
  const plans=[] as StagedSubmissionPlan[];
  try {
   for(const id of ids){
    const binding=this.binding(owner,candidateId,id)!;
    await snapshot(String(binding.plan_path));
    const refs:string[]=[];
    const visit=(x:unknown):void=>{if(!x||typeof x!=='object')return;if(Array.isArray(x)){x.forEach(visit);return;}const r=x as Row;if(typeof r.path==='string'&&typeof r.sha256==='string'){refs.push(r.path);return;}Object.values(r).forEach(visit);};
    visit(JSON.parse(String(this.journal.get(owner,id)!.plan_json)));
    for(const file of new Set(refs))await snapshot(file);
    // Reservation verified the complete input closure. Reauthenticate only the small plan here;
    // readStagedFinal verifies current-run recipe and actual final artifacts once per run.
    plans.push(JSON.parse((await verifiedFile({path:String(binding.plan_path),sha256:String(binding.plan_sha256)})).toString('utf8')) as StagedSubmissionPlan);
   }
   if(!same(plans[0],plans[1])||first.plan_sha256!==second.plan_sha256||!same(JSON.parse(String(first.plan_json)),plans[0])||!same(JSON.parse(String(second.plan_json)),plans[1]))throw Error('Repeat inputs differ');
   for(const aId of artifactIds){const a=this.repos.artifacts.get(aId);if(!a)throw Error('Missing final artifact');await snapshot(await this.storage.resolveExisting(a.relativePath));}
   for(const id of ids){const s=db.prepare('SELECT * FROM acg_paired_staged_runs WHERE run_id=?').get(id) as Row|undefined;if(!s)throw Error('Missing staged run');for(const name of ['run_ref_json','recipe_json'])await snapshot(JSON.parse(String(s[name])).path);}
   const a=await readStagedFinal(this.repos,this.storage,owner,firstId),b=await readStagedFinal(this.repos,this.storage,owner,String(second.id));
   if(a&&b){
    view.comparison=compareCandidateRepeat({plans:plans as [StagedSubmissionPlan,StagedSubmissionPlan],branches:[a,b],scientificRunIds:[records[0].summary.runId,records[1].summary.runId]});
    view.reproducibility=view.comparison.exact?'verified':'failed';
    view.status=view.comparison.exact?'completed':'failed';
    if(!view.comparison.exact)view.code='REPEAT_KPI_MISMATCH';
   }
  }catch {
   view.status='failed';view.reproducibility='failed';view.code='REPEAT_INPUT_MISMATCH';
  }
  // No await after the complete owner, journal, artifact and filesystem fence.
  this.check(owner,live);fenceFiles(files);if(capture()!==initial)throw Error('Repeat source or owner changed');
  return view;
 }
}
