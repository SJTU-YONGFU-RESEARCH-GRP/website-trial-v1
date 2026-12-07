import {afterEach,expect,it} from 'vitest';
import {createHash} from 'node:crypto';
import {chmod,mkdtemp,mkdir,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {assembleCandidate} from '../../server/modules/acgCellgen/candidateAssembly.ts';
import {buildCandidatePlan,loadCandidatePlan} from '../../server/modules/acgCellgen/candidatePlanBuilder.ts';
import {loadPairedIbexPlan,pairedIbexAvailability} from '../../server/modules/acgCellgen/pairedPlan.ts';
import {loadStagedSubmissionPlan} from '../../server/modules/acgCellgen/stagedSubmissionPlan.ts';
const roots:string[]=[];
afterEach(async()=>{for(const root of roots.splice(0)){await chmod(path.join(root,'assembly','merged'),0o700).catch(()=>{});await rm(root,{recursive:true,force:true});}});
const cell=(n:string,f='A')=>`cell("${n}") { pin(A) { direction : input; } pin(Y) { direction : output; function : "${f}"; } }`;
const lib=(cells:string)=>`library("research") { time_unit : "1ns"; voltage_unit : "1V"; current_unit : "1mA"; capacitive_load_unit(1,pf); ${cells} }`;
const macro=(n:string)=>`MACRO ${n} CLASS CORE ; SITE core ; SIZE 1 BY 2 ; PIN A DIRECTION INPUT ; PORT LAYER metal1 ; RECT 0 0 1 1 ; END END A END ${n}`;
const lef=(macros:string)=>`VERSION 5.8 ; UNITS DATABASE MICRONS 1000 ; END UNITS ${macros} END LIBRARY`;
it('passes real assembled library refs through committed candidate plans without qualification',async()=>{
 const root=await mkdtemp(path.join(tmpdir(),'candidate-package-'));roots.push(root);
 const assemblyParent=path.join(root,'assembly'),plans=path.join(root,'plans');
 await mkdir(assemblyParent,{mode:0o700});await mkdir(plans);
 const put=async(n:string,b:string)=>{const p=path.join(root,n);await writeFile(p,b);return {path:p,sha256:createHash('sha256').update(b).digest('hex')};};
 const baseline={profile:'sky130-legacy',liberty:await put('base.lib',lib(cell('keep')+cell('old'))),lef:await put('base.lef',lef(macro('keep')+' '+macro('old')))};
 const commonGds=await put('common.gds','source-bound common GDS');
 const merged=await assembleCandidate({baseline,candidates:[
  {profile:'sky130-legacy',master:'old',operation:'replace',liberty:await put('replace.lib',lib(cell('old','!A'))),lef:await put('replace.lef',lef(macro('old')))},
  {profile:'sky130-legacy',master:'new',operation:'add',liberty:await put('add.lib',lib(cell('new'))),lef:await put('add.lef',lef(macro('new')))},
 ],requiredMasters:['keep','new','old'],expectedSite:'core',commonGds,outputParent:assemblyParent,outputName:'merged'});
 const asset=await put('asset','fixed common input'),sdc=await put('common.sdc','create_clock -period 10 [get_ports clk]');
 const rtl=await put('top.sv','module top(input clk); endmodule'),rc=await put('rc.tcl','set_wire_rc');
 const reference={liberty:await put('official.lib','unchanged official liberty'),lef:await put('official.lef','unchanged official lef')};
 const treatment={liberty:baseline.liberty,lef:baseline.lef};
 const qualification={schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:asset,sdc,toolchain:asset,flow:asset,technology:asset,gds:asset,masterList:asset,activity:asset},branches:{reference,treatment}};
 const qref=await put('qualification.json',JSON.stringify(qualification));
 const staged={schemaVersion:'acg.staged-submission-plan.v1',qualificationPlan:qref,inputs:{common:{rtl:[rtl],top:'top',sdc,rc,activity:asset,case:asset,technologyLef:asset,commonGds:asset,toolchain:asset,tracks:asset,floorplanFixture:asset,physicalSupport:asset},branches:{reference,treatment}}};
 const template=await put('template.json',JSON.stringify(staged));
 const result=await buildCandidatePlan({template,treatment:{liberty:merged.liberty,lef:merged.lef},commonGds:merged.commonGds,masterList:merged.masterList},plans);
 expect(await loadCandidatePlan(result.manifest)).toEqual(result);
 const q=await loadPairedIbexPlan(result.qualificationPlan),s=await loadStagedSubmissionPlan(result.stagedPlan);
 expect(q.branches.reference).toEqual(reference);expect(s.inputs.branches.reference).toEqual(reference);
 expect(q.common).toEqual({...qualification.common,gds:merged.commonGds,masterList:merged.masterList});
 expect(s.inputs.common).toEqual({...staged.inputs.common,commonGds:merged.commonGds});
 expect(q.branches.treatment).toEqual({liberty:merged.liberty,lef:merged.lef});
 expect(s.inputs.branches.treatment).toEqual(q.branches.treatment);
 expect(await readFile(q.branches.treatment.liberty.path,'utf8')).toContain('function : "!A"');
 expect(await readFile(q.branches.treatment.lef.path,'utf8')).toContain('MACRO new');
 expect(JSON.parse(await readFile(q.common.masterList.path,'utf8'))).toEqual(['keep','new','old']);
 expect(merged.manifest.eligible).toBe(false);expect(result).toMatchObject({status:'constructed',eligibleForFlow:false});
 expect((await pairedIbexAvailability(result.qualificationPlan)).available).toBe(false);
});
