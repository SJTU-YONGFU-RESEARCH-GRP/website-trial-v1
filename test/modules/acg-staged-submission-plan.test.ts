import {it,expect} from 'vitest';
import {mkdtemp,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {loadStagedSubmissionPlan} from '../../server/modules/acgCellgen/stagedSubmissionPlan.ts';

it('validates real staged asset and qualification identities, order and mutations',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'staged-plan-'));
 try{
  const put=async(name:string,value:string)=>{const p=path.join(root,name);await writeFile(p,value);return {path:p,sha256:createHash('sha256').update(value).digest('hex')}};
  const asset=await put('asset','contents'),rtl=await put('top.v','module top; endmodule'),sdc=await put('a.sdc','sdc'),rc=await put('a.tcl','rc');
  const ref={liberty:await put('r.lib','r'),lef:await put('r.lef','r')},trt={liberty:await put('t.lib','t'),lef:await put('t.lef','t')};
  const common={rtl:[rtl],top:'top',sdc,rc,activity:asset,case:asset,technologyLef:asset,commonGds:asset,toolchain:asset,tracks:asset,floorplanFixture:asset,physicalSupport:asset};
  const qualification=await put('qual.json',JSON.stringify({schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:asset,sdc,toolchain:asset,flow:asset,technology:asset,gds:asset,masterList:asset,activity:asset},branches:{reference:ref,treatment:trt}}));
  const data={schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:qualification,inputs:{common,branches:{reference:ref,treatment:trt}}};
  const plan=await put('plan.json',JSON.stringify(data));expect(await loadStagedSubmissionPlan(plan)).toEqual(data);
  const duplicate=await put('duplicate.json',JSON.stringify({...data,inputs:{...data.inputs,common:{...common,rtl:[rtl,rtl]}}}));
  await expect(loadStagedSubmissionPlan(duplicate)).rejects.toThrow(/RTL/);
  const bad=await put('bad.json',JSON.stringify({...data,inputs:{...data.inputs,branches:{reference:trt,treatment:ref}}}));
  await expect(loadStagedSubmissionPlan(bad)).rejects.toThrow(/branch mismatch/);
  await writeFile(rtl.path,'modified');await expect(loadStagedSubmissionPlan(plan)).rejects.toThrow();
 }finally{await rm(root,{recursive:true,force:true})}
});
