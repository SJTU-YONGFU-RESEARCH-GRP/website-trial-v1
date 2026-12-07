import { transportValuesEqual } from './stagedTransportEquality.ts';
import { spawn } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, readFile, realpath, open } from 'node:fs/promises';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import type { StagedCommandBridge } from './stagedPlatformRuntime.ts';
import { failedNoInnerCleanup, type FailedOuter } from './stagedFailedOuterCleanup.ts';
import type { StagedPlatformClient } from './stagedPlatformClient.ts';

type Ref = Readonly<{path:string;sha256:string}>;
type Pin = Readonly<{python:Ref;supervisor:Ref;controller:Ref;launcher:Ref;closure:ReadonlyArray<Ref>;root:string}>;
// Whole producer limits; the launcher adds 420 seconds for preparation and cleanup.
export const STAGED_PRODUCER_WALL_SECONDS:Readonly<Record<string,number>>=Object.freeze({'rtl-map':900,'initial-placement':660,repair:600,floorplan:300,placement:2100,cts:2100,'domain-pg':5500,'global-route':2700,'detail-route':2700,'fill-export':1400,'final-gds':2700,ppa:1400});
const hash=(b:Buffer|string)=>createHash('sha256').update(b).digest('hex');
const valid=(r:Ref)=>path.isAbsolute(r.path)&&path.normalize(r.path)===r.path&&/^[a-f0-9]{64}$/.test(r.sha256);
async function check(r:Ref){if(!valid(r)||await realpath(r.path)!==r.path||hash(await readFile(r.path))!==r.sha256)throw new Error('Dispatch source identity changed');}
async function writeRef(p:string,obj:unknown):Promise<Ref>{const data=Buffer.from(JSON.stringify(obj));const f=await open(p,'wx',0o600);try{await f.writeFile(data);await f.sync();}finally{await f.close();}const dir=await open(path.dirname(p),'r');try{await dir.sync();}finally{await dir.close();}return {path:p,sha256:hash(data)};}
type LauncherIdentity = Readonly<{pid:number;pgid:number;startTicks:string;expectedArgv:string[]}>;
type LauncherResult = {code:number|null;signal:NodeJS.Signals|null;stdout:string;terminated:boolean;identity:LauncherIdentity|null};
/** The process may already have exited; in that case no identity proof is available. */
function launcherIdentity(pid:number|undefined,argv:string[]):LauncherIdentity|null {
 if(!pid)return null;
 try {
  const stat=readFileSync(`/proc/${pid}/stat`,'utf8');const end=stat.lastIndexOf(')');
  if(end<0)return null;const fields=stat.slice(end+2).split(' ');
  const pgid=Number(fields[2]),startTicks=fields[19];
  if(!Number.isSafeInteger(pgid)||pgid<=0||!/^\d+$/.test(startTicks))return null;
  return {pid,pgid,startTicks,expectedArgv:argv};
 } catch { return null; }
}
/** A witness is an actual parent observation, not cleanup authorization. */
export class FailedProductionTransport extends Error {
 constructor(readonly observation:LauncherResult, readonly spec:Ref, readonly output:string, readonly parentWitness:Ref|null){super('Diagnostic dispatch did not complete cleanly');}
}
/** Timeout is an uncertain failure, never evidence that descendants are gone. */
export function runProductionBoundedLauncher(executable:string,argv:string[],remaining:number,live:()=>boolean):Promise<LauncherResult> {
 return new Promise((resolve,reject)=>{
  const proc=spawn('/usr/bin/taskset',['-c','11',executable,...argv],{env:{PATH:'/usr/bin:/bin',LC_ALL:'C',PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1',OMP_NUM_THREADS:'1',OPENBLAS_NUM_THREADS:'1',MKL_NUM_THREADS:'1'},stdio:['ignore','pipe','pipe']});
  const identity=launcherIdentity(proc.pid,['/usr/bin/taskset','-c','11',executable,...argv]);
  let stdout='',terminated=false,settled=false;
  const finish=(error?:Error,value?:LauncherResult)=>{
   if(settled)return;settled=true;clearInterval(monitor);clearTimeout(term);clearTimeout(hard);
   if(error)reject(error);else resolve(value!);
  };
  proc.stdout.setEncoding('utf8');proc.stdout.on('data',(s:string)=>{stdout+=s;if(stdout.length>1048576&&!terminated){terminated=true;proc.kill('SIGTERM');}});proc.stderr.resume();
  const monitor=setInterval(()=>{if(!live()&&!terminated){terminated=true;proc.kill('SIGTERM');}},250);
  const term=setTimeout(()=>{terminated=true;proc.kill('SIGTERM');},Math.max(0,remaining-Math.min(4000,remaining/4)));
  const hard=setTimeout(()=>{terminated=true;proc.kill('SIGKILL');proc.stdout.destroy();proc.stderr.destroy();finish(new Error('Diagnostic launcher deadline; cleanup unknown'));},remaining);
  proc.once('error',e=>finish(e));
  proc.once('close',(code,signal)=>finish(undefined,{code,signal,stdout,terminated,identity}));
 });
}
export async function boundedOperation<T>(milliseconds:number,live:()=>boolean,work:(live:()=>boolean)=>Promise<T>):Promise<T> {
 let expired=false;let timer:ReturnType<typeof setTimeout>;
 const deadline=new Promise<never>((_,reject)=>{timer=setTimeout(()=>{expired=true;reject(new Error('Diagnostic dispatch deadline; cleanup unknown'));},milliseconds);});
 try{return await Promise.race([work(()=>!expired&&live()),deadline]);}finally{clearTimeout(timer!);}
}
/** Dedicated CPU 11 capacity-one bridge. Pins are private server configuration. */
export class StagedProductionDispatch implements StagedCommandBridge {
 private readonly failed=new Map<string,FailedOuter>();
 constructor(private readonly metadata:StagedPlatformClient,private readonly pin:Pin){
  if(!pin.closure.some(r=>r.path==='/usr/bin/taskset')||!path.isAbsolute(pin.root)||path.normalize(pin.root)!==pin.root||![pin.python,pin.supervisor,pin.controller,pin.launcher,...pin.closure].every(valid)||!pin.closure.length)throw new Error('Invalid diagnostic source pin');
 }
 async command(operation:'prepare_stage'|'dispatch_stage'|'check_stage'|'cleanup'|'cancel',args:Record<string,unknown>,live:()=>boolean):Promise<unknown>{
  if(operation==='cleanup'){
   try{return await this.metadata.command(operation,args,live);}catch(error){
    const observed=this.failed.get(JSON.stringify(args));if(!observed)throw error;
    return failedNoInnerCleanup(this.metadata,args,observed,live);
   }
  }
  if(operation!=='dispatch_stage')return this.metadata.command(operation,args,live);
  const keys=Object.keys(args).sort().join(','); const stage=args.stage;
  if(keys!=='run_ref,stage'||typeof stage!=='string'||!Object.hasOwn(STAGED_PRODUCER_WALL_SECONDS,stage)||!live())throw new Error('Diagnostic stage unavailable');
  const wall=STAGED_PRODUCER_WALL_SECONDS[stage]+420;
  return boundedOperation(wall*1000,live,async guarded=>{
  live=guarded;
  const started=performance.now();
  const sources=[this.pin.python,this.pin.supervisor,this.pin.controller,this.pin.launcher,...this.pin.closure];
  for(const source of sources)await check(source);
  if(!live()||await realpath(this.pin.root)!==this.pin.root)throw new Error('Diagnostic authorization or root changed');
  const folder=path.join(this.pin.root,randomUUID()); await mkdir(folder,{mode:0o700});
  const command=await writeRef(path.join(folder,'command.json'),{schemaVersion:'acg.paired-staged-command.v1',operation,arguments:args});
  const ownerLease={schemaVersion:'acg.staged-diagnostic-outer-lease.v1',cpu:11,threads:1,stage,commandSha256:command.sha256};
  const lease=await writeRef(path.join(folder,'lease.json'),ownerLease);
  const spec=await writeRef(path.join(folder,'spec.json'),{schemaVersion:'acg.fresh-invocation-supervisor.v1',source:this.pin.supervisor,request:command,lease,python:this.pin.python,runner:this.pin.controller,stage,nativeRoot:path.join(folder,'unused-native-root'),cpu:11,threads:1,wallSeconds:wall,cleanupSeconds:4,output:path.join(folder,'supervisor'),expectedLease:ownerLease,inputs:[this.pin.launcher,...this.pin.closure]});
  for(const source of sources)await check(source);
  if(!live())throw new Error('Diagnostic authorization or fence lost');
  const output=path.join(folder,'transport');
  const remaining=wall*1000-(performance.now()-started);if(remaining<=0)throw new Error('Diagnostic preflight exceeded bound');
  const result=await runProductionBoundedLauncher(this.pin.python.path,[this.pin.launcher.path,spec.path,spec.sha256,output],remaining,live);
  if(result.terminated||result.code!==0||result.signal||performance.now()-started>wall*1000){
   let parentWitness:Ref|null=null;
   if(!result.terminated&&result.identity&&performance.now()-started<=wall*1000){
    parentWitness=await writeRef(path.join(folder,'parent-witness.json'),{schemaVersion:'acg.staged-launcher-parent-witness.v1',spec,output,identity:result.identity,exitCode:result.code,signal:result.signal,terminated:result.terminated,elapsedSeconds:(performance.now()-started)/1000,stdout:result.stdout});
   }
   if(parentWitness&&result.identity)this.failed.set(JSON.stringify(args),{spec,output,parentWitness,identity:result.identity,stdout:result.stdout,launcher:this.pin.launcher,supervisor:this.pin.supervisor});
   throw new FailedProductionTransport(result,spec,output,parentWitness);
  }
  for(const source of sources)await check(source);
  if(!live())throw new Error('Diagnostic authorization or fence lost');
  const envelope=JSON.parse(result.stdout) as Record<string,unknown>;
  if(envelope.status!=='VERIFIED_DISPATCH'||!envelope.receipt||!envelope.commandResult)throw new Error('Unverified diagnostic dispatch');
  const receipt=envelope.receipt as Ref; if(receipt.path!==path.join(output,'receipt.json'))throw new Error('Foreign transport receipt');await check(receipt);
  const record=JSON.parse((await readFile(receipt.path)).toString('utf8')) as Record<string,unknown>;
  if(record.schemaVersion!=='acg.staged-supervisor-transport.v1'||record.status!=='VERIFIED_DISPATCH'||!transportValuesEqual(record.source,this.pin.launcher)||!transportValuesEqual(record.supervisorSource,this.pin.supervisor)||!transportValuesEqual(record.spec,spec)||record.groupAbsent!==true||record.supervisorCleanupVerified!==true||!transportValuesEqual(record.commandResult,envelope.commandResult)||performance.now()-started>wall*1000)throw new Error('Transport receipt differs');
  const value=envelope.commandResult as Record<string,unknown>;
  if(value.schemaVersion!=='acg.paired-staged-command-result.v1'||value.operation!=='dispatch_stage'||value.ok!==true||!Object.hasOwn(value,'value')||!live())throw new Error('Invalid dispatch command result');
  return value.value;
  });
 }
}
