import {STAGED_STEPS} from '../../server/modules/acgCellgen/stagedJournal.ts';
import {describe,it,expect} from 'vitest';
import {createHash} from 'node:crypto';
import {mkdtemp,readFile,realpath,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {StagedProductionDispatch,runProductionBoundedLauncher,boundedOperation,STAGED_PRODUCER_WALL_SECONDS} from '../../server/modules/acgCellgen/stagedProductionDispatch.ts';
const sha=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
const ref=async(p:string)=>({path:p,sha256:sha(await readFile(p))});
describe('bounded diagnostic dispatch',()=>{
 it('defines a finite producer budget for every journal stage',()=>{
  expect(Object.keys(STAGED_PRODUCER_WALL_SECONDS)).toEqual([...STAGED_STEPS]);
  expect(Object.values(STAGED_PRODUCER_WALL_SECONDS).every(n=>Number.isSafeInteger(n)&&n>0)).toBe(true);
  expect(STAGED_PRODUCER_WALL_SECONDS['domain-pg']).toBe(5500);
  expect(STAGED_PRODUCER_WALL_SECONDS.ppa).toBe(1400);
 });
 it('returns by the deadline if a descendant holds inherited output pipes',async()=>{
  const python=await realpath('/usr/bin/python3');const start=Date.now();
  await expect(runProductionBoundedLauncher(python,['-c',"import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time;time.sleep(2)']);print('parent exited')"],300,()=>true)).rejects.toThrow(/cleanup unknown/);
  expect(Date.now()-start).toBeLessThan(1500);
 });
 it('retains the parent-observed exit and live launcher identity on failure',async()=>{
  const python=await realpath('/usr/bin/python3');
  const result=await runProductionBoundedLauncher(python,['-c',"import time,sys;time.sleep(.1);sys.exit(7)"],3000,()=>true);
  expect(result.code).toBe(7);expect(result.signal).toBeNull();expect(result.terminated).toBe(false);
  expect(result.identity?.pid).toBeGreaterThan(0);expect(result.identity?.pgid).toBeGreaterThan(0);
  expect(result.identity?.startTicks).toMatch(/^\d+$/);expect(result.identity?.expectedArgv.slice(0,3)).toEqual(['/usr/bin/taskset','-c','11']);
 });
 it('bounds slow postflight and revokes its continuation',async()=>{
  let continuation=false;const start=Date.now();
  await expect(boundedOperation(40,()=>true,async live=>{await new Promise(r=>setTimeout(r,100));continuation=live();return 1;})).rejects.toThrow(/deadline/);
  expect(Date.now()-start).toBeLessThan(1000);await new Promise(r=>setTimeout(r,100));expect(continuation).toBe(false);
 });
 it('binds a server-owned spec and rejects unsupported stages and a changed dependency',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'dispatch-test-'));
  try{
   const python=await realpath('/usr/bin/python3'); const launcher=path.join(root,'launcher.py');
   const supervisor=path.join(root,'supervisor.py'),controller=path.join(root,'controller.py'),dependency=path.join(root,'dependency.py');
   await writeFile(supervisor,'supervisor');await writeFile(controller,'controller');await writeFile(dependency,'dependency');
   await writeFile(launcher,`import sys,json,os,hashlib\nassert os.sched_getaffinity(0)=={11}\nspec,sh,out=sys.argv[1:]\nx=json.load(open(spec));assert x['cpu']==11 and x['wallSeconds']==1320\nos.mkdir(out)\ne={'schemaVersion':'acg.paired-staged-command-result.v1','operation':'dispatch_stage','ok':True,'value':{'actual':'receipt'}}\nr={'schemaVersion':'acg.staged-supervisor-transport.v1','status':'VERIFIED_DISPATCH','source':{'path':sys.argv[0],'sha256':hashlib.sha256(open(sys.argv[0],'rb').read()).hexdigest()},'supervisorSource':x['source'],'spec':{'path':spec,'sha256':sh},'groupAbsent':True,'supervisorCleanupVerified':True,'commandResult':e}\np=out+'/receipt.json';open(p,'w').write(json.dumps(r,sort_keys=True));digest=hashlib.sha256(open(p,'rb').read()).hexdigest()\nprint(json.dumps({'receipt':{'path':p,'sha256':digest},'status':'VERIFIED_DISPATCH','commandResult':e}))\n`);
   const pin={root,python:await ref(python),launcher:await ref(launcher),supervisor:await ref(supervisor),controller:await ref(controller),closure:[await ref(dependency),await ref('/usr/bin/taskset')]};
   const bridge=new StagedProductionDispatch({command:async()=>({})} as never,pin);
   expect(await bridge.command('dispatch_stage',{run_ref:{path:'/run',sha256:'a'.repeat(64)},stage:'rtl-map'},()=>true)).toEqual({actual:'receipt'});
   await expect(bridge.command('dispatch_stage',{run_ref:{},stage:'unknown-stage'},()=>true)).rejects.toThrow(/unavailable/);
   await expect(bridge.command('dispatch_stage',{run_ref:{},stage:'toString'},()=>true)).rejects.toThrow(/unavailable/);
   const originalLauncher=await readFile(launcher,'utf8');
   await writeFile(launcher,originalLauncher.replace("print(json.dumps({","e['value']['actual']='tampered';print(json.dumps({"));
   const tamperedPin={...pin,launcher:await ref(launcher)};
   await expect(new StagedProductionDispatch({command:async()=>({})} as never,tamperedPin).command('dispatch_stage',{run_ref:{},stage:'rtl-map'},()=>true)).rejects.toThrow(/Transport receipt differs/);
   await writeFile(launcher,originalLauncher);
   await writeFile(launcher,(await readFile(launcher,'utf8')).replace("os.mkdir(out)","open("+JSON.stringify(dependency)+",'w').write('changed');os.mkdir(out)"));
   const mutatedPin={...pin,launcher:await ref(launcher)};
   await expect(new StagedProductionDispatch({command:async()=>({})} as never,mutatedPin).command('dispatch_stage',{run_ref:{},stage:'rtl-map'},()=>true)).rejects.toThrow(/identity changed/);
   await expect(bridge.command('dispatch_stage',{run_ref:{},stage:'rtl-map'},()=>true)).rejects.toThrow(/identity changed/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
});
