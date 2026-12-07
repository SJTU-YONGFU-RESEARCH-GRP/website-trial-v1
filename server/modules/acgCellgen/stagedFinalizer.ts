import type {MissingScientificInputs} from '../../../shared/contracts/acgPairedIbex.ts';
import fs from 'node:fs/promises';
import {constants,lstatSync,realpathSync} from 'node:fs';
import path from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {ArtifactRecordV1} from '../../../shared/contracts/v1.ts';
import type {AcgStagedFinalPublication} from '../../../shared/contracts/acgStagedFinal.ts';
import {validateStagedFinalSummary,validateStagedFinalPublication,readStagedFinal,timingMatchesWitness} from './stagedFinalReadModel.ts';
import {STAGED_STEPS,type HashedRef} from './stagedJournal.ts';
import {PAIRED_ARTIFACT_MAX_BYTES} from './pairedArtifactLimits.ts';
import {canonical} from './pairedReports.ts';
import {parsePairedTimingReport} from './pairedTiming.ts';

type Kind='reference'|'treatment';
const kinds=['reference','treatment'] as const;
type Row=Record<string,unknown>;
/** Private output of the server's authenticated scientific verifier, never an HTTP payload.
 * Null is the current honest result while the scientific producer is unavailable.
 * All files must be immutable outputs beneath the journal-bound scientific run root.
 */
