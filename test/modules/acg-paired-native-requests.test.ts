import {describe,it,expect} from 'vitest';
import {buildPairedNativeRequests} from '../../server/modules/acgCellgen/pairedNativeRequests.ts';
import type {AcgPairedIbexPlan} from '../../shared/contracts/acgPairedIbex.ts';
const f=(name:string)=>({path:'/locked/'+name,sha256:name.padEnd(64,'a').slice(0,64)});
function fixture(){
 const plan:AcgPairedIbexPlan={schemaVersion:'acg.paired-ibex-plan.v1',common:{rtl:f('rtl'),sdc:f('sdc'),toolchain:f('tool'),flow:f('flow'),technology:f('tech'),gds:f('gds'),masterList:f('masters'),activity:f('activity')},branches:{reference:{liberty:f('official'),lef:f('official-lef')},treatment:{liberty:f('research'),lef:f('research-lef')}}};
 const lib=plan.branches.reference.liberty.path,lef=plan.branches.reference.lef.path,gds=plan.common.gds.path;
 const vars={BC_LIB_FILES:lib,WC_LIB_FILES:lib,TC_LIB_FILES:lib,LIB_FILES:lib,SC_LEF:lef,GDS_FILES:gds,NUM_CORES:'8'};
 const resolved={BC_LIB_FILES:[lib],WC_LIB_FILES:[lib],TC_LIB_FILES:[lib],LIB_FILES:[lib],SC_LEF:[lef],GDS_FILES:[gds]};
 for(const key of ['ADDITIONAL_LIBS','ADDITIONAL_LEFS','ADDITIONAL_GDS','DFF_LIB_FILE','ADDITIONAL_TYP_LIBS','ADDITIONAL_FAST_LIBS','ADDITIONAL_SLOW_LIBS','BLOCK_LEFS','BLOCK_GDS','BLOCK_TYP_LIBS','BLOCK_FAST_LIBS','BLOCK_SLOW_LIBS']){(vars as Record<string,string>)[key]='';(resolved as Record<string,string[]>)[key]=[];}
 const template={schemaVersion:'acg.paired-native-template.v1',commonBindings:plan.common,request:{schemaVersion:'acg.paired-ibex-native.v1',branch:'reference',planSha256:'f'.repeat(64),commonGdsSha256:plan.common.gds.sha256,selectedLibertySha256:plan.branches.reference.liberty.sha256,selectedLefSha256:plan.branches.reference.lef.sha256,renderedSdc:plan.common.sdc,makeVariables:vars,seed:42,closureAudit:{customLibertyFiles:[plan.branches.reference.liberty],customLefFiles:[plan.branches.reference.lef],customGdsFiles:[plan.common.gds],stockAreaDiscrepancies:[],resolvedConfig:resolved}}};
 return {plan,template};
}
describe('derived paired native requests',()=>{
 it('changes only the locked physical selections and retains a shared execution plan',()=>{
  const {plan,template}=fixture();const result=buildPairedNativeRequests(plan,'f'.repeat(64),template,[]);
  expect(result.reference.branch).toBe('reference');expect(result.treatment.branch).toBe('treatment');expect(result.treatment.seed).toBe(result.reference.seed);
  expect((result.treatment.makeVariables as Record<string,string>).SC_LEF).toBe(plan.branches.treatment.lef.path);
  expect((result.treatment.makeVariables as Record<string,string>).GDS_FILES).toBe(plan.common.gds.path);
  expect(template.request.branch).toBe('reference');
 });
 it('rejects changed common inputs and reference branch substitution',()=>{
  const {plan,template}=fixture();const altered=structuredClone(template);altered.commonBindings.sdc=f('other');
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),altered,[])).toThrow(/common binding/);
  const swapped=structuredClone(template);swapped.request.makeVariables.LIB_FILES='/other.lib';
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),swapped,[])).toThrow(/Liberty/);
 });
 it('rejects hidden additional library defaults and explicit overrides',()=>{
  const {plan,template}=fixture(); const omitted=structuredClone(template); delete (omitted.request.makeVariables as Record<string,string>).DFF_LIB_FILE;
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),omitted,[])).toThrow(/extra physical input/);
  const extra=structuredClone(template); (extra.request.makeVariables as Record<string,string>).BLOCK_GDS='/other.gds';
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),extra,[])).toThrow(/extra physical input/);
 });
 it('does not promote an official-only observed diagnostic to a paired branch',()=>{
  const {plan,template}=fixture();const observed={...template,request:{...template.request,observedBaselineInventorySha256:'a'.repeat(64)}};
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),observed,[])).toThrow(/official-only/i);
 });
});

