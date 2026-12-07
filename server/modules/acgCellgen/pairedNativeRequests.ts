import type {AcgPairedIbexPlan} from '../../../shared/contracts/acgPairedIbex.ts';

type JsonRecord=Record<string,unknown>;
const object=(x:unknown):x is JsonRecord=>!!x && typeof x==='object' && !Array.isArray(x);
const copy=(x:unknown):JsonRecord=>JSON.parse(JSON.stringify(x)) as JsonRecord;
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
const ref=(x:unknown,p:{path:string;sha256:string})=>object(x) && x.path===p.path && x.sha256===p.sha256 && Object.keys(x).sort().join(',')==='path,sha256';
const supportHelpers=['support_role_integration_v1.py','support_role_materializer_v2.py','support_role_resolver.py','support_role_make_capture_v1.py'];
const pinned=(x:unknown):x is {path:string;sha256:string}=>object(x) && Object.keys(x).sort().join(',')==='path,sha256' && typeof x.path==='string' && /^\/[A-Za-z0-9_./-]+$/.test(x.path) && typeof x.sha256==='string' && /^[a-f0-9]{64}$/.test(x.sha256);
function validateCommonSupport(common:unknown,request:JsonRecord):void {
 if(!object(common) || Object.keys(common).sort().join(',')!=='flowPolicy,helpers,rolePolicy,schemaVersion,technologyLef' || common.schemaVersion!=='acg.support-integration-input.v1' || !pinned(common.technologyLef) || !pinned(common.rolePolicy) || !pinned(common.flowPolicy) || !Array.isArray(common.helpers) || common.helpers.length!==supportHelpers.length)throw new Error('Invalid common support integration binding');
 const helpers=common.helpers;
 for(let i=0;i<supportHelpers.length;i++)if(!pinned(helpers[i]) || !helpers[i].path.endsWith('/'+supportHelpers[i]))throw new Error('Invalid common support helper binding');
 if(!same(request.supportRoleIntegration,common))throw new Error('Reference support policy/helpers differ from common comparison binding');
}
const pdnHelpers=['pdn_landing_planner_v1.py','pdn_landing_audit_v1.py','pdn_landing_pg_graph_v1.py','pdn_landing_odb_v1.py','pdn_landing_readback_v2.py','pdn_landing_stage_policy_v2.py','pdn_landing_stage_v4.py','pdn_landing_stage_runner_v4.py','pdn_landing_obstructions_v2.py','common_site_pdn.py','pdn_landing_stage_prepare_v4.py'];
function validateCommonPdn(value:unknown):void {
 if(!object(value) || Object.keys(value).sort().join(',')!=='helpers,policy,schemaVersion,supervisor' || value.schemaVersion!=='acg.paired-pdn-input.v1' || !pinned(value.policy) || !pinned(value.supervisor) || !Array.isArray(value.helpers) || value.helpers.length!==pdnHelpers.length)throw new Error('Invalid common PDN policy/helper closure');
 for(let i=0;i<pdnHelpers.length;i++){const helper=value.helpers[i];if(!pinned(helper) || !helper.path.endsWith('/'+pdnHelpers[i]))throw new Error('Invalid common PDN helper binding');}
}
const physicalScripts=['floorplan.tcl','global_place.tcl','detail_place.tcl','cts.tcl','pdn.tcl'];
function validateCommonPhysical(common:unknown,request:JsonRecord):void {
 if(!object(common) || Object.keys(common).sort().join(',')!=='helper,pdn,policy,schemaVersion,scripts' || common.schemaVersion!=='acg.paired-physical-input.v1' || !pinned(common.policy) || !pinned(common.helper) || !common.helper.path.endsWith('/paired_physical_flow_v1.py') || !object(common.scripts))throw new Error('Invalid common physical integration binding');
 validateCommonPdn(common.pdn);
 if(Object.keys(common.scripts).sort().join(',')!==[...physicalScripts].sort().join(','))throw new Error('Incomplete common physical script bindings');
 for(const name of physicalScripts){const script=common.scripts[name];if(!pinned(script) || !script.path.endsWith('/'+name))throw new Error('Invalid common physical script binding');}
 if(!same(request.physicalFlowIntegration,common) || (request.commonPhysicalIntegration!==undefined && !same(request.commonPhysicalIntegration,common)))throw new Error('Physical policy differs from common comparison binding');
}
/**
 * Derive both branches from one authenticated native template. The template is
 * administrator-owned, and its complete commonBindings must equal the verified
 * plan. This builds requests only; it does not qualify or admit a library.
 * One combined Liberty and one combined LEF per branch are currently supported.
 */
