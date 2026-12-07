import {createHash} from 'node:crypto';
import {readFile,readdir,realpath,open} from 'node:fs/promises';
import path from 'node:path';
import type {StagedPlatformClient} from './stagedPlatformClient.ts';
type Ref={path:string;sha256:string};
type Identity={pid:number;pgid:number;startTicks:string;expectedArgv:string[]};
export type FailedOuter={spec:Ref;output:string;parentWitness:Ref;identity:Identity;stdout:string;launcher:Ref;supervisor:Ref};
const hash=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
async function checked(r:Ref,expected?:string){
 if(!r||!path.isAbsolute(r.path)||path.normalize(r.path)!==r.path||!/^[a-f0-9]{64}$/.test(r.sha256)||(expected&&r.path!==expected)||await realpath(r.path)!==r.path)throw new Error('Invalid cleanup reference');
 const b=await readFile(r.path);if(hash(b)!==r.sha256)throw new Error('Changed cleanup reference');return b;
}
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
/** A fresh complete /proc scan; only vanished processes are ignored. */
async function assertAbsent(ids:Identity[],groups:number[]){
 for(const e of await readdir('/proc')){
  if(!/^\d+$/.test(e))continue;
  let stat:string;try{stat=await readFile(`/proc/${e}/stat`,'utf8');}catch(error){const c=(error as NodeJS.ErrnoException).code;if(c==='ENOENT'||c==='ESRCH')continue;throw error;}
  const end=stat.lastIndexOf(')');if(end<0)throw new Error('Malformed process stat');const f=stat.slice(end+2).split(' ');
  if(f.length<20)throw new Error('Malformed process stat');if(f[0]==='Z')continue;
  const pid=Number(e),pgid=Number(f[2]);if(!Number.isSafeInteger(pgid)||!/^\d+$/.test(f[19]))throw new Error('Malformed process stat');if(groups.includes(pgid)||ids.some(x=>x.pid===pid&&x.startTicks===f[19]))throw new Error('Owned process remains');
 }
}
/** This combines an observed parent exit with locked no-inner evidence; never verifies science. */
export async function failedNoInnerCleanup(client:StagedPlatformClient,args:Record<string,unknown>,outer:FailedOuter,live:()=>boolean):Promise<Ref>{
 if(!live())throw new Error('Cleanup ownership lost');
 const run=args.run_ref as Ref,stage=args.stage;if(typeof stage!=='string'||!run||typeof run.path!=='string')throw new Error('Invalid run identity');
 const parent=JSON.parse((await checked(outer.parentWitness)).toString());
 if(parent.schemaVersion!=='acg.staged-launcher-parent-witness.v1'||!same(parent.spec,outer.spec)||parent.output!==outer.output||!same(parent.identity,outer.identity)||parent.exitCode!==1||parent.signal!==null||parent.terminated!==false||typeof parent.elapsedSeconds!=='number'||!Number.isFinite(parent.elapsedSeconds)||parent.elapsedSeconds<0||parent.stdout!==outer.stdout)throw new Error('Invalid actual parent observation');
 const envelope=JSON.parse(outer.stdout);const receipt=envelope.receipt as Ref;
 if(envelope.status!=='FAILED'||envelope.commandResult!==null)throw new Error('Not a failed transport');
 const rec=JSON.parse((await checked(receipt,path.join(outer.output,'receipt.json'))).toString());
 if(rec.schemaVersion!=='acg.staged-supervisor-transport.v1'||rec.status!=='FAILED'||!same(rec.spec,outer.spec)||!same(rec.source,outer.launcher)||!same(rec.supervisorSource,outer.supervisor)||rec.groupAbsent!==true||rec.supervisorCleanupVerified!==true||rec.commandResult!==null)throw new Error('Unverified failed transport');
 await checked(outer.spec);await checked(outer.launcher);await checked(outer.supervisor);
 const start=JSON.parse((await checked(rec.start,path.join(outer.output,'start.json'))).toString());
 if(!same(start.spec,outer.spec)||!same(start.source,outer.launcher))throw new Error('Changed transport start');
 const spec=JSON.parse((await checked(outer.spec)).toString());await checked(rec.completion,path.join(spec.output,'completion.json'));
 const observed=rec.parentObservation;
 if(!same(start.argv,[spec.python.path,outer.supervisor.path,outer.spec.path,outer.spec.sha256])||!observed||!same(observed.argv,[spec.python.path,outer.supervisor.path,outer.spec.path,outer.spec.sha256])||observed.timedOut!==false||observed.cancelled!==false||observed.groupAbsent!==true||typeof observed.exitCode!=='number'||typeof observed.elapsedSeconds!=='number'||!Number.isFinite(observed.elapsedSeconds)||observed.elapsedSeconds<0||!rec.descendants?.some((x:Identity)=>same(x,start.supervisor)))throw new Error('Invalid supervisor parent observation');
 const command=JSON.parse((await checked(spec.request)).toString());
 if(command.schemaVersion!=='acg.paired-staged-command.v1'||command.operation!=='dispatch_stage'||!same(command.arguments,args))throw new Error('Foreign dispatch command');
 const plain=[spec.python.path,outer.launcher.path,outer.spec.path,outer.spec.sha256,outer.output];
 if(!same(outer.identity.expectedArgv,plain)&&!same(outer.identity.expectedArgv,['/usr/bin/taskset','-c','11',...plain]))throw new Error('Foreign launcher command');
 if(!Array.isArray(rec.descendants)||!Array.isArray(rec.groups)||!rec.descendants.length||rec.descendants.some((i:Identity)=>!Number.isSafeInteger(i.pid)||!Number.isSafeInteger(i.pgid)||!/^\d+$/.test(i.startTicks))||!same([...new Set(rec.descendants.map((i:Identity)=>i.pgid))].sort((a:any,b:any)=>a-b),[...rec.groups].sort((a:number,b:number)=>a-b)))throw new Error('Invalid owned identities');
 const noInner=await client.command('no_inner_attempt_receipt',args,live) as Ref;
 const folder=path.dirname(noInner.path);const evidence=JSON.parse((await checked(noInner,path.join(folder,'no-inner-attempt.json'))).toString());
 if(evidence.schemaVersion!=='acg.fresh-no-inner-attempt.v1'||evidence.status!=='NO_INNER_ATTEMPT_NOT_A_PROCESS_CLEANUP'||!same(evidence.run,run)||evidence.stage!==stage||evidence.requiresOuterCleanup!==true||evidence.eligibleForFlow!==false||evidence.eligibleForPpa!==false)throw new Error('Invalid no-inner evidence');
 await assertAbsent([outer.identity,...rec.descendants],rec.groups);
 if(!live())throw new Error('Cleanup ownership lost');
 const result={schemaVersion:'acg.staged-no-inner-cleanup.v1',run,stage,parentWitness:outer.parentWitness,transportReceipt:receipt,noInner,eligibleForFlow:false,eligibleForPpa:false};
 const bytes=Buffer.from(JSON.stringify(result));const filename=path.join(folder,'outer-no-inner-cleanup.json');
 try{const f=await open(filename,'wx',0o600);try{await f.writeFile(bytes);await f.sync();}finally{await f.close();}const d=await open(folder,'r');try{await d.sync();}finally{await d.close();}}catch(error){if((error as NodeJS.ErrnoException).code!=='EEXIST'||!(await readFile(filename)).equals(bytes))throw error;}
 return {path:filename,sha256:hash(bytes)};
}