function supportFixture(){
 const {plan,template}=fixture();
 const helperNames=['support_role_integration_v1.py','support_role_materializer_v2.py','support_role_resolver.py','support_role_make_capture_v1.py'];
 const pin=(name:string)=>({path:'/locked/'+name,sha256:'a'.repeat(64)});
 const common={schemaVersion:'acg.support-integration-input.v1',technologyLef:pin('tech.lef'),rolePolicy:pin('roles.json'),flowPolicy:pin('stages.json'),helpers:helperNames.map(pin)};
 return {plan,template:{...template,schemaVersion:'acg.paired-native-template.v2',commonSupportIntegration:common,request:{...template.request,supportRoleIntegration:structuredClone(common)}}};
}
describe('common support comparison binding',()=>{
 it('binds byte-identical common role/stage policy and helper refs to both branches',()=>{
  const {plan,template}=supportFixture();
  const pair=buildPairedNativeRequests(plan,'f'.repeat(64),template,[]);
  expect(pair.reference.supportRoleIntegration).toEqual(template.commonSupportIntegration);
  expect(pair.treatment.supportRoleIntegration).toEqual(template.commonSupportIntegration);
  expect(pair.treatment.supportRoleIntegration).not.toBe(pair.reference.supportRoleIntegration);
 });
 it('rejects branch-local policy changes even when all refs have valid hashes',()=>{
  const {plan,template}=supportFixture();
  template.request.supportRoleIntegration.rolePolicy.sha256='b'.repeat(64);
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),template,[])).toThrow(/common comparison binding/);
 });
 it('rejects missing common binding and legacy branch-local support metadata',()=>{
  const {plan,template}=supportFixture();
  const missing={...template} as Record<string,unknown>;delete missing.commonSupportIntegration;
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),missing,[])).toThrow(/template/);
  const legacy={schemaVersion:'acg.paired-native-template.v1',commonBindings:plan.common,request:template.request};
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),legacy,[])).toThrow(/support requires common/);
 });
 it('rejects incomplete/malformed helper closure or unrelated per-branch options',()=>{
  const {plan,template}=supportFixture();
  template.commonSupportIntegration.helpers.pop();
  template.request.supportRoleIntegration=structuredClone(template.commonSupportIntegration);
  expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),template,[])).toThrow(/common support/);
  const fresh=supportFixture();fresh.template.commonSupportIntegration.helpers[1].path='/locked/wrong.py';
  fresh.template.request.supportRoleIntegration=structuredClone(fresh.template.commonSupportIntegration);
  expect(()=>buildPairedNativeRequests(fresh.plan,'f'.repeat(64),fresh.template,[])).toThrow(/helper/);
  const extra=supportFixture();Object.assign(extra.template.commonSupportIntegration,{treatmentOverrides:{}});
  extra.template.request.supportRoleIntegration=structuredClone(extra.template.commonSupportIntegration);
  expect(()=>buildPairedNativeRequests(extra.plan,'f'.repeat(64),extra.template,[])).toThrow(/common support/);
 });
});

