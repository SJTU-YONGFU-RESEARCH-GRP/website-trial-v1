import {it,expect,vi} from 'vitest';
import {mkdtemp,writeFile,readFile,mkdir,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
const hash=(b:string|Buffer)=>createHash('sha256').update(b).digest('hex');
vi.mock('../../server/modules/acgCellgen/stagedPlatformClient.ts',async original=>{
 const actual=await original<typeof import('../../server/modules/acgCellgen/stagedPlatformClient.ts')>();
 class Client {async command(op:string,args:any,live:()=>boolean){if(!live())throw Error('not live');if(op==='create_recipe'){const b=JSON.stringify({common:args.common,branches:args.branches,commonLockSha256:'a'.repeat(64)});await writeFile(args.output,b);return {path:args.output,sha256:hash(b)};}if(op==='create_run'){await mkdir(args.output_root);const p=path.join(args.output_root,'run.json'),b='run';await writeFile(p,b);return {path:p,sha256:hash(b)};}throw Error('unexpected');}}
 return {...actual,StagedPlatformClient:Client};
});
const {createStagedProductionRuntime}=await import('../../server/modules/acgCellgen/stagedProductionFactory.ts');
it('initializes each enrolled candidate with its own immutable plan using one operator',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'staged-candidate-init-'));try{
  const put=async(name:string,b:string)=>{const p=path.join(root,name);await writeFile(p,b);return {path:p,sha256:hash(b)}};
  const data=await put('a.dat','a'),rtl=await put('rtl.v','module top; endmodule'),sdc=await put('a.sdc','sdc'),rc=await put('a.tcl','rc'),op=await put('operator','operator'),pool=await put('pool',JSON.stringify({schemaVersion:'acg.fresh-stage-resource-pool.v1',allowedCPUs:[11],threadsPerNative:1,externalOwners:[]}));
  const rows:any={};for(const n of ['one','two']){
   const ref={liberty:await put(n+'r.lib','r'),lef:await put(n+'r.lef','r')},treat={liberty:await put(n+'t.lib',n),lef:await put(n+'t.lef',n)};
   const qual=await put(n+'qual',JSON.stringify({schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:data,sdc,toolchain:data,flow:data,technology:data,gds:data,masterList:data,activity:data},branches:{reference:ref,treatment:treat}}));
   const inputs={common:{rtl:[rtl],top:'top',sdc,rc,activity:data,case:data,technologyLef:data,commonGds:data,toolchain:data,tracks:data,floorplanFixture:data,physicalSupport:data},branches:{reference:ref,treatment:treat}},planValue={schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:qual,inputs};
   const plan=await put(n+'plan',JSON.stringify(planValue)),manifest=await put(n+'manifest','manifest'),proof=await put(n+'proof','proof');
   rows[n]={planValue,plan,inputs,c:{candidate_id:n,manifest_path:manifest.path,manifest_sha256:manifest.sha256,plan_path:plan.path,plan_sha256:plan.sha256,verification_path:proof.path,verification_sha256:proof.sha256}};
  }
  const journal:any={ownsFence:()=>true,pair:{authorized:()=>true,get:(owner:string,id:string)=>owner==='owner'&&rows[id]?{status:'queued',cancel_requested:0,plan_sha256:rows[id].plan.sha256,plan_json:JSON.stringify(rows[id].planValue)}:null,repos:{database:{sqlite:{prepare:(sql:string)=>({get:(id:string)=>sql.includes('candidate_bindings')?rows[id]?.c:sql.includes('candidate_preparations')?{status:'constructed'}:{dispatch_mode:'staged-v1',submission_plan_sha256:rows[id]?.plan.sha256,worker_config_path:op.path,worker_config_sha256:op.sha256}})}}}}};
  const fake={path:'/usr/bin/taskset',sha256:'a'.repeat(64)},config:any={metadata:{},dispatch:{python:fake,supervisor:fake,controller:fake,launcher:fake,closure:[fake],root},runRoot:root,resourcePool:pool,candidateBinding:{config:op}};
  const runtime=await createStagedProductionRuntime(journal,config);
  const one=await runtime.initialize('owner','one'),two=await runtime.initialize('owner','two');
  expect(JSON.parse(await readFile(one.recipe.path,'utf8')).branches).toEqual(rows.one.inputs.branches);
  expect(JSON.parse(await readFile(two.recipe.path,'utf8')).branches).toEqual(rows.two.inputs.branches);
  expect(one.recipe.path).not.toBe(two.recipe.path);
  await writeFile(op.path,'changed');await expect(runtime.initialize('owner','one')).rejects.toThrow(/binding/);
 }finally{await rm(root,{recursive:true,force:true});}
});
