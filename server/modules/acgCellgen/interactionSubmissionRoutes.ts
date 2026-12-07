import type {FastifyInstance,FastifyRequest} from 'fastify';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {requireUser,csrfGuard} from '../../app/auth/guards.ts';
import {ApiError} from '../../app/api/errors.ts';
import {success} from '../../app/api/http.ts';
import {experimentalOwnerAllowed} from './experimentalBootstrap.ts';
import {InteractionSubmissionService,parseInteractionRequest} from './interactionSubmission.ts';

export function registerInteractionSubmissionRoutes(app:FastifyInstance,repos:Repositories,storage?:StorageService):void {
 const service=new InteractionSubmissionService(repos,storage);
 const authorized=(r:FastifyRequest)=>{if(!experimentalOwnerAllowed(repos,r.edaUser!.id))throw new ApiError(403,'MODULE_FORBIDDEN','Experimental ACG access is required');};
 const read=[requireUser,async(r:FastifyRequest)=>authorized(r)],write=[...read,csrfGuard(repos)];
 const id=(r:FastifyRequest)=>String((r.params as {id:string}).id);
 const failure=(r:FastifyRequest,error:unknown):never=>{if(error instanceof ApiError)throw error;if(error instanceof Error&&error.message==='Interaction idempotency conflict')throw new ApiError(409,'IDEMPOTENCY_CONFLICT','The request key is already bound to another configuration');authorized(r);r.log.warn({err:error},'interaction submission rejected');throw new ApiError(409,'INTERACTION_UNAVAILABLE','The four-coordinate workflow is unavailable. Retry the same request only after resolving configuration.');};
 app.post('/api/acg-cellgen/interaction-workflows',{preHandler:write},async r=>{
  let body;try{body=parseInteractionRequest(r.body);}catch{throw new ApiError(400,'INVALID_INTERACTION_REQUEST','Supply the fixed cell, arrangement, pin configuration and idempotencyKey');}
  try{return success(await service.reserve(r.edaUser!.id,body));}catch(error){return failure(r,error);}
 });
 app.get('/api/acg-cellgen/interaction-workflows/:id',{preHandler:read},async r=>{
  try{const result=service.read(r.edaUser!.id,id(r));if(!result)throw new ApiError(404,'NOT_FOUND','Interaction submission not found');return success(result);}catch(error){return failure(r,error);}
 });
 app.post('/api/acg-cellgen/interaction-workflows/:id/cancel',{preHandler:write},async r=>{
  if(!r.body||typeof r.body!=='object'||Array.isArray(r.body)||Object.keys(r.body).length)throw new ApiError(400,'INVALID_INTERACTION_REQUEST','Supply an empty object');
  try{const result=service.cancel(r.edaUser!.id,id(r));if(!result)throw new ApiError(404,'NOT_FOUND','Interaction submission not found');return success(result);}catch(error){return failure(r,error);}
 });
}
