import {verifyResearchAdmission,type ResearchVerificationContext} from './researchAdmission.ts';
import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import fs from 'node:fs/promises';
import path from 'node:path';
import type {AcgPairFile, AcgPairedIbexAvailability, AcgPairedIbexPlan} from '../../../shared/contracts/acgPairedIbex.ts';
import {verifiedFile} from './diagnosticConfig.ts';

const commonKeys=['rtl','sdc','toolchain','flow','technology','gds','masterList','activity'] as const;
const object=(v:unknown):v is Record<string,unknown>=>!!v && typeof v==='object' && !Array.isArray(v);
const exact=(v:unknown,keys:readonly string[])=>object(v) && Object.keys(v).sort().join(',')===[...keys].sort().join(',');
const isRef=(v:unknown):v is AcgPairFile=>exact(v,['path','sha256']) && typeof (v as AcgPairFile).path==='string' && path.isAbsolute((v as AcgPairFile).path) && /^[a-f0-9]{64}$/.test((v as AcgPairFile).sha256);
/** Stream large locked GDS/flow assets, reject symlinks and mutation while reading. */
export async function verifyPairedAsset(ref:AcgPairFile):Promise<void>{
 if(!isRef(ref) || await fs.realpath(ref.path)!==ref.path)throw new Error('Invalid paired plan asset');
 const fd=await fs.open(ref.path,constants.O_RDONLY|constants.O_NOFOLLOW);
 try {
  const before=await fd.stat();if(!before.isFile() || before.size<=0 || before.size>2*1024*1024*1024)throw new Error('Invalid paired plan asset size');
  const hash=createHash('sha256'), buf=Buffer.alloc(1024*1024);let offset=0;
  while(offset<before.size){const n=(await fd.read(buf,0,Math.min(buf.length,before.size-offset),offset)).bytesRead;if(!n)throw new Error('Paired plan asset truncated');hash.update(buf.subarray(0,n));offset+=n;}
  if((await fd.read(buf,0,1,offset)).bytesRead)throw new Error('Paired plan asset grew');
  const after=await fd.stat();if(before.size!==after.size || before.mtimeMs!==after.mtimeMs || before.ctimeMs!==after.ctimeMs || hash.digest('hex')!==ref.sha256)throw new Error('Paired plan asset changed');
 }finally{await fd.close();}
}
/** Only an admin-pinned plan may supply paths. There is no branch-specific script or configuration. */
export async function loadPairedIbexPlan(ref:AcgPairFile):Promise<AcgPairedIbexPlan>{
 const data:unknown=JSON.parse((await verifiedFile(ref)).toString('utf8'));
 if(!exact(data,['schemaVersion','common','branches']) || !object(data) || data.schemaVersion!=='acg.paired-ibex-plan.v1' || !exact(data.common,commonKeys) || !object(data.common) || !commonKeys.every(k=>isRef((data.common as Record<string,unknown>)[k])) || !exact(data.branches,['reference','treatment']) || !object(data.branches))throw new Error('Invalid paired Ibex plan');
 for(const branch of ['reference','treatment']) {const value=data.branches[branch];if(!exact(value,['liberty','lef']) || !object(value) || !isRef(value.liberty) || !isRef(value.lef))throw new Error('Only Liberty and LEF may vary by branch');}
 const plan=data as unknown as AcgPairedIbexPlan;
 await Promise.all([...commonKeys.map(k=>plan.common[k]),plan.branches.reference.liberty,plan.branches.reference.lef,plan.branches.treatment.liberty,plan.branches.treatment.lef].map(verifyPairedAsset));
 return plan;
}
/** A matching single-cell result or declaration cannot qualify a library package. */
export async function pairedIbexAvailability(ref:AcgPairFile,research?:ResearchVerificationContext):Promise<AcgPairedIbexAvailability>{
 await loadPairedIbexPlan(ref);
 if(research){const proof=await verifyResearchAdmission(ref,research);return {available:proof.available,planSha256:ref.sha256,reasons:proof.checks.filter(c=>c.status!=='pass').map(c=>c.branch+'/'+c.capability+': '+c.status+(c.reason?' — '+c.reason:''))};}
 return {available:false,planSha256:ref.sha256,reasons:['Candidate-bound abutment and pin-access qualification is unavailable','Qualified support and sequential master closure is unavailable','Research library membership in the common frozen GDS is not verified','Paired native runtime and admission fence are unavailable']};
}