describe('selected support catalog projection',()=>{
 it('binds the same common catalog and both selected input identities without inheriting HD masters',()=>{
  const {plan,template}=supportFixture();
  const pair=buildPairedNativeRequests(plan,'f'.repeat(64),template,[]);
  for(const branch of ['reference','treatment'] as const){
   expect(pair[branch].commonMasterCatalog).toEqual(plan.common.masterList);
   expect(pair[branch].supportBranchBindings).toEqual(plan.branches);
   expect((pair[branch].closureAudit as Record<string,unknown>).supportMasters).toBeUndefined();
  }
  expect(pair.reference.supportBranchBindings).not.toBe(pair.treatment.supportBranchBindings);
 });
 it('rejects static reference support names and hidden catalogs/branch identities',()=>{
  const a=supportFixture();
  Object.assign(a.template.request.closureAudit,{supportMasters:['sky130_fd_sc_hd__tapvpwrvgnd_1']});
  expect(()=>buildPairedNativeRequests(a.plan,'f'.repeat(64),a.template,[])).toThrow(/must be derived/);
  const b=supportFixture();Object.assign(b.template.request,{commonMasterCatalog:{path:'/unrelated',sha256:'b'.repeat(64)}});
  expect(()=>buildPairedNativeRequests(b.plan,'f'.repeat(64),b.template,[])).toThrow(/catalog\/branch binding/);
  const c=supportFixture();Object.assign(c.template.request,{supportBranchBindings:{...c.plan.branches,treatment:c.plan.branches.reference}});
  expect(()=>buildPairedNativeRequests(c.plan,'f'.repeat(64),c.template,[])).toThrow(/catalog\/branch binding/);
 });
});

function physicalFixture(){
 const {plan,template}=supportFixture();
 const pin=(name:string)=>({path:'/locked/'+name,sha256:'a'.repeat(64)});
 const scripts=Object.fromEntries(['floorplan.tcl','global_place.tcl','detail_place.tcl','cts.tcl','pdn.tcl'].map(name=>[name,pin(name)]));
 const pdnNames=['pdn_landing_planner_v1.py','pdn_landing_audit_v1.py','pdn_landing_pg_graph_v1.py','pdn_landing_odb_v1.py','pdn_landing_readback_v2.py','pdn_landing_stage_policy_v2.py','pdn_landing_stage_v4.py','pdn_landing_stage_runner_v4.py','pdn_landing_obstructions_v2.py','common_site_pdn.py','pdn_landing_stage_prepare_v4.py'];
 const pdn={schemaVersion:'acg.paired-pdn-input.v1',policy:pin('pdn.json'),supervisor:pin('supervisor.py'),helpers:pdnNames.map(pin)};
 const common={schemaVersion:'acg.paired-physical-input.v1',policy:pin('physical.json'),helper:pin('paired_physical_flow_v1.py'),scripts,pdn};
 return {plan,template:{...template,schemaVersion:'acg.paired-native-template.v3',commonPhysicalIntegration:common,
  request:{...template.request,physicalFlowIntegration:structuredClone(common)}}};
}
describe('common physical comparison binding',()=>{
 it('derives identical physical policy, scripts and helper identities into both branches',()=>{
  const {plan,template}=physicalFixture();
  const pair=buildPairedNativeRequests(plan,'f'.repeat(64),template,[]);
  for(const branch of ['reference','treatment'] as const){
   expect(pair[branch].physicalFlowIntegration).toEqual(template.commonPhysicalIntegration);
   expect(pair[branch].commonPhysicalIntegration).toEqual(template.commonPhysicalIntegration);
  }
  expect(pair.reference.commonPhysicalIntegration).not.toBe(pair.treatment.commonPhysicalIntegration);
 });
 it('rejects branch-local changes and legacy unbound physical settings',()=>{
  const a=physicalFixture();a.template.request.physicalFlowIntegration.policy.sha256='b'.repeat(64);
  expect(()=>buildPairedNativeRequests(a.plan,'f'.repeat(64),a.template,[])).toThrow(/common comparison/);
  const b=physicalFixture();Object.assign(b.template.request,{commonPhysicalIntegration:{schemaVersion:'other'}});
  expect(()=>buildPairedNativeRequests(b.plan,'f'.repeat(64),b.template,[])).toThrow(/common comparison/);
  const c=supportFixture();Object.assign(c.template.request,{physicalFlowIntegration:physicalFixture().template.commonPhysicalIntegration});
  expect(()=>buildPairedNativeRequests(c.plan,'f'.repeat(64),c.template,[])).toThrow(/requires common v3/);
 });
 it('rejects incomplete script closure, unrelated helper or physical overrides',()=>{
  const a=physicalFixture();delete a.template.commonPhysicalIntegration.scripts['cts.tcl'];
  a.template.request.physicalFlowIntegration=structuredClone(a.template.commonPhysicalIntegration);
  expect(()=>buildPairedNativeRequests(a.plan,'f'.repeat(64),a.template,[])).toThrow(/script bindings/);
  const b=physicalFixture();b.template.commonPhysicalIntegration.helper.path='/locked/wrong.py';
  b.template.request.physicalFlowIntegration=structuredClone(b.template.commonPhysicalIntegration);
  expect(()=>buildPairedNativeRequests(b.plan,'f'.repeat(64),b.template,[])).toThrow(/physical integration/);
  const c=physicalFixture();Object.assign(c.template.commonPhysicalIntegration,{treatmentOverrides:{}});
  c.template.request.physicalFlowIntegration=structuredClone(c.template.commonPhysicalIntegration);
  expect(()=>buildPairedNativeRequests(c.plan,'f'.repeat(64),c.template,[])).toThrow(/physical integration/);
 });
});


