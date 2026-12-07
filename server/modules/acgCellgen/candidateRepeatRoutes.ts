import type {FastifyInstance,FastifyRequest} from 'fastify';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {requireUser,csrfGuard} from '../../app/auth/guards.ts';
import {ApiError} from '../../app/api/errors.ts';
import {success} from '../../app/api/http.ts';
import {CandidateRepository,candidateAuthorized} from './candidateRepository.ts';
import {candidateStagedConfigurationRef} from './candidatePairedRoutes.ts';
import {CandidateRepeatService} from './candidateRepeat.ts';

/** Explicit repeat action; the existing single-run action retains its original semantics. */
export function registerCandidateRepeatRoutes(app:FastifyInstance,repos:Repositories,storage?:StorageService):void {
 const candidates=new CandidateRepository(repos);
 const authorized=(r:FastifyRequest)=>{if(!candidateAuthorized(repos,r.edaUser!.id))throw new ApiError(403,'MODULE_FORBIDDEN','ACG and DTCO access are required');};
 const read=[requireUser,async(r:FastifyRequest)=>authorized(r)],write=[...read,csrfGuard(repos)];
 const owned=(r:FastifyRequest)=>{const id=String((r.params as {id:string}).id);if(!candidates.get(r.edaUser!.id,id))throw new ApiError(404,'NOT_FOUND','Candidate preparation not found');return id;};
 const failure=(r:FastifyRequest,error:unknown):never=>{if(error instanceof ApiError)throw error;authorized(r);r.log.warn({err:error},'candidate repeat rejected');throw new ApiError(409,'CANDIDATE_REPEAT_UNAVAILABLE','Repeat verification is unavailable. Recheck candidate qualification and retry the same request.');};
 app.post('/api/acg-cellgen/candidates/:id/paired-repeats',{preHandler:write},async r=>{
  const candidateId=owned(r),body=r.body as Record<string,unknown>|null;
  if(!body||typeof body!=='object'||Array.isArray(body)||Object.keys(body).join(',')!=='idempotencyKey'||typeof body.idempotencyKey!=='string'||!/^[A-Za-z0-9_-]{16,128}$/.test(body.idempotencyKey))throw new ApiError(400,'INVALID_REPEAT_REQUEST','Supply only idempotencyKey');
  if(!storage)throw new ApiError(409,'CANDIDATE_REPEAT_UNAVAILABLE','Paired workflow storage is unavailable');
  try{const result=await new CandidateRepeatService(repos,storage).reserve(r.edaUser!.id,body.idempotencyKey,candidateId,candidateStagedConfigurationRef()??{path:'',sha256:''},()=>candidateAuthorized(repos,r.edaUser!.id));authorized(r);owned(r);return success(result);}catch(error){return failure(r,error);}
 });
 app.get('/api/acg-cellgen/candidates/:id/paired-repeats',{preHandler:read},async r=>{
  const candidateId=owned(r),owner=r.edaUser!.id;
  if(!storage)throw new ApiError(409,'CANDIDATE_REPEAT_UNAVAILABLE','Paired workflow storage is unavailable');
  try{
   const result=await new CandidateRepeatService(repos,storage).latest(owner,candidateId,()=>candidateAuthorized(repos,owner));
   authorized(r);owned(r);return success(result);
  }catch(error){return failure(r,error);}
 });
 app.get('/api/acg-cellgen/candidates/:id/paired-repeats/:runId',{preHandler:read},async r=>{
  const candidateId=owned(r),runId=String((r.params as {runId:string}).runId);
  if(!storage)throw new ApiError(409,'CANDIDATE_REPEAT_UNAVAILABLE','Paired workflow storage is unavailable');
  try{const value=await new CandidateRepeatService(repos,storage).read(r.edaUser!.id,candidateId,runId,()=>candidateAuthorized(repos,r.edaUser!.id));authorized(r);owned(r);if(!value)throw new ApiError(404,'NOT_FOUND','Candidate repeat not found');return success(value);}catch(error){return failure(r,error);}
 });
}
