import {createHash} from 'node:crypto';
import type {AcgPairedIbexPlan,AcgPairedReadBranch} from '../../../shared/contracts/acgPairedIbex.ts';
export function canonical(value:unknown):string {
 if(Array.isArray(value))return '['+value.map(canonical).join(',')+']';
 if(value&&typeof value==='object')return '{'+Object.keys(value).sort().map(k=>JSON.stringify(k)+':'+canonical((value as Record<string,unknown>)[k])).join(',')+'}';
 return JSON.stringify(value);
}
export const reportSha=(value:unknown)=>createHash('sha256').update(canonical(value)).digest('hex');
const equal=(a:unknown,b:unknown)=>canonical(a)===canonical(b);
const commonKeys=['activity','flow','gds','masterList','rtl','sdc','technology','toolchain'];
/** Hashes only: reports expose no administrator-local filesystem paths. */
export function pairedLock(plan:AcgPairedIbexPlan,planSha256:string){
 if(!/^[a-f0-9]{64}$/.test(planSha256)||!equal(Object.keys(plan.common).sort(),commonKeys)||!equal(Object.keys(plan.branches).sort(),['reference','treatment']))throw Error('Invalid common paired inputs');
 const commonInputs=Object.fromEntries(commonKeys.map(k=>{const f=plan.common[k as keyof typeof plan.common];if(!f||!/^[a-f0-9]{64}$/.test(f.sha256))throw Error('Invalid common hash');return [k,{sha256:f.sha256}];}));
 const branchLibraries=Object.fromEntries((['reference','treatment'] as const).map(k=>{const b=plan.branches[k];if(!b||!equal(Object.keys(b).sort(),['lef','liberty'])||![b.lef.sha256,b.liberty.sha256].every(x=>/^[a-f0-9]{64}$/.test(x)))throw Error('Invalid library-only paired variation');return [k,{libertySha256:b.liberty.sha256,lefSha256:b.lef.sha256}];}));
 return {schemaVersion:'acg.paired-shared-lock.v1',planSha256,commonInputs,commonSha256:reportSha(commonInputs),branchLibraries};
}
export function validatePairedLock(value:unknown,plan:AcgPairedIbexPlan,sha:string){if(!equal(value,pairedLock(plan,sha)))throw Error('Shared lock differs from paired plan');}
export interface ReportBranch {kind:'reference'|'treatment';jobId:string;resultId:string;result:NonNullable<AcgPairedReadBranch['result']>}
export function pairedComparison(runId:string,plan:AcgPairedIbexPlan,planSha256:string,branches:ReportBranch[]){
 if(!runId||branches.length!==2||new Set(branches.map(b=>b.kind)).size!==2||new Set(branches.map(b=>b.jobId)).size!==2||new Set(branches.map(b=>b.resultId)).size!==2)throw Error('Two verified branches required');
 const lock=pairedLock(plan,planSha256);
 const rows=(['reference','treatment'] as const).map(kind=>{const b=branches.find(x=>x.kind===kind)!;if(!b.jobId||!b.resultId||b.result.provenance.planSha256!==planSha256)throw Error('Different paired result plan');
 const expected=lock.branchLibraries[kind];if(b.result.provenance.libertySha256!==expected.libertySha256||b.result.provenance.lefSha256!==expected.lefSha256||b.result.provenance.commonGdsSha256!==plan.common.gds.sha256||b.result.provenance.sdcSha256!==plan.common.sdc.sha256)throw Error('Different paired result inputs');
 if(Object.values(b.result.metrics).some(v=>typeof v!=='number'||!Number.isFinite(v)))throw Error('Invalid paired metrics');
 return {kind,jobId:b.jobId,resultId:b.resultId,metrics:b.result.metrics,timing:b.result.timing,operatingMode:b.result.operatingMode??null,sourceArtifacts:Object.fromEntries(b.result.artifacts.filter(a=>a.role!=='comparative-ppa').sort((a,c)=>a.role.localeCompare(c.role)).map(a=>[a.role,{id:a.id,sha256:a.sha256,sizeBytes:a.sizeBytes}]))};});
 return {schemaVersion:'acg.paired-comparison.v1',runId,planSha256,commonSha256:lock.commonSha256,units:{wnsNs:'ns',tnsNs:'ns',powerW:'W',areaUm2:'um2',irDropV:'V',minimumClockPeriodNs:'ns',fmaxMHz:'MHz'},branches:rows,scope:'Measured paired native outputs; operating assumptions apply. Not independent foundry DRC/LVS or library qualification.'};
}
export function validatePairedComparison(value:unknown,expected:ReturnType<typeof pairedComparison>){if(!equal(value,expected))throw Error('Paired comparison differs from verified source results');}
