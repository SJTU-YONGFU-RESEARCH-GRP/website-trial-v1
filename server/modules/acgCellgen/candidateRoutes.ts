import type {FastifyInstance,FastifyRequest} from 'fastify';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import {requireUser,csrfGuard} from '../../app/auth/guards.ts';
import {ApiError} from '../../app/api/errors.ts';
import {success} from '../../app/api/http.ts';
import {CandidateRepository,candidateAuthorized,candidateRequest} from './candidateRepository.ts';
import {candidateConfigurationRef,candidateOptions,loadCandidateConfiguration} from './candidateConfig.ts';
import {resolveCandidateWorkflowInputs} from './candidateWorkflowInputs.ts';
import {AcgWorkflowRepository} from './workflowRepository.ts';
import {CandidateQualificationRepository} from './candidateQualificationRepository.ts';
import {withEventProgress,withLatchPulseProgress,withClockObservationGaps} from './candidateEventProgress.ts';
export function registerCandidateRoutes(app:FastifyInstance,repos:Repositories,storage?:StorageService,configured:AcgPairFile|null=candidateConfigurationRef()):void {
 const config=configured?{...configured}:null,repository=new CandidateRepository(repos),qualification=new CandidateQualificationRepository(repos);
 const authorized=(request:FastifyRequest)=>{if(!candidateAuthorized(repos,request.edaUser!.id))throw new ApiError(403,'MODULE_FORBIDDEN','ACG and DTCO access are required');};
 const read=[requireUser,async(request:FastifyRequest)=>authorized(request)],write=[...read,csrfGuard(repos)];
 const owned=(owner:string,id:string)=>{const r=repository.get(owner,id);if(!r)throw new ApiError(404,'NOT_FOUND','Candidate preparation not found');return r;};
 const create=async(request:FastifyRequest,body:unknown,retryOf:string|null=null)=>{
  let input;try{input=candidateRequest(body);}catch{throw new ApiError(400,'INVALID_CANDIDATE_REQUEST','Supply only templateId, unique workflowIds and idempotencyKey');}
  const owner=request.edaUser!.id;let old;
  try{old=repository.existing(owner,input,retryOf);}catch{throw new ApiError(409,'IDEMPOTENCY_CONFLICT','Request key already used for a different candidate');}
  if(old)return repository.view(old);
  if(!config||!storage)throw new ApiError(503,'CANDIDATE_UNAVAILABLE','An administrator must configure candidate preparation and storage');
  const workflows=new AcgWorkflowRepository(repos);for(const id of input.workflowIds)if(!workflows.get(owner,id))throw new ApiError(404,'NOT_FOUND','Selected workflow not found');
  try {
   const c=await loadCandidateConfiguration(config),template=c.templates.find(t=>t.id===input.templateId);
   if(!template)throw new ApiError(400,'UNKNOWN_CANDIDATE_TEMPLATE','Select an administrator-provided template');
   const selection=await resolveCandidateWorkflowInputs(repos,storage,owner,input.workflowIds,template.nativeProfiles);
   if(selection.profile!==template.profile)throw new ApiError(400,'CANDIDATE_PROFILE_MISMATCH','Selected workflows do not match the template profile');
   authorized(request);return repository.view(repository.reserve(owner,input,{config,selection,retryOf}));
  }catch(error){if(error instanceof ApiError)throw error;if(error instanceof Error&&error.message==='Candidate idempotency conflict')throw new ApiError(409,'IDEMPOTENCY_CONFLICT','Request key already used for a different candidate');request.log.error({err:error},'candidate input verification failed');throw new ApiError(400,'CANDIDATE_INPUTS_UNAVAILABLE','Selected workflows or administrator assets could not be verified. Complete the workflows or ask an administrator to refresh the template.');}
 };
 app.get('/api/acg-cellgen/candidate-options',{preHandler:read},async request=>{const result=await candidateOptions(config);authorized(request);return success(result);});
 app.get('/api/acg-cellgen/candidates',{preHandler:read},async request=>success(repository.list(request.edaUser!.id).map(r=>repository.view(r))));
 app.get('/api/acg-cellgen/candidates/:id',{preHandler:read},async request=>success(repository.view(owned(request.edaUser!.id,String((request.params as {id:string}).id)))));
 app.post('/api/acg-cellgen/candidates',{preHandler:write},async request=>success(await create(request,request.body)));
 app.post('/api/acg-cellgen/candidates/:id/cancel',{preHandler:write},async request=>{
  if(request.body!==undefined&&(!request.body||typeof request.body!=='object'||Array.isArray(request.body)||Object.keys(request.body).length))throw new ApiError(400,'INVALID_CANDIDATE_REQUEST','Cancellation accepts no parameters');
  const owner=request.edaUser!.id,id=String((request.params as {id:string}).id);owned(owner,id);repository.cancel(owner,id);return success(repository.view(owned(owner,id)));
 });
 app.get('/api/acg-cellgen/candidates/:id/qualification',{preHandler:read},async request=>{const owner=request.edaUser!.id,id=String((request.params as {id:string}).id);const plan=repository.view(owned(owner,id)).result?.qualificationPlanSha256;
  const rows=[];
  for(const stored of qualification.list(owner,id)){
   let row=qualification.view(stored);
   if(storage&&plan){
    row=await withEventProgress(storage,row,plan);
    row=await withLatchPulseProgress(storage,row,plan);
    row=await withClockObservationGaps(storage,row,stored.result_json);
   }
   rows.push(row);
  }
  return success(rows);});
 app.post('/api/acg-cellgen/candidates/:id/qualification',{preHandler:write},async request=>{
  const owner=request.edaUser!.id,id=String((request.params as {id:string}).id),c=owned(owner,id),b=request.body as Record<string,unknown>|null;
  if(!b||typeof b!=='object'||Array.isArray(b)||Object.keys(b).join(',')!=='idempotencyKey'||typeof b.idempotencyKey!=='string'||!/^[A-Za-z0-9_-]{16,128}$/.test(b.idempotencyKey))throw new ApiError(400,'INVALID_QUALIFICATION_REQUEST','Supply only idempotencyKey');
  if(c.status!=='constructed')throw new ApiError(409,'CANDIDATE_NOT_CONSTRUCTED','Complete candidate preparation before requesting checks');
  return success(qualification.view(qualification.reserve(owner,id,b.idempotencyKey)));
 });
 app.post('/api/acg-cellgen/candidates/:id/qualification/:checkId/cancel',{preHandler:write},async request=>{
  const owner=request.edaUser!.id,p=request.params as {id:string;checkId:string};owned(owner,p.id);
  if(request.body!==undefined&&(!request.body||typeof request.body!=='object'||Array.isArray(request.body)||Object.keys(request.body).length))throw new ApiError(400,'INVALID_QUALIFICATION_REQUEST','Cancellation accepts no parameters');
  const r=qualification.get(owner,p.checkId);if(!r||r.candidate_id!==p.id)throw new ApiError(404,'NOT_FOUND','Candidate check not found');
  qualification.cancel(owner,p.checkId);return success(qualification.view(qualification.get(owner,p.checkId)!));
 });
 app.post('/api/acg-cellgen/candidates/:id/retry',{preHandler:write},async request=>{
  const owner=request.edaUser!.id,id=String((request.params as {id:string}).id),old=owned(owner,id),body=request.body as Record<string,unknown>|null;
  if(!body||typeof body!=='object'||Array.isArray(body)||Object.keys(body).join(',')!=='idempotencyKey')throw new ApiError(400,'INVALID_CANDIDATE_REQUEST','Retry accepts only idempotencyKey');
  if(!['pending','failed'].includes(old.status))throw new ApiError(409,'CANDIDATE_NOT_RETRYABLE','Only pending or failed preparations can be retried');
  return success(await create(request,{...JSON.parse(old.request_json),idempotencyKey:body.idempotencyKey},id));
 });
}
