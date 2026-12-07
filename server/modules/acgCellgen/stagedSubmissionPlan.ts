import path from 'node:path';
import {verifiedFile} from './diagnosticConfig.ts';
import {loadPairedIbexPlan,verifyPairedAsset} from './pairedPlan.ts';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import type {StagedRecipeInputs} from './stagedPlatformClient.ts';

const object=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
const exact=(x:unknown,keys:readonly string[]):x is Record<string,unknown>=>object(x)&&Object.keys(x).sort().join(',')===[...keys].sort().join(',');
const ref=(x:unknown):x is AcgPairFile=>exact(x,['path','sha256'])&&typeof x.path==='string'&&path.isAbsolute(x.path)&&path.normalize(x.path)===x.path&&typeof x.sha256==='string'&&/^[a-f0-9]{64}$/.test(x.sha256);
const same=(a:AcgPairFile,b:AcgPairFile)=>a.path===b.path&&a.sha256===b.sha256;
const commonRefs=['sdc','rc','activity','case','technologyLef','commonGds','toolchain','tracks','floorplanFixture','physicalSupport'];
export type StagedSubmissionPlan={schemaVersion:'acg.staged-submission-plan.v1';qualificationPlan:AcgPairFile;inputs:StagedRecipeInputs};
/** The qualification plan is admission authority; it does not describe the full execution recipe. */
export async function loadStagedSubmissionPlan(planRef:AcgPairFile):Promise<StagedSubmissionPlan>{
 const value:unknown=JSON.parse((await verifiedFile(planRef)).toString('utf8'));
 if(!exact(value,['schemaVersion','qualificationPlan','inputs'])||value.schemaVersion!=='acg.staged-submission-plan.v1'||!ref(value.qualificationPlan)||!exact(value.inputs,['common','branches']))throw Error('Invalid staged submission plan');
 const inputs=value.inputs as Record<string,unknown>,common=inputs.common,branches=inputs.branches;
 if(!(exact(common,['rtl','top',...commonRefs])||exact(common,['rtl','top',...commonRefs,'nativeAccessPolicies']))||!Array.isArray(common.rtl)||!common.rtl.length||!common.rtl.every(ref)||typeof common.top!=='string'||!common.top.trim()||!commonRefs.every(k=>ref(common[k]))||!exact(branches,['reference','treatment']))throw Error('Invalid staged recipe inputs');
 if('nativeAccessPolicies' in common){
  const policies=common.nativeAccessPolicies;
  if(!object(policies)||!Object.keys(policies).length)throw Error('Invalid native access policies');
  for(const [name,item] of Object.entries(policies)){
   if(!name||!exact(item,['sidecar','normalizedSha256','count','phase','profile','generationConfig','source','gds','lef'])||!['sidecar','profile','generationConfig','source','gds','lef'].every(k=>ref(item[k]))||typeof item.normalizedSha256!=='string'||!/^[a-f0-9]{64}$/.test(item.normalizedSha256)||![1,2].includes(item.count as number)||![0,1].includes(item.phase as number))throw Error('Invalid native access policy');
   for(const key of ['sidecar','profile','generationConfig','source','gds','lef'])await verifyPairedAsset(item[key] as AcgPairFile);
  }
 }
 if(new Set(common.rtl.map(r=>r.path)).size!==common.rtl.length||common.rtl.some(r=>!['.v','.sv'].includes(path.extname(r.path))))throw Error('Invalid staged RTL paths');
 if(path.extname((common.sdc as AcgPairFile).path)!=='.sdc'||path.extname((common.rc as AcgPairFile).path)!=='.tcl')throw Error('Invalid staged SDC or RC extension');
 for(const k of ['reference','treatment'])if(!exact(branches[k],['liberty','lef'])||!ref(branches[k].liberty)||!ref(branches[k].lef))throw Error('Invalid staged branch');
 const qualification=await loadPairedIbexPlan(value.qualificationPlan);
 for(const k of ['reference','treatment'] as const){const b=branches[k] as {liberty:AcgPairFile;lef:AcgPairFile};if(!same(b.liberty,qualification.branches[k].liberty)||!same(b.lef,qualification.branches[k].lef))throw Error('Qualification branch mismatch');}
 for(const [a,b] of [['sdc','sdc'],['commonGds','gds'],['activity','activity'],['toolchain','toolchain']] as const)if(!same(common[a] as AcgPairFile,qualification.common[b]))throw Error('Qualification common input mismatch: '+a);
 for(const r of [...common.rtl,...commonRefs.map(k=>common[k]),...Object.values(branches).flatMap(b=>Object.values(b as object))] as AcgPairFile[])await verifyPairedAsset(r);
 await verifiedFile(value.qualificationPlan);
 await verifiedFile(planRef);
 return value as unknown as StagedSubmissionPlan;
}
