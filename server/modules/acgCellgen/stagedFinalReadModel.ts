import fs from 'node:fs/promises';
import {constants,lstatSync,realpathSync} from 'node:fs';
import path from 'node:path';
import {createHash} from 'node:crypto';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {AcgPairedReadBranch} from '../../../shared/contracts/acgPairedIbex.ts';
import type {AcgStagedFinalPublication,AcgStagedFinalSummary} from '../../../shared/contracts/acgStagedFinal.ts';
import {STAGED_STEPS} from './stagedJournal.ts';
import {PAIRED_ARTIFACT_MAX_BYTES} from './pairedArtifactLimits.ts';
import {canonical} from './pairedReports.ts';
import {parsePairedTimingReport} from './pairedTiming.ts';
type Row=Record<string,unknown>;
const kinds=['reference','treatment'] as const;
const required=['gds','def','spef','sta','route-drc-metrics','provenance','shared-lock'] as const;
const digest=(x:unknown):x is string=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const object=(x:unknown):Row=>{if(!x||typeof x!=='object'||Array.isArray(x))throw Error('Invalid staged final record');return x as Row;};
const exact=(x:unknown,keys:string[])=>{if(canonical(Object.keys(object(x)).sort())!==canonical([...keys].sort()))throw Error('Unexpected staged final fields');};
const identifier=(x:unknown):x is string=>typeof x==='string'&&/^[a-zA-Z0-9_-]{1,160}$/.test(x);
/** Structural validation supplements, and never replaces, the Python final verifier's authority. */
export function validateStagedFinalSummary(value:unknown):AcgStagedFinalSummary {
 const q=object(value);exact(q,['schemaVersion','runId','sourceRunSha256','recipeSha256','commonLockSha256','stages','branches',...(q.acceptance===undefined?[]:['acceptance'])]);
 if(q.schemaVersion!=='acg.staged-final-summary.v1'||!identifier(q.runId)||![q.sourceRunSha256,q.recipeSha256,q.commonLockSha256].every(digest))throw Error('Invalid staged identity');
 if(!Array.isArray(q.stages)||q.stages.length!==STAGED_STEPS.length)throw Error('Incomplete staged final chain');
 q.stages.forEach((v,i)=>{const s=object(v);exact(s,['stage','sealSha256','cleanupSha256']);if(s.stage!==STAGED_STEPS[i]||![s.sealSha256,s.cleanupSha256].every(digest))throw Error('Invalid stage seal');});
 if(q.acceptance!==undefined){const a=object(q.acceptance);exact(a,['status','repeatRunIds','repeatEvidenceSha256','interactionEvidenceSha256']);
 if(a.status!=='QUALIFIED_PAIRED_FINAL'||!Array.isArray(a.repeatRunIds)||a.repeatRunIds.length!==2||!a.repeatRunIds.every(identifier)||new Set(a.repeatRunIds).size!==2||!a.repeatRunIds.includes(q.runId)||![a.repeatEvidenceSha256,a.interactionEvidenceSha256].every(digest))throw Error('Missing repeat or interaction acceptance');}
 exact(q.branches,[...kinds]);
 for(const kind of kinds){const b=object(object(q.branches)[kind]);exact(b,['metrics','timing','provenance','sourceHashes','operatingMode',...(b.budgetEstimate===undefined?[]:['budgetEstimate'])]);
  const m=object(b.metrics);exact(m,['wnsNs','tnsNs','powerW','areaUm2','irDropV','minimumClockPeriodNs','fmaxMHz']);
  if(Object.values(m).some(v=>typeof v!=='number'||!Number.isFinite(v))||Number(m.powerW)<0||Number(m.areaUm2)<=0||Number(m.irDropV)<0||Number(m.minimumClockPeriodNs)<=0||Number(m.fmaxMHz)<=0)throw Error('Invalid staged metrics');
  const t=object(b.timing);exact(t,['method','clockName','artifactSha256']);if(t.method!=='static-timing-clock-minimum-period'||typeof t.clockName!=='string'||!t.clockName||t.clockName.length>200||!digest(t.artifactSha256))throw Error('Actual minimum-period observation required');
  const p=object(b.provenance);exact(p,['libertySha256','lefSha256','commonGdsSha256','sdcSha256']);if(!Object.values(p).every(digest))throw Error('Invalid staged sources');
  const h=object(b.sourceHashes);if(!Object.values(h).every(digest)||required.some(role=>!digest(h[role]))||h.sta!==t.artifactSha256)throw Error('Incomplete staged artifacts');
  const o=object(b.operatingMode);exact(o,['notice','activityModel','activityPolicySha256','fullAsyncModeAvailable']);if(typeof o.notice!=='string'||!o.notice.trim()||o.notice.length>2000||typeof o.activityModel!=='string'||!o.activityModel||o.activityModel.length>200||!digest(o.activityPolicySha256)||o.fullAsyncModeAvailable!==false)throw Error('Missing operating assumptions');
  if(b.budgetEstimate!==undefined){const e=object(b.budgetEstimate);exact(e,['method','periodNs','slackNs','estimatedFmaxMHz']);if(e.method!=='fixed-clock-period-minus-slack'||[e.periodNs,e.slackNs,e.estimatedFmaxMHz].some(v=>typeof v!=='number'||!Number.isFinite(v))||Number(e.periodNs)<=0||Number(e.periodNs)-Number(e.slackNs)<=0||Math.abs((Number(e.periodNs)-Number(e.slackNs))*Number(e.estimatedFmaxMHz)-1000)>1e-6)throw Error('Invalid distinct timing estimate');}
 }
 const b=q.branches as AcgStagedFinalSummary['branches'];if(b.reference.provenance.commonGdsSha256!==b.treatment.provenance.commonGdsSha256||b.reference.provenance.sdcSha256!==b.treatment.provenance.sdcSha256)throw Error('Different common physical inputs');
 return value as AcgStagedFinalSummary;
}
export function validateStagedFinalPublication(value:unknown):AcgStagedFinalPublication {
 const q=object(value);exact(q,['schemaVersion','serverRunId','summary','finalSeal','branches',...(q.acceptanceSeal===undefined?[]:['acceptanceSeal'])]);if(q.schemaVersion!=='acg.staged-final-publication.v1'||!identifier(q.serverRunId))throw Error('Invalid publication version');validateStagedFinalSummary(q.summary);
 if((q.acceptanceSeal===undefined)!==((q.summary as AcgStagedFinalSummary).acceptance===undefined))throw Error('Incomplete aggregate acceptance');for(const key of ['finalSeal',...(q.acceptanceSeal===undefined?[]:['acceptanceSeal'])]){const seal=object(q[key]);exact(seal,['artifactId','sha256']);if(!identifier(seal.artifactId)||!digest(seal.sha256))throw Error('Invalid final authority');}if(q.acceptanceSeal&&object(q.finalSeal).artifactId===object(q.acceptanceSeal).artifactId)throw Error('Distinct acceptance authority required');exact(q.branches,[...kinds]);
 for(const kind of kinds){const b=object(object(q.branches)[kind]);exact(b,['jobId','artifacts']);if(!identifier(b.jobId)||!Array.isArray(b.artifacts)||!b.artifacts.length||b.artifacts.length>32)throw Error('Invalid staged artifact registration');const roles=new Set<string>(),ids=new Set<string>();
  for(const item of b.artifacts){const a=object(item);exact(a,['artifactId','role','sha256','sizeBytes']);if(!identifier(a.artifactId)||typeof a.role!=='string'||!identifier(a.role)||roles.has(a.role)||ids.has(String(a.artifactId))||!digest(a.sha256)||!Number.isSafeInteger(a.sizeBytes)||Number(a.sizeBytes)<1||Number(a.sizeBytes)>PAIRED_ARTIFACT_MAX_BYTES)throw Error('Invalid duplicate/oversized artifact');roles.add(a.role);ids.add(a.artifactId);}
  const summary=(q.summary as AcgStagedFinalSummary).branches[kind];if(canonical([...roles].sort())!==canonical(Object.keys(summary.sourceHashes).sort()))throw Error('Artifact source set differs');for(const a of b.artifacts as Array<{role:string;sha256:string}>)if(summary.sourceHashes[a.role]!==a.sha256)throw Error('Artifact hash differs');
 }
 return value as AcgStagedFinalPublication;
}
/** Compare exact SI witness metrics to literal report rounding, without inverting a rounded period. */
export function timingMatchesWitness(report:string,periodNs:number,frequencyMHz:number):boolean{
 const t=parsePairedTimingReport(report),tokens=/period_min = ([0-9]+(?:\.[0-9]+)?) fmax = ([0-9]+(?:\.[0-9]+)?)/.exec(report);
 if(!tokens)return false;
 const half=(s:string)=>.5*10**(-(s.split('.')[1]?.length??0));
 return Math.abs(periodNs*frequencyMHz-1000)<=1e-6&&Math.abs(t.minimumClockPeriodNs-periodNs)<=half(tokens[1])+1e-7&&Math.abs(t.maxFrequencyMHz-frequencyMHz)<=half(tokens[2])+1e-7;
}
/** Stream and re-stat all retained evidence; small JSON/text is bounded separately. */
type FileSnapshot={file:string;size:number;mtimeMs:number;ctimeMs:number;ino:number;dev:number};
async function verifiedBytes(storage:StorageService,a:{relativePath:string;sizeBytes:number;sha256:string},capture=false,files:FileSnapshot[]=[]):Promise<Buffer|null>{
 const file=await storage.resolveExisting(a.relativePath);if(file!==storage.resolve(a.relativePath))throw Error('Symlinked staged evidence');
 if(capture&&a.sizeBytes>2*1024*1024)throw Error('Oversized staged metadata');
 return verifiedFile(file,a,capture,files);
}
async function verifiedFile(file:string,a:{sizeBytes:number;sha256:string},capture:boolean,files:FileSnapshot[]):Promise<Buffer|null>{
 if(path.resolve(file)!==file||await fs.realpath(file)!==file)throw Error('Noncanonical staged evidence');
 if(capture&&a.sizeBytes>2*1024*1024)throw Error('Oversized staged metadata');
 const h=await fs.open(file,constants.O_RDONLY|constants.O_NOFOLLOW);try{const before=await h.stat();if(!before.isFile()||before.size!==a.sizeBytes||before.size<1||before.size>PAIRED_ARTIFACT_MAX_BYTES)throw Error('Changed staged evidence');const hash=createHash('sha256'),buffer=Buffer.alloc(65536),parts:Buffer[]=[];let offset=0;while(offset<before.size){const {bytesRead}=await h.read(buffer,0,Math.min(buffer.length,before.size-offset),offset);if(!bytesRead)throw Error('Truncated staged evidence');const part=buffer.subarray(0,bytesRead);hash.update(part);if(capture)parts.push(Buffer.from(part));offset+=bytesRead;}const after=await h.stat(),extra=await h.read(buffer,0,1,offset);if(extra.bytesRead||before.size!==after.size||before.mtimeMs!==after.mtimeMs||before.ctimeMs!==after.ctimeMs||hash.digest('hex')!==a.sha256)throw Error('Changed staged evidence');files.push({file,size:after.size,mtimeMs:after.mtimeMs,ctimeMs:after.ctimeMs,ino:after.ino,dev:after.dev});return capture?Buffer.concat(parts):null;}finally{await h.close();}
}
/** Read-only. No publication is inferred from a final stage, flags, or a missing table. */
export async function readStagedFinal(repos:Repositories,storage:StorageService|undefined,owner:string,id:string):Promise<AcgPairedReadBranch[]|null>{
 const db=repos.database.sqlite;
 if(!storage||!db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='acg_paired_staged_final_publications'").get())return null;
 const load=()=>db.prepare('SELECT * FROM acg_paired_staged_final_publications WHERE run_id=? AND owner_id=?').get(id,owner) as Row|undefined;
 const run=()=>db.prepare('SELECT * FROM acg_paired_ibex_runs WHERE id=? AND owner_id=?').get(id,owner) as Row|undefined;
 const staged=()=>db.prepare('SELECT * FROM acg_paired_staged_runs WHERE run_id=?').get(id) as Row|undefined;
 const authorized=()=>{const u=repos.users.get(owner);return !!u?.enabled&&!u.deletedAt&&u.allowedModules.includes('acg')&&u.allowedModules.includes('dtco');};
 const attempts=()=>db.prepare('SELECT * FROM acg_paired_staged_attempts WHERE run_id=? ORDER BY stage').all(id) as Row[];
 const enrollment=()=>db.prepare('SELECT * FROM acg_paired_staged_enrollments WHERE run_id=?').get(id) as Row|undefined;
 const binding=()=>db.prepare('SELECT * FROM acg_paired_staged_bindings WHERE run_id=?').get(id) as Row|undefined;
 const row=load(),r=run(),s=staged(),chain=attempts(),enrolled=enrollment(),bound=binding();if(!row||!r||!s||!enrolled)return null;
 try{
  if(!authorized()||r.status!=='succeeded'||r.cancel_requested||!['finalizing','completed'].includes(String(s.state)))throw Error('Finalization incomplete');
  const q=validateStagedFinalPublication(JSON.parse(String(row.record_json))),summary=q.summary;
  if(q.serverRunId!==id||summary.commonLockSha256!==s.common_lock_sha256||summary.sourceRunSha256!==object(JSON.parse(String(s.run_ref_json))).sha256||summary.recipeSha256!==object(JSON.parse(String(s.recipe_json))).sha256)throw Error('Different current-run publication');
  for(const seal of summary.stages){const attempt=chain.find(a=>a.stage===seal.stage);if(!attempt||attempt.state!=='verified'||object(JSON.parse(String(attempt.seal_json))).sha256!==seal.sealSha256||object(JSON.parse(String(attempt.cleanup_json))).sha256!==seal.cleanupSha256)throw Error('Different verified stage chain');}
  if(chain.length!==STAGED_STEPS.length||kinds.some(k=>q.branches[k].jobId!==enrolled.controller_job_id))throw Error('Different staged controller');
  const files:FileSnapshot[]=[];
  // The private journal binds the server ID to a separately created scientific UUID.
  const runRef=object(JSON.parse(String(s.run_ref_json)));
  if(typeof runRef.path!=='string'||!digest(runRef.sha256))throw Error('Invalid journal run binding');
  const sourceStat=await fs.lstat(runRef.path);
  const sourceRun=object(JSON.parse((await verifiedFile(runRef.path,{sizeBytes:sourceStat.size,sha256:runRef.sha256},true,files))!.toString('utf8')));
  if(sourceRun.runId!==summary.runId||sourceRun.commonLockSha256!==summary.commonLockSha256||object(sourceRun.recipe).sha256!==summary.recipeSha256)throw Error('Different scientific source run');
  if(bound){
   if(bound.dispatch_mode!=='staged-v1'||bound.submission_plan_sha256!==r.plan_sha256)throw Error('Different staged submission binding');
   const plan=object(JSON.parse(String(r.plan_json))),inputs=object(plan.inputs);if(plan.schemaVersion!=='acg.staged-submission-plan.v1')throw Error('Wrong staged plan schema');
   const recipeRef=object(JSON.parse(String(s.recipe_json)));if(typeof recipeRef.path!=='string'||!digest(recipeRef.sha256))throw Error('Invalid recipe reference');
   const recipeStat=await fs.lstat(recipeRef.path),recipe=object(JSON.parse((await verifiedFile(recipeRef.path,{sizeBytes:recipeStat.size,sha256:recipeRef.sha256},true,files))!.toString('utf8')));
   if(canonical(recipe.common)!==canonical(inputs.common)||canonical(recipe.branches)!==canonical(inputs.branches))throw Error('Recipe differs from staged submission');
  }
  const snapshots:Array<{id:string;value:string}>=[],jobs:Array<{id:string;value:string}>=[];
  const seal=repos.artifacts.get(q.finalSeal.artifactId);if(!seal||seal.ownerId!==owner||seal.moduleId!=='acg-paired-ibex'||seal.role!=='staged-final-seal'||seal.visibility!=='private'||seal.sha256!==q.finalSeal.sha256)throw Error('Missing final source authority');
  if(!kinds.some(k=>q.branches[k].jobId===seal.jobId))throw Error('Unbound final source job');snapshots.push({id:seal.id,value:JSON.stringify(seal)});
  const source=object(JSON.parse((await verifiedBytes(storage,seal,true,files))!.toString('utf8')));
  const {acceptance,...scientific}=summary;
  if(source.schemaVersion!=='acg.fresh-paired-final.v1'||source.scientificStatus!=='SCIENTIFIC_PAIR_COMPLETE'||canonical(source.result)!==canonical(scientific))throw Error('Unverified normalized final summary');
  if(q.acceptanceSeal){const aggregate=repos.artifacts.get(q.acceptanceSeal.artifactId);if(!aggregate||aggregate.ownerId!==owner||aggregate.moduleId!=='acg-paired-ibex'||aggregate.role!=='staged-final-acceptance'||aggregate.visibility!=='private'||aggregate.sha256!==q.acceptanceSeal.sha256||aggregate.jobId!==enrolled.controller_job_id)throw Error('Separate acceptance authority missing');snapshots.push({id:aggregate.id,value:JSON.stringify(aggregate)});
  const accepted=object(JSON.parse((await verifiedBytes(storage,aggregate,true,files))!.toString('utf8')));if(accepted.schemaVersion!=='acg.fresh-paired-acceptance.v1'||accepted.finalSealSha256!==q.finalSeal.sha256||canonical(accepted.publication)!==canonical(summary))throw Error('Different aggregate acceptance');}
  const result:AcgPairedReadBranch[]=[];
  for(const kind of kinds){const b=q.branches[kind],job=repos.jobs.get(b.jobId);if(!job||job.ownerId!==owner||job.moduleId!=='acg-paired-ibex'||job.status!=='succeeded')throw Error('Actual staged producer job required');jobs.push({id:job.id,value:JSON.stringify(job)});const publicArtifacts=[];let sta:Buffer|null=null;
   for(const a of b.artifacts){const native=repos.artifacts.get(a.artifactId);if(!native||native.ownerId!==owner||native.moduleId!=='acg-paired-ibex'||native.jobId!==job.id||native.visibility!=='private'||native.role!==a.role||native.sha256!==a.sha256||native.sizeBytes!==a.sizeBytes)throw Error('Wrong artifact ownership/source');snapshots.push({id:native.id,value:JSON.stringify(native)});const bytes=await verifiedBytes(storage,native,a.role==='sta',files);if(a.role==='sta')sta=bytes;publicArtifacts.push({id:a.artifactId,role:a.role,sha256:a.sha256,sizeBytes:a.sizeBytes,downloadUrl:`/api/artifacts/${encodeURIComponent(a.artifactId)}/download`});}
   const v=summary.branches[kind],timing=parsePairedTimingReport(sta!.toString('utf8'));if(timing.clockName!==v.timing.clockName||!timingMatchesWitness(sta!.toString('utf8'),v.metrics.minimumClockPeriodNs,v.metrics.fmaxMHz))throw Error('Timing source mismatch');
   result.push({kind,status:'succeeded',errorCode:null,result:{metrics:v.metrics,timing:{...timing,artifactSha256:v.timing.artifactSha256},sharedLock:{commonSha256:summary.commonLockSha256},operatingMode:v.operatingMode,provenance:{planSha256:String(r.plan_sha256),...v.provenance},artifacts:publicArtifacts,stagedFinal:{finalSealSha256:q.finalSeal.sha256,commonLockSha256:summary.commonLockSha256,reproducibility:summary.acceptance?'verified':'pending',interaction:summary.acceptance?'verified':'pending',m2Acceptance:summary.acceptance?'verified':'pending',...(summary.acceptance?{repeatRunIds:summary.acceptance.repeatRunIds}:{}),...(v.budgetEstimate?{budgetEstimate:v.budgetEstimate}:{})}}});
  }
  // No awaits after this full owner/source/state fence. Check earlier files after later reads too.
  for(const f of files){const stat=lstatSync(f.file);if(!stat.isFile()||realpathSync(f.file)!==f.file||stat.size!==f.size||stat.mtimeMs!==f.mtimeMs||stat.ctimeMs!==f.ctimeMs||stat.ino!==f.ino||stat.dev!==f.dev)throw Error('Earlier staged evidence changed');}
  if(!authorized()||JSON.stringify(load())!==JSON.stringify(row)||JSON.stringify(run())!==JSON.stringify(r)||JSON.stringify(staged())!==JSON.stringify(s)||JSON.stringify(attempts())!==JSON.stringify(chain)||JSON.stringify(enrollment())!==JSON.stringify(enrolled)||JSON.stringify(binding())!==JSON.stringify(bound)||snapshots.some(a=>JSON.stringify(repos.artifacts.get(a.id))!==a.value)||jobs.some(j=>JSON.stringify(repos.jobs.get(j.id))!==j.value))throw Error('Final binding changed');
  return result;
 }catch{return null;}
}
