import path from 'node:path';
import type {ResearchVerificationContext} from './researchAdmission.ts';
import type {FastifyInstance,FastifyRequest} from 'fastify';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {AcgPairFile,AcgPairedIbexOptions} from '../../../shared/contracts/acgPairedIbex.ts';
import {requireUser,csrfGuard} from '../../app/auth/guards.ts';
import {ApiError} from '../../app/api/errors.ts';
import {success} from '../../app/api/http.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {pairedIbexAvailability} from './pairedPlan.ts';
import {loadPairedRuntimeConfig} from './pairedRuntimeConfig.ts';
import {AcgPairedIbexRepository} from './pairedRepository.ts';
import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import {createConfiguredStagedBootstrap} from './stagedConfiguredBootstrap.ts';
import {canonical} from './pairedReports.ts';

const scopeNotice='Paired Ibex research: both branches use one frozen comparison plan. Only verified native outputs establish PPA; submission does not confer library or flow qualification. Scoped plans: Normal operation: reset/set inactive; startup excluded. Their input activity is propagated by the consumer and requires both-branch constant-control proof.';
const object=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
const sha=(x:unknown):x is string=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const ref=(x:unknown):x is AcgPairFile=>object(x)&&Object.keys(x).sort().join(',')==='path,sha256'&&typeof x.path==='string'&&path.isAbsolute(x.path)&&sha(x.sha256);
/** No client paths or qualification flags. The worker consumes the same admin config. */
async function configured(repos:Repositories,storage:StorageService|undefined):Promise<{options:AcgPairedIbexOptions;plan?:AcgPairFile;config?:AcgPairFile;context?:ResearchVerificationContext;mode?:'staged';workerConfig?:AcgPairFile}>{
 const unavailable=(reasons:string[],planSha256:string|null=null)=>({options:{available:false,reasons,planSha256,scopeNotice}});
 const stagePath=process.env.EDA_ACG_STAGED_CONFIG_PATH,stageHash=process.env.EDA_ACG_STAGED_CONFIG_SHA256;
 if(stagePath||stageHash){
  try{
   if(!stagePath||!sha(stageHash)||!storage)throw Error('Incomplete staged configuration');
   const workerConfig={path:stagePath,sha256:stageHash},worker=JSON.parse((await verifiedFile(workerConfig)).toString('utf8'));
   if(worker.schemaVersion!=='acg.staged-worker-config.v2'||!ref(worker.submissionPlan))throw Error('Staged submission binding required');
   const plan=await loadStagedSubmissionPlan(worker.submissionPlan);
   if(canonical(worker.inputs)!==canonical(plan.inputs))throw Error('Staged recipe differs');
   const filename=process.env.EDA_ACG_PAIRED_CONFIG_PATH,hash=process.env.EDA_ACG_PAIRED_CONFIG_SHA256;
   if(!filename||!sha(hash))throw Error('Qualification configuration required');
   const config={path:filename,sha256:hash},legacy=JSON.parse((await verifiedFile(config)).toString('utf8'));
   if(legacy.schemaVersion!=='acg.paired-runtime-config.v2'||canonical(legacy.plan)!==canonical(plan.qualificationPlan))throw Error('Qualification plan differs');
   const context=legacy.researchAdmission as ResearchVerificationContext;
   if(!object(context)||!['admission,python,verifier','admission,physicalRegistry,python,verifier'].includes(Object.keys(context).sort().join(','))||typeof legacy.closureRoot!=='string'||!path.isAbsolute(legacy.closureRoot)||!ref(context.admission)||!ref(context.python)||!ref(context.verifier)||!ref(legacy.python)||canonical(context.python)!==canonical(legacy.python)||(context.physicalRegistry!==undefined&&!ref(context.physicalRegistry)))throw Error('Invalid qualification context');
   const admission=await pairedIbexAvailability(plan.qualificationPlan,context);
   if(admission.planSha256!==plan.qualificationPlan.sha256||!admission.available)return unavailable(admission.reasons,worker.submissionPlan.sha256);
   if(!await createConfiguredStagedBootstrap(repos,storage))throw Error('Staged worker unavailable');
   const tool=repos.tools.active('acg-paired-ibex').find(t=>t.toolId==='acg-paired-python'&&t.executablePath===worker.metadata.python&&t.enabled),health=tool&&repos.tools.latestHealth(tool.id);
   if(!tool||health?.status!=='healthy'||health.selfTestPassed!==true)return unavailable(['The configured staged worker tool has not passed its health check.'],worker.submissionPlan.sha256);
   await verifiedFile(config);await verifiedFile(workerConfig);
   return {options:{available:true,reasons:[],planSha256:worker.submissionPlan.sha256,scopeNotice},plan:worker.submissionPlan,config,context,mode:'staged',workerConfig};
  }catch{return unavailable(['The administrator-pinned staged submission or its qualification could not be verified.']);}
 }
 const filename=process.env.EDA_ACG_PAIRED_CONFIG_PATH,hash=process.env.EDA_ACG_PAIRED_CONFIG_SHA256;
 if(!filename&&!hash)return unavailable(['No administrator-pinned paired runtime and candidate library plan is configured.']);
 if(!filename||!hash)return unavailable(['Paired administrator configuration is incomplete.']);
 const config={path:filename,sha256:hash};
 try{
  const value:unknown=JSON.parse((await verifiedFile(config)).toString('utf8'));
  if(!object(value)||!['acg.paired-runtime-config.v1','acg.paired-runtime-config.v2'].includes(String(value.schemaVersion))||!object(value.plan)||Object.keys(value.plan).sort().join(',')!=='path,sha256'||typeof value.plan.path!=='string'||!sha(value.plan.sha256))throw new Error('Invalid configuration');
  let context:ResearchVerificationContext|undefined;
  if(value.schemaVersion==='acg.paired-runtime-config.v2'){
   const x=value.researchAdmission;
   if(!object(x)||!['admission,python,verifier','admission,physicalRegistry,python,verifier'].includes(Object.keys(x).sort().join(','))||!ref(x.admission)||!ref(x.python)||!ref(x.verifier)||(x.physicalRegistry!==undefined&&!ref(x.physicalRegistry))||!ref(value.python)||x.python.path!==value.python.path||x.python.sha256!==value.python.sha256||typeof value.closureRoot!=='string'||!path.isAbsolute(value.closureRoot))throw new Error('Invalid administrator admission context');
   context=x as unknown as ResearchVerificationContext;
  }else if(value.researchAdmission!==undefined||value.closureRoot!==undefined)throw new Error('Versioned configuration required');
  const plan=value.plan as unknown as AcgPairFile,admission=await pairedIbexAvailability(plan,context);
  await verifiedFile(config);
  if(admission.planSha256!==plan.sha256)throw new Error('Admission plan mismatch');
  if(!admission.available)return unavailable(admission.reasons,plan.sha256);
  // This branch remains unreachable with the real qualifier. A future ready
  // candidate must also pass the existing complete worker runtime validation.
  if(!storage)return unavailable(['Paired artifact storage is unavailable.'],plan.sha256);
  const loaded=await loadPairedRuntimeConfig(config);
  if(loaded.planSha256!==plan.sha256)throw new Error('Plan changed');
  const tool=repos.tools.active('acg-paired-ibex').find(t=>t.toolId==='acg-paired-python'&&t.executablePath===loaded.python.path&&t.enabled);
  const health=tool&&repos.tools.latestHealth(tool.id);
  if(!tool||health?.status!=='healthy'||health.selfTestPassed!==true)return unavailable(['The configured paired worker tool has not passed its health check.'],plan.sha256);
  await verifiedFile(config);
  return {options:{available:true,reasons:[],planSha256:plan.sha256,scopeNotice},plan,config,context};
 }catch{return unavailable(['The administrator-pinned paired plan or runtime could not be verified. Ask an administrator to inspect its immutable closure.']);}
}
export function registerPairedSubmissionRoutes(app:FastifyInstance,repos:Repositories,storage?:StorageService):void{
 const authorized=(owner:string)=>{const user=repos.users.get(owner);if(!user?.enabled||user.deletedAt||!user.allowedModules.includes('acg')||!user.allowedModules.includes('dtco'))throw new ApiError(403,'MODULE_FORBIDDEN','ACG and DTCO access are required');};
 const read=[requireUser,async(req:FastifyRequest)=>authorized(req.edaUser!.id)],write=[...read,csrfGuard(repos)];
 app.get('/api/acg-cellgen/paired-options',{preHandler:read},async req=>{const value=await configured(repos,storage);authorized(req.edaUser!.id);return success(value.options);});
 app.post('/api/acg-cellgen/paired-runs',{preHandler:write},async req=>{
  const body=req.body;
  if(!object(body)||Object.keys(body).sort().join(',')!=='idempotencyKey,planSha256'||!sha(body.planSha256)||typeof body.idempotencyKey!=='string'||!/^[A-Za-z0-9_-]{16,128}$/.test(body.idempotencyKey))throw new ApiError(400,'INVALID_PAIRED_REQUEST','Select a verified paired plan and supply a request key.');
  const owner=req.edaUser!.id,journal=new AcgPairedIbexRepository(repos,storage!);
  // Accepted retries remain readable even if qualification/config later changes.
  const previous=journal.findRequest(owner,body.idempotencyKey);
  if(previous){if(previous.plan_sha256!==body.planSha256)throw new ApiError(409,'IDEMPOTENCY_CONFLICT','Request key already used for a different paired plan.');return success({id:String(previous.id),status:String(previous.status),planSha256:String(previous.plan_sha256)});}
  const ready=await configured(repos,storage);authorized(owner);
  if(!ready.options.available||!ready.plan||!ready.config)throw new ApiError(409,'PAIRED_UNAVAILABLE',ready.options.reasons.join(' '));
  if(ready.plan.sha256!==body.planSha256)throw new ApiError(409,'PAIRED_PLAN_CHANGED','The configured comparison plan changed. Refresh paired availability before submitting.');
  await verifiedFile(ready.config);authorized(owner);
  let id:string;
  try{id=ready.mode==='staged'&&ready.workerConfig&&ready.context?await journal.reserveStaged(owner,body.idempotencyKey,ready.plan,ready.workerConfig,ready.context):await journal.reserve(owner,body.idempotencyKey,ready.plan,ready.context);}catch(error){
   if(error instanceof Error&&error.message==='Paired request key conflict')throw new ApiError(409,'IDEMPOTENCY_CONFLICT','Request key already used for a different paired plan.');
   if(error instanceof Error&&error.message.startsWith('Paired Ibex unavailable:'))throw new ApiError(409,'PAIRED_UNAVAILABLE','Candidate qualification changed; refresh paired availability.');
   if(!journal.authorized(owner))throw new ApiError(403,'MODULE_FORBIDDEN','ACG and DTCO access are required');
   throw error;
  }
  authorized(owner);const row=journal.get(owner,id)!;
  return success({id,status:String(row.status),planSha256:String(row.plan_sha256)});
 });
 app.post('/api/acg-cellgen/paired-runs/:id/cancel',{preHandler:write},async req=>{
  if(req.body!==undefined&&(!object(req.body)||Object.keys(req.body).length))throw new ApiError(400,'INVALID_PAIRED_REQUEST','Cancellation accepts no parameters.');
  const owner=req.edaUser!.id,id=String((req.params as {id:string}).id),journal=new AcgPairedIbexRepository(repos,storage!);
  if(!journal.get(owner,id))throw new ApiError(404,'NOT_FOUND','Paired run not found');
  journal.cancel(owner,id);const row=journal.get(owner,id)!;return success({id,status:String(row.status),planSha256:String(row.plan_sha256)});
 });
}