export function buildPairedNativeRequests(plan:AcgPairedIbexPlan,planSha256:string,template:unknown,treatmentDiscrepancies:unknown[],observed?:{inventorySha256:string;helpers:unknown[]}):{reference:JsonRecord;treatment:JsonRecord}{
 if(!/^[a-f0-9]{64}$/.test(planSha256) || !object(template) || !object(template.commonBindings) || !object(template.request))throw new Error('Invalid paired native template');
 const physicalV3=template.schemaVersion==='acg.paired-native-template.v3';
 const supportV2=physicalV3 || template.schemaVersion==='acg.paired-native-template.v2';
 if(physicalV3)validateCommonPhysical(template.commonPhysicalIntegration,template.request);
 else if(template.request.physicalFlowIntegration!==undefined || template.request.commonPhysicalIntegration!==undefined)throw new Error('Physical policy requires common v3 binding');
 if(supportV2){
  if(Object.keys(template).sort().join(',')!==(physicalV3?'commonBindings,commonPhysicalIntegration,commonSupportIntegration,request,schemaVersion':'commonBindings,commonSupportIntegration,request,schemaVersion'))throw new Error('Invalid paired native template');
  validateCommonSupport(template.commonSupportIntegration,template.request);
 }else if(Object.keys(template).sort().join(',')!=='commonBindings,request,schemaVersion' || template.schemaVersion!=='acg.paired-native-template.v1' || template.request.supportRoleIntegration!==undefined)throw new Error('Invalid paired native template; support requires common v2 binding');
 const keys=Object.keys(plan.common).sort();if(!same(Object.keys(template.commonBindings).sort(),keys))throw new Error('Incomplete paired common bindings');
 for(const key of keys){const expected=plan.common[key as keyof typeof plan.common];if(!ref(template.commonBindings[key],expected))throw new Error('Paired common binding differs: '+key);}
 const reference=copy(template.request),audit=reference.closureAudit;
 if(physicalV3)reference.commonPhysicalIntegration=copy(template.commonPhysicalIntegration);
 if(supportV2){
  if(!object(audit) || audit.supportMasters!==undefined)throw new Error('V2 supportMasters must be derived from selected branch inputs, not a static template');
  for(const [key,value] of [['commonMasterCatalog',plan.common.masterList],['supportBranchBindings',plan.branches]] as const){
   if(reference[key]!==undefined && !same(reference[key],value))throw new Error('Support master catalog/branch binding differs from common plan');
   reference[key]=JSON.parse(JSON.stringify(value));
  }
 }
 if(reference.schemaVersion!=='acg.paired-ibex-native.v1' || reference.branch!=='reference' || reference.planSha256!==planSha256 || reference.commonGdsSha256!==plan.common.gds.sha256 || reference.selectedLibertySha256!==plan.branches.reference.liberty.sha256 || reference.selectedLefSha256!==plan.branches.reference.lef.sha256 || !ref(reference.renderedSdc,plan.common.sdc) || !object(audit) || !object(audit.resolvedConfig) || !object(reference.makeVariables))throw new Error('Reference request differs from paired plan');
 if(!same(audit.customLibertyFiles,[plan.branches.reference.liberty]) || !same(audit.customLefFiles,[plan.branches.reference.lef]) || !same(audit.customGdsFiles,[plan.common.gds]))throw new Error('Reference physical audit differs from paired plan');
 const variables=reference.makeVariables, resolved=audit.resolvedConfig;
 for(const key of ['BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES','LIB_FILES'])if(variables[key]!==plan.branches.reference.liberty.path || !same(resolved[key],[plan.branches.reference.liberty.path]))throw new Error('Reference Liberty configuration differs');
 for(const [key,value] of [['SC_LEF',plan.branches.reference.lef.path],['GDS_FILES',plan.common.gds.path]] as const)if(variables[key]!==value || !same(resolved[key],[value]))throw new Error('Reference physical configuration differs');
 // Empty overrides must be explicit: an omitted make variable could inherit a
 // different platform library or block macro from the host configuration.
 for(const key of ['ADDITIONAL_LIBS','ADDITIONAL_LEFS','ADDITIONAL_GDS','DFF_LIB_FILE','ADDITIONAL_TYP_LIBS','ADDITIONAL_FAST_LIBS','ADDITIONAL_SLOW_LIBS','BLOCK_LEFS','BLOCK_GDS','BLOCK_TYP_LIBS','BLOCK_FAST_LIBS','BLOCK_SLOW_LIBS']) {
  if(variables[key]!=='' || !same(resolved[key],[]))throw new Error('Uncontrolled extra physical input: '+key);
 }
 if(!Array.isArray(audit.stockAreaDiscrepancies) || !Array.isArray(treatmentDiscrepancies))throw new Error('Physical audit discrepancy evidence required');
 if(reference.observedBaselineInventorySha256!==undefined || reference.observedHelpers!==undefined){
  if(!observed || reference.observedBaselineInventorySha256!==observed.inventorySha256 || !same(reference.observedHelpers,observed.helpers))throw new Error('Official-only diagnostic cannot be promoted to a pair');
 }
 const treatment=copy(reference), ta=treatment.closureAudit as JsonRecord,tv=treatment.makeVariables as JsonRecord,tr=ta.resolvedConfig as JsonRecord;
 treatment.branch='treatment';treatment.selectedLibertySha256=plan.branches.treatment.liberty.sha256;treatment.selectedLefSha256=plan.branches.treatment.lef.sha256;
 ta.customLibertyFiles=[plan.branches.treatment.liberty];ta.customLefFiles=[plan.branches.treatment.lef];ta.stockAreaDiscrepancies=JSON.parse(JSON.stringify(treatmentDiscrepancies));
 for(const key of ['BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES','LIB_FILES']){tv[key]=plan.branches.treatment.liberty.path;tr[key]=[plan.branches.treatment.liberty.path];}
 tv.SC_LEF=plan.branches.treatment.lef.path;tr.SC_LEF=[plan.branches.treatment.lef.path];
 if(supportV2){validateCommonSupport(template.commonSupportIntegration,reference);validateCommonSupport(template.commonSupportIntegration,treatment);}
 if(physicalV3){validateCommonPhysical(template.commonPhysicalIntegration,reference);validateCommonPhysical(template.commonPhysicalIntegration,treatment);}
 return {reference,treatment};
}