export interface StagedFinalVerifier {
 verify(owner:string,serverRunId:string,run:HashedRef,live:()=>boolean):Promise<null|'registry-unavailable'|MissingScientificInputs|{
  seal:HashedRef;
  branches:Record<Kind,{artifacts:Record<string,HashedRef>}>;
 }>;
}
// Presence is terminal suppression only; authenticated readStagedFinal is required for public completion.
export function hasStagedFinalPublication(repos:Repositories,owner:string,id:string):boolean {
 const db=repos.database.sqlite;
 if(!db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='acg_paired_staged_final_publications'").get())return false;
 return !!db.prepare('SELECT 1 FROM acg_paired_staged_final_publications p JOIN acg_paired_ibex_runs r ON r.id=p.run_id WHERE p.run_id=? AND p.owner_id=? AND r.owner_id=?').get(id,owner,owner);
}
type Snapshot={file:string;size:number;mtimeMs:number;ctimeMs:number;ino:number;dev:number};
const sha=(x:string|Buffer)=>createHash('sha256').update(x).digest('hex');
const obj=(v:unknown):Row=>{if(!v||typeof v!=='object'||Array.isArray(v))throw Error('Invalid final source');return v as Row;};
const ref=(v:unknown):HashedRef=>{const r=obj(v);if(Object.keys(r).sort().join(',')!=='path,sha256'||typeof r.path!=='string'||path.resolve(r.path)!==r.path||typeof r.sha256!=='string'||!/^[a-f0-9]{64}$/.test(r.sha256))throw Error('Invalid final reference');return r as HashedRef;};
const beneath=(root:string,file:string)=>{const rel=path.relative(root,file);if(!rel||rel==='..'||rel.startsWith(`..${path.sep}`)||path.isAbsolute(rel))throw Error('Final source escapes current run');};
/** Stream bounded source files, preserve identity through every later await, never trust file extensions. */
async function inspect(r:HashedRef,root:string,files:Snapshot[],capture=false,destination?:string,created?:()=>void):Promise<Buffer|null>{
 beneath(root,r.path);if(await fs.realpath(r.path)!==r.path)throw Error('Symlinked final source');
 const handle=await fs.open(r.path,constants.O_RDONLY|constants.O_NOFOLLOW);let out:Awaited<ReturnType<typeof fs.open>>|undefined;
 try{
  const before=await handle.stat();if(!before.isFile()||before.size<1||before.size>PAIRED_ARTIFACT_MAX_BYTES||capture&&before.size>2*1024*1024)throw Error('Invalid final source bounds');
  if(destination){out=await fs.open(destination,constants.O_WRONLY|constants.O_CREAT|constants.O_EXCL|constants.O_NOFOLLOW,0o600);created?.();}
  const hash=createHash('sha256'),buffer=Buffer.alloc(65536),parts:Buffer[]=[];let offset=0;
  while(offset<before.size){const {bytesRead}=await handle.read(buffer,0,Math.min(buffer.length,before.size-offset),offset);if(!bytesRead)throw Error('Truncated final source');const bytes=buffer.subarray(0,bytesRead);hash.update(bytes);if(capture)parts.push(Buffer.from(bytes));if(out){let written=0;while(written<bytesRead){const n=await out.write(bytes,written,bytesRead-written,offset+written);if(!n.bytesWritten)throw Error('Short final write');written+=n.bytesWritten;}}offset+=bytesRead;}
  const after=await handle.stat(),extra=await handle.read(buffer,0,1,offset);
  if(extra.bytesRead||before.size!==after.size||before.mtimeMs!==after.mtimeMs||before.ctimeMs!==after.ctimeMs||hash.digest('hex')!==r.sha256)throw Error('Changed final source');
  if(out){await out.sync();await out.chmod(0o440);}
  files.push({file:r.path,size:after.size,mtimeMs:after.mtimeMs,ctimeMs:after.ctimeMs,ino:after.ino,dev:after.dev});return capture?Buffer.concat(parts):null;
 }finally{await out?.close();await handle.close();}
}
function fenceFiles(files:Snapshot[]):void{for(const f of files){const s=lstatSync(f.file);if(!s.isFile()||realpathSync(f.file)!==f.file||s.size!==f.size||s.mtimeMs!==f.mtimeMs||s.ctimeMs!==f.ctimeMs||s.ino!==f.ino||s.dev!==f.dev)throw Error('Final source changed after verification');}}

/** Internal worker-only publisher. No jobs, scientific summaries, locks or qualification flags are synthesized. */
export class StagedFinalizer {
 private readonly busy=new Set<string>();
 constructor(private readonly repos:Repositories,private readonly storage:StorageService,private readonly verifier:StagedFinalVerifier,private readonly ownsFence:()=>boolean,private readonly binding:(owner:string,id:string)=>boolean=()=>true){}
 async finalize(owner:string,id:string):Promise<'published'|'unavailable'|'registry-unavailable'|MissingScientificInputs>{
  if(this.busy.has(id))throw Error('Finalization already in progress');this.busy.add(id);
  try{return await this.publish(owner,id);}finally{this.busy.delete(id);}
 }
 private async publish(owner:string,id:string):Promise<'published'|'unavailable'|'registry-unavailable'|MissingScientificInputs>{
  const db=this.repos.database.sqlite;
  const read=()=>({
   pair:db.prepare('SELECT * FROM acg_paired_ibex_runs WHERE id=? AND owner_id=?').get(id,owner) as Row|undefined,
   staged:db.prepare('SELECT * FROM acg_paired_staged_runs WHERE run_id=?').get(id) as Row|undefined,
   enrollment:db.prepare('SELECT * FROM acg_paired_staged_enrollments WHERE run_id=?').get(id) as Row|undefined,
   binding:db.prepare('SELECT * FROM acg_paired_staged_bindings WHERE run_id=?').get(id) as Row|undefined,
   attempts:db.prepare('SELECT * FROM acg_paired_staged_attempts WHERE run_id=? ORDER BY stage').all(id) as Row[],
   branches:db.prepare('SELECT * FROM acg_paired_ibex_branches WHERE run_id=? ORDER BY kind').all(id) as Row[],
  });
  const authorized=()=>{const u=this.repos.users.get(owner);return this.binding(owner,id)&&this.ownsFence()&&!!u?.enabled&&!u.deletedAt&&u.allowedModules.includes('acg')&&u.allowedModules.includes('dtco');};
  if(!authorized())throw Error('Finalization authorization lost');
  const old=db.prepare('SELECT * FROM acg_paired_staged_final_publications WHERE run_id=?').get(id) as Row|undefined;
  if(old){if(old.owner_id!==owner||!await readStagedFinal(this.repos,this.storage,owner,id))throw Error('Existing final publication invalid');if(!authorized())throw Error('Finalization fence lost');return 'published';}
  const initial=read(),s=initial.staged,p=initial.pair,e=initial.enrollment;
  if(!p||!s||!e||p.cancel_requested||p.status!=='running'||s.state!=='finalizing'||s.current_stage!=='ppa'||initial.attempts.length!==STAGED_STEPS.length||STAGED_STEPS.some(stage=>!initial.attempts.some(a=>a.stage===stage&&a.state==='verified'))||initial.branches.length!==2||kinds.some(k=>!initial.branches.some(b=>b.kind===k&&['pending','preparing'].includes(String(b.status))&&!b.job_id)))throw Error('Final stage chain not ready');
  const job=this.repos.jobs.get(String(e.controller_job_id));if(!job||job.ownerId!==owner||job.moduleId!=='acg-paired-ibex'||job.status!=='running')throw Error('Actual staged controller required');
  const live=()=>authorized()&&canonical(read())===canonical(initial)&&JSON.stringify(this.repos.jobs.get(job.id))===JSON.stringify(job);
  const requireLive=()=>{if(!live())throw Error('Finalization owner or source fence lost');};
  const runRef=ref(JSON.parse(String(s.run_ref_json))),root=path.dirname(runRef.path),files:Snapshot[]=[];
  const run=obj(JSON.parse((await inspect(runRef,path.dirname(root),files,true))!.toString('utf8')));requireLive();
  const verified=await this.verifier.verify(owner,id,runRef,live);requireLive();if(verified==='registry-unavailable')return verified;
  if(verified===null)return 'unavailable';
  if('missingInputs' in verified)return verified;
  const seal=ref(verified.seal),source=obj(JSON.parse((await inspect(seal,root,files,true))!.toString('utf8')));requireLive();
  if(source.schemaVersion!=='acg.fresh-paired-final.v1'||source.scientificStatus!=='SCIENTIFIC_PAIR_COMPLETE'||source.result===null)return 'unavailable';
  const summary=validateStagedFinalSummary(source.result);
  if(summary.acceptance)throw Error('One-run verifier cannot assert M2 repeat acceptance');
  if(summary.runId!==run.runId||summary.sourceRunSha256!==runRef.sha256||summary.recipeSha256!==ref(JSON.parse(String(s.recipe_json))).sha256||summary.recipeSha256!==ref(run.recipe).sha256||summary.commonLockSha256!==s.common_lock_sha256||summary.commonLockSha256!==run.commonLockSha256)throw Error('Scientific/server identity mismatch');
  for(const t of summary.stages){const a=initial.attempts.find(a=>a.stage===t.stage)!;if(ref(JSON.parse(String(a.seal_json))).sha256!==t.sealSha256||ref(JSON.parse(String(a.cleanup_json))).sha256!==t.cleanupSha256)throw Error('Scientific stage seal differs');}
  if(Object.keys(obj(verified.branches)).sort().join(',')!=='reference,treatment')throw Error('Two scientific branches required');
  const publication:AcgStagedFinalPublication={schemaVersion:'acg.staged-final-publication.v1',serverRunId:id,summary,finalSeal:{artifactId:'',sha256:seal.sha256},branches:{} as AcgStagedFinalPublication['branches']};
  const artifacts:ArtifactRecordV1[]=[],now=new Date().toISOString();
  const retain=async(r:HashedRef,role:string,kind:string,capture=false)=>{
   requireLive();const artifactId=`sf-${sha(canonical([id,kind,role,r.sha256]))}`;
   const relativePath=`jobs/${job.id}/artifacts/staged-final/${artifactId}`;
   const destination=await this.storage.safeDestination(relativePath);requireLive();
   if(await fs.realpath(path.dirname(destination))!==path.dirname(destination))throw Error('Symlinked final destination');
   let bytes:Buffer|null,ownedTemporary=false;const temporary=path.join(path.dirname(destination),`.sf-tmp-${randomUUID()}`);
   try{
    // An interrupted stream can leave only a unique private temporary, never a partial canonical artifact.
    bytes=await inspect(r,root,files,capture,temporary,()=>{ownedTemporary=true;});requireLive();
    try{await fs.link(temporary,destination);}catch(error){if((error as NodeJS.ErrnoException).code!=='EEXIST')throw error;}
   }finally{if(ownedTemporary)await fs.unlink(temporary).catch(error=>{if((error as NodeJS.ErrnoException).code!=='ENOENT')throw error;});}
   const snap=files[files.length-1],retained={path:destination,sha256:r.sha256};
   await inspect(retained,this.storage.resolve(`jobs/${job.id}`),files,false);requireLive();
   const a:ArtifactRecordV1={id:artifactId,jobId:job.id,resultId:null,ownerId:owner,moduleId:'acg-paired-ibex',stepId:null,role,relativePath,mediaType:role==='sta'?'text/plain':'application/octet-stream',sizeBytes:snap.size,sha256:r.sha256,visibility:'private',createdAt:now};
   artifacts.push(a);return {artifact:{artifactId,role,sha256:r.sha256,sizeBytes:a.sizeBytes},bytes};
  };
  publication.finalSeal.artifactId=(await retain(seal,'staged-final-seal','pair')).artifact.artifactId;
  for(const kind of kinds){const entries=obj(verified.branches[kind].artifacts),expected=summary.branches[kind];
   if(canonical(Object.keys(entries).sort())!==canonical(Object.keys(expected.sourceHashes).sort()))throw Error('Scientific artifact inventory differs');
   const branch:AcgStagedFinalPublication['branches'][Kind]={jobId:job.id,artifacts:[]};
   for(const role of Object.keys(entries).sort()){const r=ref(entries[role]);if(r.sha256!==expected.sourceHashes[role])throw Error('Scientific artifact hash differs');const retained=await retain(r,role,kind,role==='sta');branch.artifacts.push(retained.artifact);if(role==='sta'&&(parsePairedTimingReport(retained.bytes!.toString('utf8')).clockName!==expected.timing.clockName||!timingMatchesWitness(retained.bytes!.toString('utf8'),expected.metrics.minimumClockPeriodNs,expected.metrics.fmaxMHz)))throw Error('Scientific timing report differs');}
   publication.branches[kind]=branch;
  }
  validateStagedFinalPublication(publication);requireLive();fenceFiles(files);
  // No filesystem awaits or external callbacks follow this atomic owner/job/publication fence.
  this.repos.database.transaction(()=>{
   requireLive();fenceFiles(files);
   if(db.prepare('SELECT 1 FROM acg_paired_staged_final_publications WHERE run_id=?').get(id))throw Error('Concurrent final publication');
   for(const a of artifacts){if(this.repos.artifacts.get(a.id))throw Error('Final artifact identity already registered');this.repos.artifacts.insert(a);}
   db.prepare('INSERT INTO acg_paired_staged_final_publications(run_id,owner_id,record_json) VALUES(?,?,?)').run(id,owner,JSON.stringify(publication));
   db.prepare("UPDATE acg_paired_ibex_runs SET status='succeeded',finished_at=? WHERE id=? AND owner_id=?").run(now,id,owner);
   db.prepare("UPDATE acg_paired_ibex_branches SET status='succeeded',finished_at=?,error_json=NULL WHERE run_id=?").run(now,id);
   db.prepare('UPDATE acg_paired_staged_runs SET updated_at=? WHERE run_id=?').run(now,id);
   this.repos.jobs.transition(job.id,'succeeded');
  });
  return 'published';
 }
}
