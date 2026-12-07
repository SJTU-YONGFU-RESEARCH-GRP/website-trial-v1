import {canonical,pairedLock} from './pairedReports.ts';
import { PAIRED_ARTIFACT_MAX_BYTES } from './pairedArtifactLimits.ts';
import fs from 'node:fs/promises';
import {constants} from 'node:fs';
import path from 'node:path';
import {createHash} from 'node:crypto';
import type {ModuleAdapterV1,JsonObject,StepExecutionContextV1} from '../../../shared/contracts/v1.ts';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import type {Repositories} from '../../app/db/repositories.ts';
import type {CoreStepExecutionContextV1} from '../../app/process/coreContext.ts';
import {moduleConfigurationHash} from '../dtco/preparedModuleJob.ts';
import {loadPairedRuntimeConfig} from './pairedRuntimeConfig.ts';
import {validatePairedNativeEvidence} from './pairedRepository.ts';
import {parsePairedTimingReport} from './pairedTiming.ts';

const outputs={gds:'gds.gds',def:'def.def',spef:'spef.spef',sta:'sta.rpt','route-drc-metrics':'route-drc-metrics.json',provenance:'provenance.json','shared-lock':'shared-lock.json'} as const;
const digest=(x:string|Buffer)=>createHash('sha256').update(x).digest('hex');
export const boundedPairedOutput=async(p:string)=>{
 if(await fs.realpath(p)!==p)throw new Error('Noncanonical paired output');
 const h=await fs.open(p,constants.O_RDONLY|constants.O_NOFOLLOW);
 try{
  const before=await h.stat();if(!before.isFile()||before.size>2*1024*1024||before.size<1)throw new Error('Invalid native JSON size');
  const data=Buffer.alloc(before.size);let pos=0;
  while(pos<data.length){const n=(await h.read(data,pos,data.length-pos,pos)).bytesRead;if(!n)throw new Error('Native JSON truncated');pos+=n;}
  const overflow=await h.read(Buffer.alloc(1),0,1,pos),after=await h.stat();
  if(overflow.bytesRead||after.size!==before.size||after.mtimeMs!==before.mtimeMs||after.ctimeMs!==before.ctimeMs)throw new Error('Native JSON changed');
  return data;
 }finally{await h.close();}
};
const json=async(p:string)=>JSON.parse((await boundedPairedOutput(p)).toString('utf8')) as Record<string,unknown>;
const binding=(repos:Repositories,owner:string,job:string)=>repos.database.sqlite.prepare("SELECT r.id run_id,r.plan_sha256,r.plan_json,r.status,r.cancel_requested,b.id branch_id,b.kind,b.status branch_status FROM acg_paired_ibex_runs r JOIN acg_paired_ibex_branches b ON b.run_id=r.id WHERE r.owner_id=? AND b.job_id=?").get(owner,job) as {run_id:string;plan_sha256:string;plan_json:string;status:string;cancel_requested:number;branch_id:string;kind:'reference'|'treatment';branch_status:string}|undefined;
function live(repos:Repositories,owner:string,job:string){const u=repos.users.get(owner),b=binding(repos,owner,job);if(!u?.enabled||u.deletedAt||!u.allowedModules.includes('acg')||!u.allowedModules.includes('dtco')||!b||b.status!=='running'||b.cancel_requested||b.branch_status!=='preparing'||!['reference','treatment'].includes(b.kind))throw new Error('Paired execution authorization changed');return b;}
/** Internal worker adapter. No route or qualification is enabled by constructing it. */
export function createPairedNativeAdapter(config:AcgPairFile,repos:Repositories):ModuleAdapterV1 {
 async function expected(owner:string,job:string){const b=live(repos,owner,job),loaded=await loadPairedRuntimeConfig(config);live(repos,owner,job);if(b.plan_sha256!==loaded.planSha256||JSON.stringify(JSON.parse(b.plan_json))!==JSON.stringify(loaded.plan))throw new Error('Paired journal plan differs from administrator closure');return {b,loaded,request:loaded.requests[b.kind]};}
 const validate:ModuleAdapterV1['validateDraft']=async ctx=>{try{const x=await expected(ctx.job.ownerId,ctx.job.id),bytes=JSON.stringify(x.request),file=ctx.files.find(f=>f.relativePath==='paired-request.json');if(!file||file.sha256!==digest(bytes)||ctx.files.length!==1)throw new Error('Paired native request differs');return {valid:true,errors:[],warnings:['Research library qualification is required separately.']};}catch(e){return {valid:false,warnings:[],errors:[{type:'validation',code:'PAIRED_NATIVE_INVALID',message:e instanceof Error?e.message:'Invalid paired request',stepId:null,retryable:false,details:null}]};}};
 async function checked(context:StepExecutionContextV1){const x=await expected(context.job.ownerId,context.job.id);const file=path.join(context.workspacePath,'input','paired-request.json');if(digest(await boundedPairedOutput(file))!==digest(JSON.stringify(x.request)))throw new Error('Paired request changed after freeze');live(repos,context.job.ownerId,context.job.id);return x;}
 async function parse(context:StepExecutionContextV1){const x=await checked(context),base=path.join(context.workspacePath,'output','paired'),result=await json(path.join(base,'result.json')),route=await json(path.join(base,'artifacts',outputs['route-drc-metrics'])),evidence=await json(path.join(base,'artifacts',outputs.provenance));const metrics=result.metrics as Record<string,unknown>, hashes:Record<string,string>={};
  const lockFile=path.join(base,'artifacts',outputs['shared-lock']),lockBytes=canonical(pairedLock(x.loaded.plan,x.loaded.planSha256))+'\n';
  try{await fs.writeFile(lockFile,lockBytes,{flag:'wx',mode:0o600});}catch(error){if((error as NodeJS.ErrnoException).code!=='EEXIST')throw error;if((await boundedPairedOutput(lockFile)).toString('utf8')!==lockBytes)throw Error('Shared lock output changed');}
  for(const [role,name] of Object.entries(outputs)){const file=path.join(base,'artifacts',name);if(await fs.realpath(file)!==file)throw new Error('Noncanonical paired output');const handle=await fs.open(file,constants.O_RDONLY|constants.O_NOFOLLOW);try{const st=await handle.stat();if(!st.isFile()||st.size<1||st.size>PAIRED_ARTIFACT_MAX_BYTES)throw new Error('Invalid paired output size');const hash=createHash('sha256'),buffer=Buffer.alloc(65536);let n=0;for(;;){const v=await handle.read(buffer,0,buffer.length,null);if(!v.bytesRead)break;n+=v.bytesRead;if(n>st.size)throw new Error('Paired output grew');hash.update(buffer.subarray(0,v.bytesRead));}const after=await handle.stat();if(n!==st.size||after.size!==st.size||after.mtimeMs!==st.mtimeMs||after.ctimeMs!==st.ctimeMs)throw new Error('Paired output changed');hashes[role]=hash.digest('hex');}finally{await handle.close();}}
  if(!metrics||!['wnsNs','tnsNs','powerW','areaUm2','irDropV'].every(k=>typeof metrics[k]==='number'&&Number.isFinite(metrics[k]))||Number(metrics.areaUm2)<=0||Number(metrics.powerW)<0||Number(metrics.irDropV)<0)throw new Error('Invalid native paired metrics');
  const staBytes=await boundedPairedOutput(path.join(base,'artifacts',outputs.sta));
  if(digest(staBytes)!==hashes.sta)throw new Error('Timing report changed after artifact verification');
  const timing={...parsePairedTimingReport(staBytes.toString('utf8')),artifactSha256:hashes.sta};
  const measured={...metrics,minimumClockPeriodNs:timing.minimumClockPeriodNs,maxFrequencyMHz:timing.maxFrequencyMHz};
  validatePairedNativeEvidence(x.loaded.plan,x.loaded.planSha256,x.b.kind,measured,route,evidence,hashes);live(repos,context.job.ownerId,context.job.id);return {metrics:measured,timing};
 }
 return {moduleId:'acg-paired-ibex',async capabilities(){return [];},validateDraft:validate,
  async buildPlan(ctx){const v=await validate(ctx);if(!v.valid)throw new Error(v.errors[0].message);const x=await expected(ctx.job.ownerId,ctx.job.id),tool=ctx.job.toolConfigurations.find(t=>t.toolId==='acg-paired-python'&&t.enabled&&t.executablePath===x.loaded.python.path);const timeout=Number(x.request.timeoutSeconds);if(!tool||tool.interpreterPath||tool.entryPoint||tool.environmentNames.length!==0||!Number.isSafeInteger(timeout)||timeout<1||timeout>7200||tool.timeoutSeconds<timeout+60)throw new Error('Paired native tool, environment or timeout unavailable');return {schemaVersion:'eda.job-plan.v1',capabilityVersion:'acg.paired-native.v1',sweep:null,warnings:['Observed host closure; not hermetic or library qualification.'],steps:[{id:'paired-ibex',name:'Run paired Ibex branch',description:'Execute the frozen ORFS request',required:true,weight:1,inputRoles:['paired-request'],outputRoles:Object.keys(outputs),process:{toolConfigurationId:tool.id,executableDisplay:tool.executablePath!,argv:[x.loaded.driver.path,'--input','input/paired-request.json','--output','output/paired'],cwdRelative:'.',environmentNames:[],timeoutSeconds:timeout+60,expectedOutputs:['output/paired/result.json']}}]};},
  async executeStep(ctx){const x=await checked(ctx);const core=ctx as CoreStepExecutionContextV1;const tool=core.runtimeToolConfigurations.find(t=>t.toolId==='acg-paired-python');if(!tool || tool.executablePath!==x.loaded.python.path || tool.interpreterPath || tool.entryPoint || tool.environmentNames.length!==0)throw new Error('Paired native process environment changed');const p=await core.runPlannedProcess();if(p.exitCode!==0)throw new Error('Paired native process failed');return {exitCode:0,outputs:{}};},
  async parseResult(ctx){const {metrics,timing}=await parse(ctx);return {title:'Paired Ibex native run',summary:{},data:{metrics:metrics as JsonObject,timing},artifactRoles:Object.keys(outputs),parserId:'acg-paired-ibex',parserVersion:'2'};},async publishResult(){},
  async collectArtifacts(ctx){await parse(ctx);return Object.entries(outputs).map(([role,name])=>({role,relativePath:`output/paired/artifacts/${name}`,mediaType:name.endsWith('.json')?'application/json':'application/octet-stream',required:true,publish:false}));}
 };
}
/** Materializes only the server-pinned request for the branch already bound in the journal. */
export function createPairedNativeRuntime(config:AcgPairFile,repos:Repositories){return {
 async prepare(owner:string,run:string,branch:string){const row=repos.database.sqlite.prepare('SELECT job_id FROM acg_paired_ibex_branches WHERE id=? AND run_id=?').get(branch,run) as {job_id:string}|undefined;if(!row?.job_id)throw new Error('Paired branch missing');const b=live(repos,owner,row.job_id),loaded=await loadPairedRuntimeConfig(config);live(repos,owner,row.job_id);if(b.plan_sha256!==loaded.planSha256||JSON.stringify(JSON.parse(b.plan_json))!==JSON.stringify(loaded.plan))throw new Error('Paired plan changed');return {inputs:[{relativePath:'paired-request.json',role:'paired-request',content:JSON.stringify(loaded.requests[b.kind])}],parameters:{} as JsonObject,configurationHash:moduleConfigurationHash(repos,'acg-paired-ibex')};},
 async artifacts(owner:string,run:string,branch:string){const row=repos.database.sqlite.prepare('SELECT job_id FROM acg_paired_ibex_branches WHERE id=? AND run_id=?').get(branch,run) as {job_id:string}|undefined;if(!row?.job_id)throw new Error('Paired branch missing');live(repos,owner,row.job_id);const job=repos.jobs.get(row.job_id);if(!job||!job.resultId||job.status!=='succeeded')throw new Error('Paired result unavailable');return repos.artifacts.listJob(job.id).filter(a=>a.resultId===job.resultId).map(a=>({sourceJobId:job.id,resultId:job.resultId!,artifactId:a.id,relativePath:a.relativePath,sha256:a.sha256,sizeBytes:a.sizeBytes}));}
};}
/** Optional private worker bootstrap. An absent config never enables a runtime or admits a pair. */
export async function createConfiguredPairedNativeBootstrap(repos:Repositories,env:NodeJS.ProcessEnv=process.env){
 const filename=env.EDA_ACG_PAIRED_CONFIG_PATH,sha256=env.EDA_ACG_PAIRED_CONFIG_SHA256;
 if(!filename&&!sha256)return null;
 if(!filename||!sha256)throw new Error('Both paired administrator config path and hash are required');
 const config={path:filename,sha256};await loadPairedRuntimeConfig(config);
 return {adapter:createPairedNativeAdapter(config,repos),runtime:createPairedNativeRuntime(config,repos)};
}
