import {describe,it,expect} from 'vitest';
import {createHash} from 'node:crypto';
import {mkdtemp,readFile,realpath,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {StagedFullDiagnosticDispatch} from '../../server/modules/acgCellgen/stagedFullDiagnosticDispatch.ts';
import {runStagedFullDiagnostic} from '../../server/modules/acgCellgen/stagedFullDiagnosticHarness.ts';
import {STAGED_STEPS} from '../../server/modules/acgCellgen/stagedJournal.ts';
const ref=async(p:string)=>({path:p,sha256:createHash('sha256').update(await readFile(p)).digest('hex')});
describe('full diagnostic',()=>{
 it('routes each later stage with its exact bounded wall',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'full-dispatch-'));
  try{
   const python=await realpath('/usr/bin/python3'),launcher=path.join(root,'launcher.py'),supervisor=path.join(root,'supervisor.py'),controller=path.join(root,'controller.py');
   await writeFile(supervisor,'s');await writeFile(controller,'c');
   await writeFile(launcher,`import sys,json,os,hashlib\nspec,sh,out=sys.argv[1:]\nx=json.load(open(spec));os.mkdir(out)\ne={'schemaVersion':'acg.paired-staged-command-result.v1','operation':'dispatch_stage','ok':True,'value':{'wall':x['wallSeconds']}}\nr={'schemaVersion':'acg.staged-supervisor-transport.v1','status':'VERIFIED_DISPATCH','source':{'path':sys.argv[0],'sha256':hashlib.sha256(open(sys.argv[0],'rb').read()).hexdigest()},'supervisorSource':x['source'],'spec':{'path':spec,'sha256':sh},'groupAbsent':True,'supervisorCleanupVerified':True,'commandResult':e}\np=out+'/receipt.json';open(p,'w').write(json.dumps(r,sort_keys=True));print(json.dumps({'receipt':{'path':p,'sha256':hashlib.sha256(open(p,'rb').read()).hexdigest()},'status':'VERIFIED_DISPATCH','commandResult':e}))\n`);
   const bridge=new StagedFullDiagnosticDispatch({command:async()=>({})} as never,{root,python:await ref(python),launcher:await ref(launcher),supervisor:await ref(supervisor),controller:await ref(controller),closure:[await ref(supervisor)]});
   for(const [stage,wall] of Object.entries({'cts':2520,'domain-pg':5920,'global-route':3120,'detail-route':3120,'fill-export':1820,'final-gds':3120,'ppa':1820}))
    expect(await bridge.command('dispatch_stage',{run_ref:{path:'/run',sha256:'a'.repeat(64)},stage},()=>true)).toEqual({wall});
   await expect(bridge.command('dispatch_stage',{run_ref:{},stage:'unknown'},()=>true)).rejects.toThrow(/unavailable/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
 it('advances through all twelve verified stages and requires finalizing on the last',async()=>{
  let index=0;const journal={ownsFence:()=>true,enroll:()=>true,get:()=>index===12?{state:'finalizing'}:{state:'ready',current_stage:STAGED_STEPS[index]},attempt:()=>({state:'verified'}),requestCancel:()=>{}};
  const coordinator={tick:async()=>{index++},runtime:{requestCancel:async()=>{}}};
  const result=await runStagedFullDiagnostic(journal as never,coordinator as never,'owner','run');
  expect(result.status).toBe('TWELVE_STAGE_DIAGNOSTIC_ONLY');expect(result.stages.map(x=>x.stage)).toEqual(STAGED_STEPS);
 });
 it('rejects an unverified predecessor and a non-finalizing last stage',async()=>{
  for(const invalid of ['early','last']){
   let index=0;const journal={ownsFence:()=>true,enroll:()=>true,get:()=>index===12?{state:'ready'}:{state:'ready',current_stage:STAGED_STEPS[index]},attempt:()=>({state:invalid==='early'&&index===1?'failed':'verified'}),requestCancel:()=>{}};
   const coordinator={tick:async()=>{index++},runtime:{requestCancel:async()=>{}}};
   await expect(runStagedFullDiagnostic(journal as never,coordinator as never,'owner','run')).rejects.toThrow(/not verified/);
   expect(index).toBe(invalid==='early'?1:12);
  }
 });

});
