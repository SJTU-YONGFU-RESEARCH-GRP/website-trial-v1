import fs from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import { isDeepStrictEqual } from 'node:util';

export interface GoldenExecutionRef { path: string; sha256: string }
export interface GoldenExecutionPolicy {
 schemaVersion: 'acg.golden-pv-execution.v1'; python: GoldenExecutionRef; helper: GoldenExecutionRef;
 resourcePool: GoldenExecutionRef; outputRoot: string; cpu: 11; wholeSeconds: 150; cleanupSeconds: 20;
 containerSeconds: 90; pidsLimit: 64; cpuContainment?: 'entry-affinity';
}
const keys = (v: object, expected: string[]) => Object.keys(v).sort().join('|') === expected.sort().join('|');
const sha = (v: Buffer) => createHash('sha256').update(v).digest('hex');
const hashPattern = /^[a-f0-9]{64}$/;
async function canonical(filename: string): Promise<void> {
 if (typeof filename !== 'string' || !path.isAbsolute(filename) || path.normalize(filename) !== filename || /[:\r\n]/.test(filename) || await fs.realpath(filename) !== filename) throw Error('Noncanonical golden execution path');
}
/** Stream large executable pins; only JSON has the small-document limit. */
async function checked(ref: GoldenExecutionRef, json = false): Promise<Buffer | undefined> {
 if (!ref || !keys(ref, ['path','sha256']) || !hashPattern.test(ref.sha256)) throw Error('Invalid golden execution reference');
 await canonical(ref.path);
 const handle = await fs.open(ref.path, 'r');
 try {
  const stat = await handle.stat(); if (!stat.isFile() || (json && stat.size > 1024 * 1024)) throw Error('Invalid golden execution file');
  const hash = createHash('sha256'), chunks: Buffer[] = []; let size = 0;
  for await (const chunk of handle.createReadStream({ autoClose: false })) { const b = Buffer.from(chunk); hash.update(b); if (json) { size += b.length; if (size > 1024 * 1024) throw Error('Golden JSON too large'); chunks.push(b); } }
  if (hash.digest('hex') !== ref.sha256) throw Error('Golden execution hash differs');
  return json ? Buffer.concat(chunks) : undefined;
 } finally { await handle.close(); }
}
/** Pure host preflight: never claims a CPU or invokes a native executable. */
export async function prepareGoldenPvExecution(ref: GoldenExecutionRef): Promise<GoldenExecutionPolicy> {
 const value = JSON.parse((await checked(ref, true))!.toString('utf8')) as GoldenExecutionPolicy;
 if (!value || !(keys(value, ['schemaVersion','python','helper','resourcePool','outputRoot','cpu','wholeSeconds','cleanupSeconds','containerSeconds','pidsLimit']) || (keys(value, ['schemaVersion','python','helper','resourcePool','outputRoot','cpu','wholeSeconds','cleanupSeconds','containerSeconds','pidsLimit','cpuContainment']) && value.cpuContainment === 'entry-affinity')) || value.schemaVersion !== 'acg.golden-pv-execution.v1' || value.cpu !== 11 || value.wholeSeconds !== 150 || value.cleanupSeconds !== 20 || value.containerSeconds !== 90 || value.pidsLimit !== 64) throw Error('Invalid private golden execution policy');
 await checked(value.python); await checked(value.helper);
 const pool = JSON.parse((await checked(value.resourcePool, true))!.toString('utf8'));
 if (!pool || !keys(pool, ['schemaVersion','allowedCPUs','maxConcurrent','threadsPerNative','lockRoot','externalOwners']) || pool.schemaVersion !== 'acg.fresh-stage-resource-pool.v1' || JSON.stringify(pool.allowedCPUs) !== JSON.stringify([10,11,12,13,14,15,16,17,18,19]) || pool.maxConcurrent !== 10 || pool.threadsPerNative !== 1 || !Array.isArray(pool.externalOwners)) throw Error('Invalid shared golden CPU pool');
 const owners = new Set<number>();
 for (const item of pool.externalOwners) { if (!item || !keys(item, ['cpu','owner']) || !Number.isInteger(item.cpu) || !pool.allowedCPUs.includes(item.cpu) || owners.has(item.cpu)) throw Error('Ambiguous golden CPU exclusions'); owners.add(item.cpu); await checked(item.owner); }
 if (pool.allowedCPUs.filter((cpu: number) => !owners.has(cpu)).join(',') !== '11') throw Error('Private golden policy must expose CPU11 alone');
 for (const dir of [pool.lockRoot, value.outputRoot]) { await canonical(dir); if (!(await fs.stat(dir)).isDirectory()) throw Error('Golden execution directory missing'); }
 return value;
}
// Authenticate and execute the SAME helper bytes. No import loader reread or caller environment.
export const GOLDEN_HELPER_BOOTSTRAP = "import hashlib,sys; p,h=sys.argv[1:3]; b=open(p,'rb').read(); hashlib.sha256(b).hexdigest()==h or sys.exit('helper hash differs'); sys.argv=[p,*sys.argv[3:]]; exec(compile(b,p,'exec'),{'__name__':'__main__','__file__':p})";
interface ParentWait { argv: string[]; pid: number; pgid: number; startTicks: number; exitCode: number | null; signal: NodeJS.Signals | null; waitObserved: true; groupsAbsent: boolean }
async function startTicks(pid: number): Promise<number> {
 const text = await fs.readFile(`/proc/${pid}/stat`,'utf8'); const fields = text.slice(text.lastIndexOf(')')+2).trim().split(/\s+/);
 const ticks = Number(fields[19]); if(!Number.isSafeInteger(ticks)||ticks<=0)throw Error('Unknown actual holder identity'); return ticks;
}
const pause = (ms: number) => new Promise(resolve=>setTimeout(resolve,ms));
function invoke(policy: GoldenExecutionPolicy, ref: GoldenExecutionRef, request: Buffer, deadline: number, cancellation: AbortSignal, audit = false): Promise<{output: string;parent: ParentWait;failure: Error | null}> {
 return new Promise((resolve,reject)=>{
  const argv = [policy.python.path,'-I','-B','-c',GOLDEN_HELPER_BOOTSTRAP,policy.helper.path,policy.helper.sha256,ref.path,ref.sha256,...(audit?['--audit-cleanup']:[])];
  // Check the absolute budget again HERE: a timed-out preflight cannot later spawn.
  if(cancellation.aborted || performance.now()>=deadline-(audit?5000:23000)) { reject(Error('Golden spawn deadline/cancellation'));return; }
  const child=spawn(argv[0]!,argv.slice(1),{detached:true,stdio:['pipe','pipe','pipe'],env:{PATH:'/usr/bin:/bin',PYTHONDONTWRITEBYTECODE:'1'}});
  const actualTicks = child.pid ? startTicks(child.pid) : Promise.reject(Error('Holder did not spawn'));
  actualTicks.catch(()=>{});
  let output=Buffer.alloc(0),error=Buffer.alloc(0),failure:Error|null=null,hard:ReturnType<typeof setTimeout>|undefined;
  const kill=(sig:NodeJS.Signals|0)=>{ if(!child.pid)return true;try{process.kill(-child.pid,sig);return false;}catch(e){if((e as NodeJS.ErrnoException).code==='ESRCH')return true;failure??=e as Error;return false;} };
  const stop=(why:string)=>{failure??=Error(why);kill('SIGTERM');hard??=setTimeout(()=>kill('SIGKILL'),3000);};
  const abort=()=>stop('Golden whole deadline/cancellation');cancellation.addEventListener('abort',abort,{once:true});
  const timer=setTimeout(()=>stop('Golden whole deadline'),Math.max(1,deadline-performance.now()-3000));
  const append=(before:Buffer,b:Buffer)=>{if(before.length+b.length>1024*1024){stop('Golden output limit');return before;}return Buffer.concat([before,b]);};
  child.stdout.on('data',(b:Buffer)=>{output=append(output,b);});child.stderr.on('data',(b:Buffer)=>{error=append(error,b);});
  child.stdin.on('error',()=>{failure??=Error('Golden input failed');});child.on('error',e=>{failure??=e;});
  child.on('close',async(code,signal)=>{
   // Leader close never cancels cleanup. Kill/probe this private PG even if a
   // TERM-ignoring descendant closed stdio and outlived the leader.
   kill('SIGKILL');let absent=kill(0);const until=Math.min(deadline,performance.now()+1500);
   while(!absent&&performance.now()<until){await pause(25);absent=kill(0);}
   clearTimeout(timer);if(hard)clearTimeout(hard);cancellation.removeEventListener('abort',abort);
   try { const ticks=await actualTicks;if(!absent)failure??=Error('Private holder group cleanup uncertain');resolve({output:output.toString('utf8'),parent:{argv,pid:child.pid!,pgid:child.pid!,startTicks:ticks,exitCode:code,signal,waitObserved:true,groupsAbsent:absent},failure}); } catch(e){reject(e);}
  });
  child.stdin.end(request);
 });
}
async function checkedReceipt(policy: GoldenExecutionPolicy, result: any): Promise<any> {
 await canonical(result.receipt.path);const relative=path.relative(policy.outputRoot,result.receipt.path);
 if(!relative||relative.startsWith('..')||path.isAbsolute(relative))throw Error('Golden receipt outside private root');
 return JSON.parse((await checked(result.receipt,true))!.toString('utf8'));
}
async function runUnderDeadline(began: number, cancellation: AbortSignal, trust: unknown, cases: unknown[], ref?: GoldenExecutionRef): Promise<boolean> {
 if(!ref)throw Error('No private golden execution policy configured');
 const deadline=began+150000,policy=await prepareGoldenPvExecution(ref);
 const request=Buffer.from(JSON.stringify({schemaVersion:'acg.golden-pv-check-request.v1',trust,cases}));
 if(request.length>1024*1024)throw Error('Golden request too large');
 const actual=await invoke(policy,ref,request,deadline,cancellation);const result=JSON.parse(actual.output);
 if(!result||!keys(result,['schemaVersion','verified','cleanupConfirmed','status','receipt'])||result.schemaVersion!=='acg.golden-pv-execution-result.v1'||typeof result.verified!=='boolean'||typeof result.cleanupConfirmed!=='boolean'||typeof result.status!=='string')throw Error('Malformed golden holder result');
 const receipt=await checkedReceipt(policy,result);
 if(receipt.policy?.path!==ref.path||receipt.policy?.sha256!==ref.sha256||receipt.requestSha256!==sha(request)||receipt.verified!==result.verified||receipt.cleanupConfirmed!==result.cleanupConfirmed||receipt.status!==result.status)throw Error('Golden receipt differs');
 let released=false;
 if(receipt.claim && actual.parent.exitCode!==null && actual.parent.signal===null && actual.parent.groupsAbsent){
  const auditRequest=Buffer.from(JSON.stringify({schemaVersion:'acg.golden-pv-cleanup-request.v1',execution:result.receipt,parent:actual.parent}));
  const audit=await invoke(policy,ref,auditRequest,deadline,cancellation,true);const observation=JSON.parse(audit.output);
  if(audit.failure||audit.parent.exitCode!==0||audit.parent.signal||!audit.parent.groupsAbsent||!observation||!keys(observation,['schemaVersion','cleanupConfirmed','release'])||observation.schemaVersion!=='acg.golden-pv-cleanup-audit-result.v1'||observation.cleanupConfirmed!==true)throw Error('Independent golden cleanup unavailable');
  const release=await checkedReceipt(policy,{receipt:observation.release});
  if(!isDeepStrictEqual(release.execution,result.receipt)||!isDeepStrictEqual(release.parent,actual.parent)||release.containerAbsent!==true||release.groupsAbsent!==true)throw Error('Independent release binding differs');
  released=true;
 }
 await checked(ref,true);await checked(policy.python);await checked(policy.helper);
 if(performance.now()>=deadline||cancellation.aborted)throw Error('Golden postflight exceeded whole deadline');
 return !actual.failure && actual.parent.exitCode===0 && actual.parent.signal===null && actual.parent.groupsAbsent && released && result.verified===true && result.cleanupConfirmed===true && result.status==='VERIFIED';
}
/** DEFAULT checker only; unavailable without an independent actual-wait cleanup audit. */
export async function runGoldenPvExecution(trust: unknown,cases: unknown[],ref?:GoldenExecutionRef):Promise<boolean>{
 const began=performance.now(),cancellation=new AbortController();let timer:ReturnType<typeof setTimeout>|undefined;
 const timeout=new Promise<never>((_resolve,reject)=>{timer=setTimeout(()=>{cancellation.abort();reject(Error('Golden whole-invocation deadline'));},150000);});
 try{return await Promise.race([runUnderDeadline(began,cancellation.signal,trust,cases,ref),timeout]);}finally{if(timer)clearTimeout(timer);}
}
