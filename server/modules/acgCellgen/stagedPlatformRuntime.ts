import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { STAGED_STEPS, type HashedRef, type SealCandidate, type StagedJournal, type StagedStep } from './stagedJournal.ts';
import type { StagedRuntime } from './stagedCoordinator.ts';

/** Server-private command bridge. Dispatch is provided only by the reviewed, pinned coordinator. */
export interface StagedCommandBridge {
 command(operation:'prepare_stage'|'dispatch_stage'|'check_stage'|'cleanup'|'cancel',args:Record<string,unknown>,live:()=>boolean):Promise<unknown>;
}
export interface StagedInitializer {
 initialize(owner:string,run:string):Promise<{recipe:HashedRef;commonLockSha256:string;run:HashedRef}>;
}
const digest=(data:Buffer)=>createHash('sha256').update(data).digest('hex');
function ref(value:unknown):HashedRef {
 if(!value || typeof value!=='object'||Array.isArray(value))throw new Error('Invalid staged reference');
 const x=value as Record<string,unknown>;
 if(Object.keys(x).sort().join(',')!=='path,sha256'||typeof x.path!=='string'||!path.isAbsolute(x.path)||path.normalize(x.path)!==x.path||typeof x.sha256!=='string'||!/^[a-f0-9]{64}$/.test(x.sha256))throw new Error('Invalid staged reference');
 return {path:x.path,sha256:x.sha256};
}
async function checked(value:unknown,expected:string):Promise<HashedRef>{
 const x=ref(value);if(x.path!==expected||digest(await readFile(x.path))!==x.sha256)throw new Error('Staged output identity changed');return x;
}
/** No caller-supplied paths or leases. DB attempt is durable before the private resource-owning dispatch. */
export class StagedPlatformRuntime implements StagedRuntime {
 constructor(private readonly journal:StagedJournal,private readonly initializer:StagedInitializer,private readonly client:StagedCommandBridge,private readonly binding:(owner:string,id:string)=>boolean=()=>true,private readonly cleanupBinding:(owner:string,id:string)=>boolean=binding) {}
 private available(owner:string,id:string):boolean {
  const pair=this.journal.pair.get(owner,id);
  return this.binding(owner,id)&&this.journal.ownsFence()&&this.journal.pair.authorized(owner)&&!!pair&&!pair.cancel_requested&&['queued','running'].includes(String(pair.status));
 }
 // Cancellation and OS cleanup remain permitted after revocation/fence loss for the owned run.
 private owned(owner:string,id:string):boolean{return this.cleanupBinding(owner,id)&&!!this.journal.pair.get(owner,id)&&!!this.journal.get(owner,id);}
 private async identity(owner:string,id:string,stage?:StagedStep):Promise<{run:HashedRef;folder:string}> {
  const row=this.journal.get(owner,id);if(!row)throw new Error('Missing staged run');
  const run=ref(JSON.parse(String(row.run_ref_json)));if(digest(await readFile(run.path))!==run.sha256)throw new Error('Staged run identity changed');
  const folder=stage?path.join(path.dirname(run.path),`${String(STAGED_STEPS.indexOf(stage)).padStart(2,'0')}-${stage}`):path.dirname(run.path);
  return {run,folder};
 }
 initialize(owner:string,id:string){return this.initializer.initialize(owner,id);}
 async prepare(owner:string,id:string,stage:StagedStep):Promise<{intent:HashedRef}> {
  if(!this.available(owner,id))throw new Error('Staged submission binding or authorization lost');
  const {run,folder}=await this.identity(owner,id,stage),live=()=>this.available(owner,id);
  const intent=await checked(await this.client.command('prepare_stage',{run_ref:run,stage},live),path.join(folder,'intent.json'));
  if(!live())throw new Error('Staged authorization or fence lost');return {intent};
 }
 async dispatch(owner:string,id:string,stage:StagedStep):Promise<void> {
  if(!this.available(owner,id))throw new Error('Staged submission binding or authorization lost');
  const {run,folder}=await this.identity(owner,id,stage);
  const attempt=this.journal.attempt(owner,id,stage),row=this.journal.get(owner,id);
  if(!attempt||attempt.state!=='attempted'||!row||row.current_stage!==stage||row.state!=='attempted')throw new Error('No durable staged attempt');
  await checked(JSON.parse(String(attempt.intent_json)),path.join(folder,'intent.json'));
  await this.client.command('dispatch_stage',{run_ref:run,stage},()=>this.available(owner,id));
 }
 async requestCancel(owner:string,id:string):Promise<void> {
  const {run}=await this.identity(owner,id);
  await this.client.command('cancel',{run_ref:run,reason:'server cancellation or authorization/fence loss'},()=>this.owned(owner,id));
 }
 async verifyCleanup(owner:string,id:string,stage:StagedStep):Promise<HashedRef> {
  const {run,folder}=await this.identity(owner,id,stage);
  const result=ref(await this.client.command('cleanup',{run_ref:run,stage},()=>this.owned(owner,id)));
  const expected=result.path===path.join(folder,'outer-no-inner-cleanup.json')?'outer-no-inner-cleanup.json':'cleanup.json';
  return checked(result,path.join(folder,expected));
 }
 async verifyStage(owner:string,id:string,stage:StagedStep):Promise<SealCandidate> {
  if(!this.available(owner,id))throw new Error('Staged submission binding or authorization lost');
  const {run,folder}=await this.identity(owner,id,stage),live=()=>this.available(owner,id);
  const result=await this.client.command('check_stage',{run_ref:run,stage},live);
  if(!result||typeof result!=='object'||Array.isArray(result))throw new Error('Invalid seal candidate');
  const candidate=result as Record<string,unknown>;
  if(Object.keys(candidate).sort().join(',')!=='bytesBase64,path,sha256'||candidate.path!==path.join(folder,'verified.json')||typeof candidate.sha256!=='string'||typeof candidate.bytesBase64!=='string')throw new Error('Invalid seal candidate');
  const bytes=Buffer.from(candidate.bytesBase64,'base64');
  if(bytes.length>1048576||bytes.toString('base64')!==candidate.bytesBase64||digest(bytes)!==candidate.sha256||!live())throw new Error('Invalid seal candidate');
  return {path:candidate.path,sha256:candidate.sha256,bytesBase64:candidate.bytesBase64};
 }
}