describe('common post-CTS PDN binding',()=>{
 it('retains the same complete policy and helper closure in both branch requests',()=>{
  const {plan,template}=physicalFixture();
  const pair=buildPairedNativeRequests(plan,'f'.repeat(64),template,[]);
  const left=pair.reference.commonPhysicalIntegration as Record<string,unknown>;
  const right=pair.treatment.commonPhysicalIntegration as Record<string,unknown>;
  expect(left.pdn).toEqual(template.commonPhysicalIntegration.pdn);expect(right.pdn).toEqual(left.pdn);
 });
 it('rejects omitted helper, changed branch policy and unrelated PDN flags',()=>{
  const a=physicalFixture();a.template.commonPhysicalIntegration.pdn.helpers.pop();
  a.template.request.physicalFlowIntegration=structuredClone(a.template.commonPhysicalIntegration);
  expect(()=>buildPairedNativeRequests(a.plan,'f'.repeat(64),a.template,[])).toThrow(/PDN policy\/helper/);
  const b=physicalFixture();b.template.request.physicalFlowIntegration.pdn.policy.sha256='b'.repeat(64);
  expect(()=>buildPairedNativeRequests(b.plan,'f'.repeat(64),b.template,[])).toThrow(/common comparison/);
  const c=physicalFixture();Object.assign(c.template.commonPhysicalIntegration.pdn,{pdnApplied:true});
  c.template.request.physicalFlowIntegration=structuredClone(c.template.commonPhysicalIntegration);
  expect(()=>buildPairedNativeRequests(c.plan,'f'.repeat(64),c.template,[])).toThrow(/PDN policy\/helper/);
 });
});


it('rejects mixing the legacy stage into the common v4 PDN closure',()=>{
 const {plan,template}=physicalFixture();
 const stage=template.commonPhysicalIntegration.pdn.helpers.find(h=>h.path.endsWith('/pdn_landing_stage_v4.py'))!;
 stage.path=stage.path.replace('_v4.py','_v2.py');
 template.request.physicalFlowIntegration=structuredClone(template.commonPhysicalIntegration);
 expect(()=>buildPairedNativeRequests(plan,'f'.repeat(64),template,[])).toThrow(/PDN helper binding/);
});
