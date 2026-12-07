import {it,expect} from 'vitest';
import {mkdtemp,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {bindingMatches,createStagedProductionRuntime} from '../../server/modules/acgCellgen/stagedProductionFactory.ts';
const hash=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
it('admits only a hash-bound private CPU11 singleton pool',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'staged-factory-'));
 try{
  const filename=path.join(root,'pool.json');
  const pool={schemaVersion:'acg.fresh-stage-resource-pool.v1',allowedCPUs:[10,11],threadsPerNative:1,externalOwners:[{cpu:10}]};
  const bytes=Buffer.from(JSON.stringify(pool));await writeFile(filename,bytes);
  const ref={path:filename,sha256:hash(bytes)},fake={path:'/usr/bin/taskset',sha256:'a'.repeat(64)};
  const config={metadata:{python:'/usr/bin/python3',pythonSha256:'a'.repeat(64),cli:'/tmp/cli',cliSha256:'a'.repeat(64),commandRoot:root,closure:[fake]},dispatch:{python:fake,supervisor:fake,controller:fake,launcher:fake,closure:[fake],root},runRoot:root,inputs:{common:{},branches:{}},resourcePool:ref};
  await expect(createStagedProductionRuntime({} as never,config)).resolves.toBeDefined();
  await writeFile(filename,JSON.stringify({...pool,externalOwners:[]}));
  await expect(createStagedProductionRuntime({} as never,config)).rejects.toThrow('changed');
  const changed=Buffer.from(JSON.stringify({...pool,externalOwners:[]}));
  await expect(createStagedProductionRuntime({} as never,{...config,resourcePool:{...ref,sha256:hash(changed)}})).rejects.toThrow('CPU 11 alone');
 }finally{await rm(root,{recursive:true,force:true});}
});

it('binds an initialized run to its original worker configuration on resume',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'staged-resume-binding-'));
 try{
  const pool=Buffer.from(JSON.stringify({schemaVersion:'acg.fresh-stage-resource-pool.v1',allowedCPUs:[11],threadsPerNative:1,externalOwners:[]}));
  const poolPath=path.join(root,'pool.json');await writeFile(poolPath,pool);
  const fake={path:'/usr/bin/taskset',sha256:'a'.repeat(64)},plan={path:path.join(root,'plan.json'),sha256:'b'.repeat(64)},original={path:path.join(root,'a.json'),sha256:'c'.repeat(64)};
  const row={dispatch_mode:'staged-v1',submission_plan_sha256:plan.sha256,worker_config_path:original.path,worker_config_sha256:original.sha256};
  const journal={ownsFence:()=>true,pair:{get:()=>({status:'running',cancel_requested:0,plan_sha256:plan.sha256}),authorized:()=>true,repos:{database:{sqlite:{prepare:()=>({get:()=>row})}}}},get:()=>({run_ref_json:'{}'})};
  const config={metadata:{python:'/usr/bin/python3',pythonSha256:'a'.repeat(64),cli:'/tmp/cli',cliSha256:'a'.repeat(64),commandRoot:root,closure:[fake]},dispatch:{python:fake,supervisor:fake,controller:fake,launcher:fake,closure:[fake],root},runRoot:root,inputs:{common:{},branches:{}},resourcePool:{path:poolPath,sha256:hash(pool)},submissionBinding:{plan,config:{path:path.join(root,'b.json'),sha256:'d'.repeat(64)}}};
  const runtime=await createStagedProductionRuntime(journal as never,config);
  await expect(runtime.prepare('owner','run','rtl-map')).rejects.toThrow(/binding/);
  await expect(runtime.dispatch('owner','run','rtl-map')).rejects.toThrow(/binding/);
  await expect(runtime.verifyStage('owner','run','rtl-map')).rejects.toThrow(/binding/);
 }finally{await rm(root,{recursive:true,force:true});}
});

it('keeps two candidate plans bound to their own owner, manifest, operator and run',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'candidate-binding-'));
 try {
  const put=async(name:string)=>{const p=path.join(root,name),bytes=Buffer.from(name);await writeFile(p,bytes);return {path:p,sha256:hash(bytes)}};
  const op=await put('operator'),manifest1=await put('manifest1'),manifest2=await put('manifest2'),plan1=await put('plan1'),plan2=await put('plan2'),proof1=await put('proof1'),proof2=await put('proof2');
  const rows:any={one:{candidate_id:'c1',manifest_path:manifest1.path,manifest_sha256:manifest1.sha256,plan_path:plan1.path,plan_sha256:plan1.sha256,verification_path:proof1.path,verification_sha256:proof1.sha256},two:{candidate_id:'c2',manifest_path:manifest2.path,manifest_sha256:manifest2.sha256,plan_path:plan2.path,plan_sha256:plan2.sha256,verification_path:proof2.path,verification_sha256:proof2.sha256}};
  const journal:any={pair:{get:(owner:string,id:string)=>owner==='owner'&&rows[id]?{plan_sha256:rows[id].plan_sha256}:null,repos:{database:{sqlite:{prepare:(sql:string)=>({get:(id:string,owner?:string)=>sql.includes('candidate_bindings')?rows[id]:sql.includes('candidate_preparations')?(owner==='owner'?{status:'constructed'}:undefined):{dispatch_mode:'staged-v1',submission_plan_sha256:rows[id]?.plan_sha256,worker_config_path:op.path,worker_config_sha256:op.sha256}})}}}}};
  const config:any={candidateBinding:{config:op}};
  expect(bindingMatches(journal,config,'owner','one')).toBe(true);
  expect(bindingMatches(journal,config,'owner','two')).toBe(true);
  expect(bindingMatches(journal,config,'other','one')).toBe(false);
  rows.one.plan_sha256=plan2.sha256;expect(bindingMatches(journal,config,'owner','one')).toBe(false);rows.one.plan_sha256=plan1.sha256;
  await writeFile(manifest1.path,'changed');expect(bindingMatches(journal,config,'owner','one')).toBe(false);expect(bindingMatches(journal,config,'owner','two')).toBe(true);
  await writeFile(op.path,'changed');expect(bindingMatches(journal,config,'owner','two')).toBe(false);
 }finally{await rm(root,{recursive:true,force:true});}
});
