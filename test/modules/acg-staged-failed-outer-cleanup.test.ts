import {describe,it,expect} from 'vitest';
import {createHash} from 'node:crypto';
import {mkdtemp,writeFile,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {failedNoInnerCleanup} from '../../server/modules/acgCellgen/stagedFailedOuterCleanup.ts';
const hash=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
describe('no-inner outer cleanup',()=>{
 it('requires an actual parent observation, both evidence sources, and fresh group absence',async()=>{
  const root=await mkdtemp(path.join(tmpdir(),'outer-cleanup-'));
  try{
   const put=async(name:string,v:unknown)=>{const p=path.join(root,name),b=Buffer.from(JSON.stringify(v));await writeFile(p,b);return {path:p,sha256:hash(b)};};
   const run={path:'/run',sha256:'a'.repeat(64)},args={run_ref:run,stage:'rtl-map'};
   const launcher=await put('launcher',{}),supervisor=await put('supervisor',{}),command=await put('command',{schemaVersion:'acg.paired-staged-command.v1',operation:'dispatch_stage',arguments:args});
   const spec=await put('spec',{request:command,output:root,python:{path:'/python'}});const output=root;
   const child={pid:99999992,pgid:99999992,startTicks:'2'};const start=await put('start.json',{spec,source:launcher,supervisor:child,argv:['/python',supervisor.path,spec.path,spec.sha256]}),completion=await put('completion.json',{});
   const identity={pid:99999991,pgid:99999991,startTicks:'1',expectedArgv:['/python',launcher.path,spec.path,spec.sha256,output]};
   const receipt=await put('receipt.json',{schemaVersion:'acg.staged-supervisor-transport.v1',status:'FAILED',spec,source:launcher,supervisorSource:supervisor,groupAbsent:true,supervisorCleanupVerified:true,commandResult:null,start,completion,parentObservation:{argv:['/python',supervisor.path,spec.path,spec.sha256],timedOut:false,cancelled:false,groupAbsent:true,exitCode:1,elapsedSeconds:1},descendants:[child],groups:[99999992]});
   const stdout=JSON.stringify({status:'FAILED',commandResult:null,receipt});
   const parentWitness=await put('parent',{schemaVersion:'acg.staged-launcher-parent-witness.v1',spec,output,identity,exitCode:1,signal:null,terminated:false,elapsedSeconds:1,stdout});
   const noInner=await put('no-inner-attempt.json',{schemaVersion:'acg.fresh-no-inner-attempt.v1',status:'NO_INNER_ATTEMPT_NOT_A_PROCESS_CLEANUP',run,stage:'rtl-map',requiresOuterCleanup:true,eligibleForFlow:false,eligibleForPpa:false});
   const client={command:async()=>noInner} as never,outer={spec,output,parentWitness,identity,stdout,launcher,supervisor};
   const result=await failedNoInnerCleanup(client,args,outer,()=>true);
   expect(JSON.parse(await readFile(result.path,'utf8')).eligibleForFlow).toBe(false);
   await expect(failedNoInnerCleanup(client,{...args,stage:'repair'},outer,()=>true)).rejects.toThrow();
   await writeFile(launcher.path,'changed');await expect(failedNoInnerCleanup(client,args,outer,()=>true)).rejects.toThrow(/Changed/);
  }finally{await rm(root,{recursive:true,force:true});}
 });
});
