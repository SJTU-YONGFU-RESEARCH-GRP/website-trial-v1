import {validateResearchContext,verifyResearchAdmission,type ResearchVerificationContext} from './researchAdmission.ts';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import path from 'node:path';
import type {AcgPairFile,AcgPairedIbexPlan} from '../../../shared/contracts/acgPairedIbex.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {loadPairedIbexPlan} from './pairedPlan.ts';
import {buildPairedNativeRequests} from './pairedNativeRequests.ts';
import {verifyPairedActivityBinding} from './pairedActivity.ts';

const exec=promisify(execFile);
const obj=(x:unknown):x is Record<string,unknown>=>!!x && typeof x==='object' && !Array.isArray(x);
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
export interface PairedRuntimeConfig {plan:AcgPairFile;template:AcgPairFile;inventory:AcgPairFile;python:AcgPairFile;helpers:AcgPairFile[];treatmentDiscrepancies:unknown[];closureRoot?:string;researchAdmission?:ResearchVerificationContext}
/** Pinned administrator config; this verifies an observed host snapshot, not a qualified library. */
export async function loadPairedRuntimeConfig(ref:AcgPairFile):Promise<{plan:AcgPairedIbexPlan;planSha256:string;requests:{reference:Record<string,unknown>;treatment:Record<string,unknown>};python:AcgPairFile;driver:AcgPairFile}>{
 const c:unknown=JSON.parse((await verifiedFile(ref)).toString('utf8'));
 const v2=obj(c)&&c.schemaVersion==='acg.paired-runtime-config.v2';
 if(!obj(c) || (!v2&&c.schemaVersion!=='acg.paired-runtime-config.v1') || Object.keys(c).sort().join(',')!==(v2?'closureRoot,helpers,inventory,plan,python,researchAdmission,schemaVersion,template,treatmentDiscrepancies':'helpers,inventory,plan,python,schemaVersion,template,treatmentDiscrepancies') || !Array.isArray(c.helpers) || c.helpers.length!==4 || !Array.isArray(c.treatmentDiscrepancies))throw new Error('Invalid paired administrator configuration');
 const config=c as unknown as PairedRuntimeConfig, plan=await loadPairedIbexPlan(config.plan);
 const [templateBytes,inventoryBytes]=await Promise.all([verifiedFile(config.template),verifiedFile(config.inventory,64*1024*1024),verifiedFile(config.python,64*1024*1024),...config.helpers.map(x=>verifiedFile(x,64*1024*1024))]);
 const inventory:unknown=JSON.parse(inventoryBytes.toString('utf8')),template:unknown=JSON.parse(templateBytes.toString('utf8'));
 if(!obj(inventory) || inventory.schemaVersion!=='acg.paired-observed-baseline.v1' || inventory.status!=='observed-unqualified' || !obj(inventory.files) || !obj(template) || !obj(template.request))throw new Error('Invalid observed closure or native template');
 // Current verifier implementation is tied to this exact observed root; do not silently apply it elsewhere.
 const root=v2?config.closureRoot!:'/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4';
 if(typeof root!=='string'||!path.isAbsolute(root)||path.resolve(root)!==root)throw new Error('Invalid immutable closure root');
 if(v2){validateResearchContext(config.researchAdmission);if(!same(config.researchAdmission.python,config.python))throw new Error('Research verifier Python differs');const proof=await verifyResearchAdmission(config.plan,config.researchAdmission);if(!proof.available)throw new Error('Scoped research prerequisites remain unavailable');}
 if(config.inventory.path!==path.join(root,'inventory.json') || !same(plan.common.flow,config.inventory) || !same(plan.common.toolchain,config.inventory) || template.request.flowSource!==path.join(root,'flow'))throw new Error('Paired observed closure binding differs');
 const names=['paired_ibex.py','verify_paired_baseline.py','scan_ibex.py','scan_ibex_inputs.py'];
 if(config.helpers.some((h,i)=>path.basename(h.path)!==names[i]))throw new Error('Invalid paired helper order');
 const helperRoot=path.dirname(config.helpers[0].path);
 if(path.basename(helperRoot)!=='acg_cellgen' || path.dirname(config.helpers[1].path)!==helperRoot || config.helpers.slice(2).some(h=>path.dirname(h.path)!==path.join(path.dirname(helperRoot),'dtco')))throw new Error('Paired helper import layout differs');
 if(!same(template.request.pythonExecutable,config.python))throw new Error('Paired Python identity differs');
 const files=inventory.files;
 for(const file of [plan.common.rtl,plan.common.sdc,plan.common.technology,plan.common.gds,plan.common.masterList,plan.common.activity]){
  const relative=path.relative(root,file.path),entry=files[relative];
  if(relative.startsWith('..') || path.isAbsolute(relative) || !obj(entry) || entry.sha256!==file.sha256)throw new Error('Common input is outside observed closure');
 }
 if(!same(template.request.observedHelpers,config.helpers) || template.request.observedBaselineInventorySha256!==config.inventory.sha256)throw new Error('Native helper closure differs');
 const request=template.request;
 if(!obj(request.frozenInputs) || !obj(request.makeVariables) || !obj(inventory.host) || !obj(inventory.host.executables))throw new Error('Native closure inputs missing');
 for(const key of ['DESIGN_CONFIG','RCX_RULES','OPENROAD_EXE','YOSYS_EXE','SDC_FILE']){
  const item=request.frozenInputs[key];
  if(!obj(item) || typeof item.path!=='string' || typeof item.sha256!=='string' || request.makeVariables[key]!==item.path)throw new Error('Native frozen input differs: '+key);
  const rel=path.relative(root,item.path),entry=files[rel];
  if(rel.startsWith('..') || path.isAbsolute(rel) || !obj(entry) || entry.sha256!==item.sha256)throw new Error('Native input is outside observed closure: '+key);
 }
 if(!same(request.frozenInputs.SDC_FILE,plan.common.sdc))throw new Error('Native timing constraint differs');
 const design=request.frozenInputs.DESIGN_CONFIG as AcgPairFile;
 const designText=(await verifiedFile(design)).toString('utf8');
 if(!designText.includes(plan.common.rtl.path))throw new Error('Native RTL is not bound by design configuration');
 const activityHelpers=await verifyPairedActivityBinding(request,plan.common.activity,helperRoot);

 const verifier=config.helpers[1];
 const result=await exec(config.python.path,[verifier.path,'--inventory-sha256',config.inventory.sha256,...(v2?['--closure-root',root]:[])],{timeout:120000,maxBuffer:1024*1024,env:{PATH:'/usr/bin:/bin',LANG:'C.UTF-8',LC_ALL:'C.UTF-8',PYTHONDONTWRITEBYTECODE:'1',HOME:'/tmp'}});
 const receipt:unknown=JSON.parse(result.stdout);
 if(!obj(receipt) || receipt.status!=='PASS' || receipt.inventorySha256!==config.inventory.sha256)throw new Error('Observed closure verification failed');
 // Recheck mutable admin files after the verifier returned.
 await Promise.all([verifiedFile(ref),verifiedFile(config.template),verifiedFile(config.plan),verifiedFile(config.python,64*1024*1024),verifiedFile(config.inventory,64*1024*1024),...config.helpers.map(x=>verifiedFile(x,64*1024*1024))]);
 const requests=buildPairedNativeRequests(plan,config.plan.sha256,template,config.treatmentDiscrepancies,{inventorySha256:config.inventory.sha256,helpers:config.helpers});
 if(activityHelpers.length){
  for(const branch of ['reference','treatment'] as const){
   await verifyPairedActivityBinding(requests[branch],plan.common.activity,helperRoot);
   const checked=await exec(config.python.path,[activityHelpers[0].path,'--check-json',JSON.stringify(requests[branch])],{timeout:30000,maxBuffer:1024*1024,env:{PATH:'/usr/bin:/bin',LC_ALL:'C.UTF-8',PYTHONDONTWRITEBYTECODE:'1',PYTHONNOUSERSITE:'1',HOME:'/tmp'}});
   const proof:unknown=JSON.parse(checked.stdout);
   if(!obj(proof)||proof.kind!=='scoped-async-inactive-v1'||typeof proof.policyDigest!=='string'||!/^[a-f0-9]{64}$/.test(proof.policyDigest)||proof.fullAsyncModeAvailable!==false)throw Error('Scoped activity semantic validation failed');
  }
  await Promise.all([verifiedFile(ref),verifiedFile(config.template),verifiedFile(config.plan),verifiedFile(config.python,64*1024*1024),verifiedFile(config.inventory,64*1024*1024),...config.helpers.map(x=>verifiedFile(x,64*1024*1024)),verifiedFile(plan.common.activity),...activityHelpers.map(x=>verifiedFile(x))]);
 }
 if(v2)for(const branch of ['reference','treatment'] as const){requests[branch].researchAdmission={plan:config.plan,admission:config.researchAdmission!.admission,...(config.researchAdmission!.physicalRegistry?{physicalRegistry:config.researchAdmission!.physicalRegistry}:{}),...(config.researchAdmission!.characterizationRegistry?{characterizationRegistry:config.researchAdmission!.characterizationRegistry}:{}),...(config.researchAdmission!.geometryRegistry?{geometryRegistry:config.researchAdmission!.geometryRegistry}:{}),...(config.researchAdmission!.sitePdnRegistries?{sitePdnRegistries:config.researchAdmission!.sitePdnRegistries}:{}),...(config.researchAdmission!.sitePdnSources?{sitePdnSources:config.researchAdmission!.sitePdnSources}:{})};requests[branch].commonClosureRoot=root;}
 return {plan,planSha256:config.plan.sha256,requests,python:config.python,driver:config.helpers[0]};
}
