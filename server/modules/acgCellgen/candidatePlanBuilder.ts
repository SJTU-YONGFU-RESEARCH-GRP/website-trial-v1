import {createHash} from 'node:crypto';
import {link,mkdtemp,open,realpath,rm,stat} from 'node:fs/promises';
import path from 'node:path';
import type {AcgPairFile,AcgPairedIbexPlan} from '../../../shared/contracts/acgPairedIbex.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {canonical} from './pairedReports.ts';
import {loadPairedIbexPlan,verifyPairedAsset} from './pairedPlan.ts';
import {loadStagedSubmissionPlan,type StagedSubmissionPlan} from './stagedSubmissionPlan.ts';

/** Server-only references. Construction does not verify research qualification. */
export type CandidatePlanSources={template:AcgPairFile;treatment:{liberty:AcgPairFile;lef:AcgPairFile};commonGds:AcgPairFile;masterList:AcgPairFile;nativeAccessPolicies?:Record<string,unknown>};
export type ConstructedCandidatePlan={status:'constructed';eligibleForFlow:false;manifest:AcgPairFile;qualificationPlan:AcgPairFile;stagedPlan:AcgPairFile};
type Manifest={schemaVersion:'acg.candidate-plan.v1';status:'constructed';eligibleForFlow:false;sources:CandidatePlanSources;qualificationPlan:AcgPairFile;stagedPlan:AcgPairFile};
const sha=(bytes:Buffer)=>createHash('sha256').update(bytes).digest('hex');
const bytes=(value:unknown)=>Buffer.from(canonical(value)+'\n');
const ref=(p:string,b:Buffer):AcgPairFile=>({path:p,sha256:sha(b)});
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:unknown,keys:string[])=>object(v)&&Object.keys(v).sort().join(',')===keys.sort().join(',');
function sources(value:unknown):CandidatePlanSources{
 if(!(exact(value,['template','treatment','commonGds','masterList'])||exact(value,['template','treatment','commonGds','masterList','nativeAccessPolicies']))||!object(value)||!exact(value.treatment,['liberty','lef']))throw Error('Invalid candidate sources');
 if('nativeAccessPolicies' in value&&(!object(value.nativeAccessPolicies)||!Object.keys(value.nativeAccessPolicies).length))throw Error('Invalid candidate native access policies');
 const treatment=value.treatment as Record<string,unknown>;
 for(const v of [value.template,value.commonGds,value.masterList,treatment.liberty,treatment.lef]){
  if(!exact(v,['path','sha256'])||!object(v)||typeof v.path!=='string'||!path.isAbsolute(v.path)||path.normalize(v.path)!==v.path||typeof v.sha256!=='string'||!/^[a-f0-9]{64}$/.test(v.sha256))throw Error('Invalid candidate source reference');
 }
 return JSON.parse(JSON.stringify(value)) as CandidatePlanSources;
}
async function directory(root:string){
 if(!path.isAbsolute(root)||path.normalize(root)!==root||await realpath(root)!==root||!(await stat(root)).isDirectory())throw Error('Invalid candidate output directory');
}
async function derive(input:CandidatePlanSources){
 const template=await loadStagedSubmissionPlan(input.template),qualification=await loadPairedIbexPlan(template.qualificationPlan);
 await Promise.all([input.treatment.liberty,input.treatment.lef,input.commonGds,input.masterList].map(verifyPairedAsset));
 if(template.inputs.common.nativeAccessPolicies)throw Error('Template must not contain candidate native access policies');
 const q:AcgPairedIbexPlan={...qualification,common:{...qualification.common,gds:input.commonGds,masterList:input.masterList},branches:{...qualification.branches,treatment:input.treatment}};
 const staged:StagedSubmissionPlan={...template,inputs:{common:{...template.inputs.common,commonGds:input.commonGds,...(input.nativeAccessPolicies?{nativeAccessPolicies:input.nativeAccessPolicies}:{})},branches:{...template.inputs.branches,treatment:input.treatment}}};
 return {qualification:q,staged};
}
function layout(root:string,input:CandidatePlanSources,d:Awaited<ReturnType<typeof derive>>){
 const qBytes=bytes(d.qualification),qualificationPlan=ref(path.join(root,'qualification-'+sha(qBytes)+'.json'),qBytes);
 const sBytes=bytes({...d.staged,qualificationPlan}),stagedPlan=ref(path.join(root,'staged-'+sha(sBytes)+'.json'),sBytes);
 const value:Manifest={schemaVersion:'acg.candidate-plan.v1',status:'constructed',eligibleForFlow:false,sources:input,qualificationPlan,stagedPlan};
 const mBytes=bytes(value),manifest=ref(path.join(root,'candidate-manifest.json'),mBytes);
 return {qBytes,sBytes,mBytes,value,qualificationPlan,stagedPlan,manifest};
}
async function exclusive(p:string,b:Buffer){const fd=await open(p,'wx',0o600);try{await fd.writeFile(b);await fd.sync();}finally{await fd.close();}}
async function syncDirectory(root:string){const fd=await open(root,'r');try{await fd.sync();}finally{await fd.close();}}
/** Same immutable-file publication pattern as stagedScientificVerifier; never overwrites. */
async function publish(temporary:string,destination:AcgPairFile){
 try{await link(temporary,destination.path);}catch(error){if((error as NodeJS.ErrnoException).code!=='EEXIST')throw error;}
 await verifiedFile(destination);await syncDirectory(path.dirname(destination.path));
}
/** Consumers must load this committed manifest; loose plan files are not readiness. */
export async function loadCandidatePlan(manifest:AcgPairFile):Promise<ConstructedCandidatePlan>{
 const root=path.dirname(manifest.path);await directory(root);
 if(path.basename(manifest.path)!=='candidate-manifest.json')throw Error('Invalid candidate manifest path');
 const raw=await verifiedFile(manifest),value:unknown=JSON.parse(raw.toString('utf8'));
 if(!exact(value,['schemaVersion','status','eligibleForFlow','sources','qualificationPlan','stagedPlan'])||!object(value)||value.schemaVersion!=='acg.candidate-plan.v1'||value.status!=='constructed'||value.eligibleForFlow!==false)throw Error('Invalid candidate manifest');
 const input=sources(value.sources),expected=layout(root,input,await derive(input));
 if(!raw.equals(expected.mBytes))throw Error('Candidate manifest differs');
 if(!(await verifiedFile(expected.qualificationPlan)).equals(expected.qBytes)||!(await verifiedFile(expected.stagedPlan)).equals(expected.sBytes))throw Error('Candidate plans differ');
 await loadPairedIbexPlan(expected.qualificationPlan);await loadStagedSubmissionPlan(expected.stagedPlan);
 // Recheck source closure and manifest after all asynchronous validation.
 const after=layout(root,input,await derive(input));if(!after.mBytes.equals(raw))throw Error('Candidate sources changed');
 await verifiedFile(manifest);
 return {status:'constructed',eligibleForFlow:false,manifest,qualificationPlan:expected.qualificationPlan,stagedPlan:expected.stagedPlan};
}
/** No HTTP paths, admission overrides, worker dispatch or qualification claims. */
export async function buildCandidatePlan(request:CandidatePlanSources,outputDirectory:string,ownsFence:()=>boolean=()=>true):Promise<ConstructedCandidatePlan>{
 const input=sources(request);await directory(outputDirectory);
 const d=await derive(input),expected=layout(outputDirectory,input,d);
 try{await verifiedFile(expected.manifest);return await loadCandidatePlan(expected.manifest);}catch(error){
  if((error as NodeJS.ErrnoException).code!=='ENOENT')throw error;
 }
 const stage=await mkdtemp(path.join(outputDirectory,'.candidate-'));
 try{
  const q=ref(path.join(stage,'qualification.json'),expected.qBytes);await exclusive(q.path,expected.qBytes);
  const sBytes=bytes({...d.staged,qualificationPlan:q}),s=ref(path.join(stage,'staged.json'),sBytes);await exclusive(s.path,sBytes);
  await loadPairedIbexPlan(q);await loadStagedSubmissionPlan(s);
  const rechecked=layout(outputDirectory,input,await derive(input));if(!rechecked.mBytes.equals(expected.mBytes))throw Error('Candidate sources changed');
  if(!ownsFence())throw Error('Candidate publication fence lost');await publish(q.path,expected.qualificationPlan);
  const finalStage=path.join(stage,'final-staged.json');await exclusive(finalStage,expected.sBytes);
  await loadStagedSubmissionPlan(ref(finalStage,expected.sBytes));if(!ownsFence())throw Error('Candidate publication fence lost');await publish(finalStage,expected.stagedPlan);
  const commit=path.join(stage,'manifest.json');await exclusive(commit,expected.mBytes);
  if(!ownsFence())throw Error('Candidate publication fence lost');await publish(commit,expected.manifest);
  return await loadCandidatePlan(expected.manifest);
 }finally{await rm(stage,{recursive:true,force:true});}
}
