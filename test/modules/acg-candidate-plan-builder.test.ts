import {afterEach,describe,expect,it} from 'vitest';
import {createHash} from 'node:crypto';
import {mkdtemp,mkdir,readFile,readdir,rm,symlink,unlink,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {buildCandidatePlan,loadCandidatePlan,type CandidatePlanSources} from '../../server/modules/acgCellgen/candidatePlanBuilder.ts';
import {loadPairedIbexPlan,pairedIbexAvailability} from '../../server/modules/acgCellgen/pairedPlan.ts';
import {loadStagedSubmissionPlan} from '../../server/modules/acgCellgen/stagedSubmissionPlan.ts';
const roots:string[]=[];
const digest=(b:string|Buffer)=>createHash('sha256').update(b).digest('hex');
afterEach(async()=>{await Promise.all(roots.splice(0).map(root=>rm(root,{recursive:true,force:true})));});
async function fixture(){
 const root=await mkdtemp(path.join(tmpdir(),'candidate-builder-'));roots.push(root);const output=path.join(root,'output');await mkdir(output);
 const put=async(name:string,b:string)=>{const p=path.join(root,name);await writeFile(p,b);return {path:p,sha256:digest(b)};};
 const asset=await put('asset','unchanged-common'),rtl=await put('top.sv','module top; endmodule'),sdc=await put('clock.sdc','create_clock'),rc=await put('rc.tcl','set_wire_rc');
 const reference={liberty:await put('official.lib','official liberty'),lef:await put('official.lef','official lef')};
 const treatment={liberty:await put('old.lib','old liberty'),lef:await put('old.lef','old lef')};
 const qualification={schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:asset,sdc,toolchain:asset,flow:asset,technology:asset,gds:asset,masterList:asset,activity:asset},branches:{reference,treatment}};
 const q=await put('qualification.json',JSON.stringify(qualification));
 const staged={schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:q,inputs:{common:{rtl:[rtl],top:'top',sdc,rc,activity:asset,case:asset,technologyLef:asset,commonGds:asset,toolchain:asset,tracks:asset,floorplanFixture:asset,physicalSupport:asset},branches:{reference,treatment}}};
 const template=await put('template.json',JSON.stringify(staged));
 const request:CandidatePlanSources={template,treatment:{liberty:await put('new.lib','assembled liberty'),lef:await put('new.lef','assembled lef')},commonGds:await put('common.gds','combined common GDS'),masterList:await put('masters.json','["official","research"]')};
 return {root,output,put,request,qualification,staged};
}
describe('server candidate plan construction',()=>{
 it('replaces only permitted fields, commits provenance and remains unqualified',async()=>{
  const f=await fixture(),result=await buildCandidatePlan(f.request,f.output);
  expect(result).toMatchObject({status:'constructed',eligibleForFlow:false});
  const q=await loadPairedIbexPlan(result.qualificationPlan),s=await loadStagedSubmissionPlan(result.stagedPlan);
  expect(q).toEqual({...f.qualification,common:{...f.qualification.common,gds:f.request.commonGds,masterList:f.request.masterList},branches:{reference:f.qualification.branches.reference,treatment:f.request.treatment}});
  expect(s).toEqual({...f.staged,qualificationPlan:result.qualificationPlan,inputs:{common:{...f.staged.inputs.common,commonGds:f.request.commonGds},branches:{reference:f.staged.inputs.branches.reference,treatment:f.request.treatment}}});
  expect(s.inputs.common.commonGds).toEqual(q.common.gds);expect(s.inputs.branches).toEqual(q.branches);
  const manifest=JSON.parse(await readFile(result.manifest.path,'utf8'));expect(manifest.sources).toEqual(f.request);
  expect(await loadCandidatePlan(result.manifest)).toEqual(result);
  expect((await pairedIbexAvailability(result.qualificationPlan)).available).toBe(false);
  expect((await readdir(f.output)).some(name=>name.startsWith('.candidate-'))).toBe(false);
 });
 it('is deterministic and idempotent for concurrent equal requests',async()=>{
  const f=await fixture(),[a,b]=await Promise.all([buildCandidatePlan(f.request,f.output),buildCandidatePlan(f.request,f.output)]);
  expect(a).toEqual(b);const snapshot=await readFile(a.manifest.path);expect(await buildCandidatePlan(f.request,f.output)).toEqual(a);expect(await readFile(a.manifest.path)).toEqual(snapshot);
 });
 it('rejects a conflicting retry without overwriting the committed candidate',async()=>{
  const f=await fixture(),a=await buildCandidatePlan(f.request,f.output),before=await readFile(a.manifest.path);
  const changed={...f.request,masterList:await f.put('other-masters','different members')};
  await expect(buildCandidatePlan(changed,f.output)).rejects.toThrow();expect(await readFile(a.manifest.path)).toEqual(before);expect(await loadCandidatePlan(a.manifest)).toEqual(a);
 });
 it('allows only one commit for concurrent differing requests',async()=>{
  const f=await fixture(),other={...f.request,commonGds:await f.put('other.gds','different GDS')};
  const attempts=await Promise.allSettled([buildCandidatePlan(f.request,f.output),buildCandidatePlan(other,f.output)]);
  expect(attempts.filter(x=>x.status==='fulfilled')).toHaveLength(1);expect(attempts.filter(x=>x.status==='rejected')).toHaveLength(1);
  const winner=attempts.find(x=>x.status==='fulfilled') as PromiseFulfilledResult<Awaited<ReturnType<typeof buildCandidatePlan>>>;await expect(loadCandidatePlan(winner.value.manifest)).resolves.toEqual(winner.value);
 });
 it.each(['template','liberty','lef','commonGds','masterList'] as const)('rejects changed %s bytes before commitment',async key=>{
  const f=await fixture(),r=key==='liberty'||key==='lef'?f.request.treatment[key]:f.request[key];await writeFile(r.path,'tampered');
  await expect(buildCandidatePlan(f.request,f.output)).rejects.toThrow();expect(await readdir(f.output)).toEqual([]);
 });
 it('rejects symlink assets and undeclared branch controls',async()=>{
  const f=await fixture(),alias=path.join(f.root,'alias.lib');await symlink(f.request.treatment.liberty.path,alias);
  await expect(buildCandidatePlan({...f.request,treatment:{...f.request.treatment,liberty:{path:alias,sha256:f.request.treatment.liberty.sha256}}},f.output)).rejects.toThrow();
  await expect(buildCandidatePlan({...f.request,treatment:{...f.request.treatment,flow:f.request.commonGds}} as CandidatePlanSources,f.output)).rejects.toThrow();
 });
 it('validates real template branch and common consistency without validator mocks',async()=>{
  const f=await fixture();
  const branchDrift=await f.put('drift.json',JSON.stringify({...f.staged,inputs:{...f.staged.inputs,branches:{...f.staged.inputs.branches,reference:f.request.treatment}}}));
  await expect(buildCandidatePlan({...f.request,template:branchDrift},f.output)).rejects.toThrow(/branch mismatch/);
  const gdsDrift=await f.put('gds-drift.json',JSON.stringify({...f.staged,inputs:{...f.staged.inputs,common:{...f.staged.inputs.common,commonGds:f.request.commonGds}}}));
  await expect(buildCandidatePlan({...f.request,template:gdsDrift},f.output)).rejects.toThrow(/common input mismatch/);
  const control=await f.put('control.json',JSON.stringify({...f.qualification,branches:{...f.qualification.branches,treatment:{...f.qualification.branches.treatment,script:f.request.commonGds}}}));
  const invalid=await f.put('invalid.json',JSON.stringify({...f.staged,qualificationPlan:control}));await expect(buildCandidatePlan({...f.request,template:invalid},f.output)).rejects.toThrow(/Only Liberty and LEF/);
 });
 it('never accepts loose plans without a manifest, nor a forged manifest',async()=>{
  const f=await fixture(),result=await buildCandidatePlan(f.request,f.output),m=JSON.parse(await readFile(result.manifest.path,'utf8'));
  const modified=JSON.stringify({...m,eligibleForFlow:true});await writeFile(result.manifest.path,modified);
  await expect(loadCandidatePlan({path:result.manifest.path,sha256:digest(modified)})).rejects.toThrow();
  await unlink(result.manifest.path);await expect(loadCandidatePlan(result.manifest)).rejects.toThrow();expect((await readdir(f.output)).length).toBeGreaterThan(0);
 });
 it('rechecks committed source and output bytes and preserves unrelated staging',async()=>{
  const f=await fixture(),sentinel=path.join(f.output,'.candidate-unrelated');await mkdir(sentinel);await writeFile(path.join(sentinel,'keep'),'owned elsewhere');
  const result=await buildCandidatePlan(f.request,f.output);await writeFile(result.stagedPlan.path,'changed');await expect(loadCandidatePlan(result.manifest)).rejects.toThrow();
  expect(await readFile(path.join(sentinel,'keep'),'utf8')).toBe('owned elsewhere');
 });
});
