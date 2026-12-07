/** Isolated reviewed diagnostic entrypoint; never imported into HTTP admission. */
import {createHash,randomUUID} from 'node:crypto';
import {mkdir,readFile,realpath,stat,writeFile} from 'node:fs/promises';
import {appendFileSync} from 'node:fs';
import path from 'node:path';
import {EdaDatabase} from '../../server/app/db/database.ts';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {WorkerFence} from '../../server/worker/fence.ts';
import {AcgPairedIbexRepository} from '../../server/modules/acgCellgen/pairedRepository.ts';
import {StagedJournal} from '../../server/modules/acgCellgen/stagedJournal.ts';
import {StagedCoordinator} from '../../server/modules/acgCellgen/stagedCoordinator.ts';
import {StagedPlatformClient,StagedPlatformInitializer} from '../../server/modules/acgCellgen/stagedPlatformClient.ts';
import {StagedPlatformRuntime} from '../../server/modules/acgCellgen/stagedPlatformRuntime.ts';
import {StagedFullDiagnosticDispatch,boundedOperation} from '../../server/modules/acgCellgen/stagedFullDiagnosticDispatch.ts';
import {runStagedFullDiagnostic} from '../../server/modules/acgCellgen/stagedFullDiagnosticHarness.ts';
type Ref={path:string;sha256:string};
const hash=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
async function checked(r:Ref){if(!r||!path.isAbsolute(r.path)||path.normalize(r.path)!==r.path||await realpath(r.path)!==r.path||!/^[a-f0-9]{64}$/.test(r.sha256))throw new Error('Invalid diagnostic input ref');const data=await readFile(r.path);if(hash(data)!==r.sha256)throw new Error('Diagnostic input changed');return data;}
async function main(){
 const [filename,digest]=process.argv.slice(2);if(process.argv.length!==4)throw new Error('Expected reviewed plan path and hash');
 const planRef={path:filename,sha256:digest};const bytes=await checked(planRef);if(bytes.length>1048576)throw new Error('Plan too large');
 const p=JSON.parse(bytes.toString('utf8'));
 if(p.schemaVersion!=='acg.staged-journal-diagnostic.v1'||p.cpu!==11||p.wholeSeconds!==40340||p.metadataSeconds!==300||p.stageCount!==12)throw new Error('Invalid diagnostic bounds');
 const affinity=(await readFile('/proc/self/status','utf8')).match(/^Cpus_allowed_list:\s*(.+)$/m)?.[1];if(affinity!=='11')throw new Error('CPU11 singleton affinity required');
 if(!path.isAbsolute(p.workRoot)||await realpath(p.workRoot)!==p.workRoot)throw new Error('Invalid diagnostic root');
 for(const source of p.sources as Ref[])await checked(source);
 const input=JSON.parse((await checked(p.recipeInputs)).toString('utf8'));await checked(p.resourcePool);
 if(!input.common||!input.branches)throw new Error('Invalid recipe input');
 const root=path.join(p.workRoot,'actual');await mkdir(root,{mode:0o700});
 const fence=new WorkerFence(root,()=>{});await fence.acquire();
 const dbPath=path.join(root,'journal.sqlite');try{await stat(dbPath);throw new Error('Existing journal forbidden');}catch(e){if((e as NodeJS.ErrnoException).code!=='ENOENT')throw e;}
 const db=new EdaDatabase(dbPath);db.migrate();const repos=makeRepositories(db),token=randomUUID();
 db.transaction(()=>{db.sqlite.prepare('UPDATE worker_fence_generation SET token=? WHERE id=1').run(token);});
 const owned=()=>fence.isHeld()&&db.sqlite.prepare('SELECT token FROM worker_fence_generation WHERE id=1').get()?.token===token;
 const owner=repos.users.create({username:'staged-diagnostic-owner',password:randomUUID()+' diagnostic'}).id;const id=randomUUID();
 db.sqlite.prepare("INSERT INTO acg_paired_ibex_runs(id,owner_id,request_key,plan_sha256,plan_json,status,created_at) VALUES(?,?,?,?,?,'queued',?)").run(id,owner,randomUUID(),digest,JSON.stringify({schemaVersion:'acg.staged-diagnostic-only.v1',plan:planRef}),new Date().toISOString());
 for(const kind of ['reference','treatment'])db.sqlite.prepare("INSERT INTO acg_paired_ibex_branches(id,run_id,kind,status,created_at) VALUES(?,?,?,'pending',?)").run(randomUUID(),id,kind,new Date().toISOString());
 const pair=new AcgPairedIbexRepository(repos,{} as never),journal=new StagedJournal(pair,owned);
 const commands=path.join(root,'commands'),runs=path.join(root,'runs'),dispatch=path.join(root,'dispatch');await mkdir(runs);await mkdir(dispatch);
 const phases=path.join(root,'phases.jsonl');
 const record=async<T>(operation:string,fn:()=>Promise<T>):Promise<T>=>{const started=performance.now();try{const result=await fn();appendFileSync(phases,JSON.stringify({operation,status:'PASS',elapsedSeconds:(performance.now()-started)/1000})+'\n',{mode:0o600});return result;}catch(e){appendFileSync(phases,JSON.stringify({operation,status:'FAIL',elapsedSeconds:(performance.now()-started)/1000})+'\n',{mode:0o600});throw e;}};
 const client=new class extends StagedPlatformClient { override command(...args:Parameters<StagedPlatformClient['command']>){return record(args[0],()=>boundedOperation(300000,args[2],live=>super.command(args[0],args[1],live))); } }({...p.metadata,commandRoot:commands});
 const initializer=new StagedPlatformInitializer(client,runs,{common:input.common,branches:input.branches},()=>owned()&&pair.authorized(owner),p.resourcePool);
 const bridge=new class extends StagedFullDiagnosticDispatch { override command(...args:Parameters<StagedFullDiagnosticDispatch['command']>){return args[0]==='dispatch_stage'?record('dispatch_stage',()=>super.command(...args)):super.command(...args);} }(client,{...p.dispatch,root:dispatch});
 const coordinator=new StagedCoordinator(journal,new StagedPlatformRuntime(journal,initializer,bridge));
 const started=Date.now();let completed=false;
 try{
  const result=await runStagedFullDiagnostic(journal,coordinator,owner,id);
  for(const source of p.sources as Ref[])await checked(source);
  const value={schemaVersion:'acg.staged-journal-diagnostic-result.v1',plan:planRef,owner,runId:id,journal:dbPath,result,elapsedSeconds:(Date.now()-started)/1000,eligibleForFlow:false,eligibleForPpa:false};
  await writeFile(path.join(root,'result.json'),JSON.stringify(value,null,2)+'\n',{flag:'wx',mode:0o600});
  console.log(JSON.stringify({status:result.status,result:path.join(root,'result.json')}));completed=true;
 }catch(error){
  // Cancellation is best effort; its failure or deadline never proves cleanup.
  try{journal.requestCancel(owner,id);}catch{}
  await Promise.race([coordinator.runtime!.requestCancel(owner,id).catch(()=>{}),new Promise<void>(resolve=>setTimeout(resolve,10000))]);
  throw error;
 }finally{
  // On failure the external supervisor tears down the entire process tree.
  // Keep the fence and DB alive until then; never claim uncertain cleanup.
  if(completed){db.close();await fence.release();}
 }
}
main().catch(e=>{console.error(e instanceof Error?e.stack:String(e));process.exit(1);});
