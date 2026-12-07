import { afterEach, describe, expect, it, vi } from 'vitest';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import { createHash } from 'node:crypto';
import { prepareGoldenPvExecution, runGoldenPvExecution } from '../../server/modules/acgCellgen/goldenPvExecution.ts';
const roots: string[] = [];
const sha = (b: Buffer) => createHash('sha256').update(b).digest('hex');
afterEach(async () => { vi.useRealTimers();vi.restoreAllMocks(); await Promise.all(roots.splice(0).map(p => fs.rm(p, { recursive: true, force: true }))); });
// Harmless real Python child only: no Podman/native PV, resource claim, or container.
async function fixture(extra = '') {
 const root = await fs.mkdtemp(path.join(os.tmpdir(),'golden-execution-')); roots.push(root);
 const put = async (name: string, text: string) => { const p = path.join(root,name), b = Buffer.from(text); await fs.writeFile(p,b); return { path:p,sha256:sha(b) }; };
 const pythonPath = await fs.realpath('/usr/bin/python3');
 const python = { path:pythonPath,sha256:sha(await fs.readFile(pythonPath)) };
 const helper = await put('host-only-helper.py', `import sys,json,hashlib,pathlib,os
p=pathlib.Path(sys.argv[1]); policy=json.loads(p.read_bytes()); raw=sys.stdin.buffer.read(); root=pathlib.Path(policy['outputRoot'])
(root/'invoked').write_text('host-only')
if len(sys.argv)==4:
 data=json.loads(raw);r={'execution':data['execution'],'parent':data['parent'],'containerAbsent':True,'groupsAbsent':True};b=json.dumps(r).encode();out=root/'release.json';out.write_bytes(b)
 print(json.dumps({'schemaVersion':'acg.golden-pv-cleanup-audit-result.v1','cleanupConfirmed':True,'release':{'path':str(out),'sha256':hashlib.sha256(b).hexdigest()}}));sys.exit(0)
r={'policy':{'path':str(p),'sha256':sys.argv[2]},'requestSha256':hashlib.sha256(raw).hexdigest(),'verified':True,'cleanupConfirmed':True,'status':'VERIFIED','claim':{'hostOnly':True}}
${extra}
b=json.dumps(r).encode(); out=root/'receipt.json';out.write_bytes(b)
print(json.dumps({'schemaVersion':'acg.golden-pv-execution-result.v1','verified':r['verified'],'cleanupConfirmed':r['cleanupConfirmed'],'status':r['status'],'receipt':{'path':str(out),'sha256':hashlib.sha256(b).hexdigest()}}))
`);
 const owner = await put('external-owner.json','{}');
 const resourcePool = await put('pool.json',JSON.stringify({schemaVersion:'acg.fresh-stage-resource-pool.v1',allowedCPUs:[10,11,12,13,14,15,16,17,18,19],maxConcurrent:10,threadsPerNative:1,lockRoot:root,externalOwners:[10,12,13,14,15,16,17,18,19].map(cpu=>({cpu,owner}))}));
 const value = {schemaVersion:'acg.golden-pv-execution.v1',python,helper,resourcePool,outputRoot:root,cpu:11,wholeSeconds:150,cleanupSeconds:20,containerSeconds:90,pidsLimit:64};
 const policy = await put('execution.json',JSON.stringify(value));
 return {root,put,value,policy};
}
describe('private golden native execution bridge',()=>{
 it('host-validates exact schema and canonical large executable pins without claiming resources',async()=>{
  const f=await fixture(); expect(await prepareGoldenPvExecution(f.policy)).toEqual(f.value);
  expect(await fs.readdir(f.root)).not.toContain('cpu-11-owner.json');
 });
 it('accepts only the explicit optional entry-affinity CPU mode',async()=>{
  const f=await fixture();
  const p=await f.put('affinity.json',JSON.stringify({...f.value,cpuContainment:'entry-affinity'}));
  expect((await prepareGoldenPvExecution(p)).cpuContainment).toBe('entry-affinity');
  const bad=await f.put('bad-affinity.json',JSON.stringify({...f.value,cpuContainment:'disabled'}));
  await expect(prepareGoldenPvExecution(bad)).rejects.toThrow();
 });
 it('requires explicit execution policy rather than uncontained fallback',async()=>{
  await expect(runGoldenPvExecution({},[])).rejects.toThrow(/policy/);
 });
 it('rejects extra policy keys, wrong CPU/budgets, and an unpinned Python before execution',async()=>{
  const f=await fixture();
  for(const v of [{...f.value,extra:true},{...f.value,cpu:12},{...f.value,wholeSeconds:151},{...f.value,python:{...f.value.python,sha256:'0'.repeat(64)}}]) {
   const p=await f.put('bad.json',JSON.stringify(v)); await expect(prepareGoldenPvExecution(p)).rejects.toThrow();
  }
 });
 it('rejects pool allowing another CPU and duplicate exclusions',async()=>{
  const f=await fixture(); const pool=JSON.parse(await fs.readFile(f.value.resourcePool.path,'utf8'));
  for(const owners of [pool.externalOwners.slice(1),[...pool.externalOwners,pool.externalOwners[0]]]) {
   const resourcePool=await f.put('bad-pool.json',JSON.stringify({...pool,externalOwners:owners}));
   const p=await f.put('bad.json',JSON.stringify({...f.value,resourcePool})); await expect(prepareGoldenPvExecution(p)).rejects.toThrow();
  }
 });
 it('binds actual child exit, private receipt, exact policy and raw request digest',async()=>{
  const f=await fixture(); expect(await runGoldenPvExecution({hostOnly:true},[],f.policy)).toBe(true);
 });
 it('cannot convert uncertain cleanup into availability',async()=>{
  const f=await fixture("r['cleanupConfirmed']=False; r['status']='QUARANTINED'"); expect(await runGoldenPvExecution({},[],f.policy)).toBe(false);
 });
 it('rejects receipt rebound to another request or policy and changed executable source',async()=>{
  for(const code of ["r['requestSha256']='0'*64", "r['policy']['sha256']='0'*64", "pathlib.Path(__file__).write_text('# changed')"]) {
   const f=await fixture(code); await expect(runGoldenPvExecution({},[],f.policy)).rejects.toThrow();
  }
 });
 it('rejects a success-looking receipt from a nonzero real child',async()=>{
  const f=await fixture("sys.exit(1)"); await expect(runGoldenPvExecution({},[],f.policy)).rejects.toThrow();
 });
 it('kills a TERM-ignoring private-group descendant after leader close',async()=>{
  const f=await fixture("import subprocess,signal; c=subprocess.Popen([sys.executable,'-c','import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);(root/'survivor.pid').write_text(str(c.pid))");
  await runGoldenPvExecution({},[],f.policy).catch(()=>false);
  const pid=Number(await fs.readFile(path.join(f.root,'survivor.pid'),'utf8'));
  const state=await fs.readFile(`/proc/${pid}/stat`,'utf8').then(s=>s.slice(s.lastIndexOf(')')+2).split(' ')[0]).catch(()=>null);
  expect([null,'Z']).toContain(state);
 });
 it('does not spawn after whole timeout while real file preflight was delayed',async()=>{
  const f=await fixture();const original=fs.open.bind(fs);let release!:()=>void;
  const gate=new Promise<void>(r=>{release=r;});
  vi.spyOn(fs,'open').mockImplementationOnce(async (...args: Parameters<typeof fs.open>)=>{await gate;return original(...args);});
  vi.useFakeTimers();const run=runGoldenPvExecution({},[],f.policy);run.catch(()=>{});
  await vi.advanceTimersByTimeAsync(150001);await expect(run).rejects.toThrow(/deadline/);release();
  vi.useRealTimers();await new Promise(r=>setTimeout(r,100));
  expect(await fs.stat(path.join(f.root,'invoked')).then(()=>true).catch(()=>false)).toBe(false);
 });

 it('fails closed and cleans the held child when identity registration fails after Popen',async()=>{
  const f=await fixture("(root/'holder.pid').write_text(str(os.getpid()));import time;time.sleep(.1)");
  const original=fs.readFile.bind(fs);
  vi.spyOn(fs,'readFile').mockImplementation(async (...args: any[])=>{
   if(typeof args[0]==='string' && /^\/proc\/\d+\/stat$/.test(args[0]))throw Object.assign(Error('injected identity permission failure'),{code:'EACCES'});
   return (original as any)(...args);
  });
  await expect(runGoldenPvExecution({},[],f.policy)).rejects.toThrow(/identity permission/);
  const pid=Number(await original(path.join(f.root,'holder.pid'),'utf8'));
  expect(await fs.stat(`/proc/${pid}`).then(()=>true).catch(()=>false)).toBe(false);
 });

});
