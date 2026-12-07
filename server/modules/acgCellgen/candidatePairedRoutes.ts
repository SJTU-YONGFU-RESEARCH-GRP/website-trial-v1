import type {FastifyInstance,FastifyRequest} from 'fastify';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {AcgPairFile,AcgCandidatePairedOptions} from '../../../shared/contracts/acgPairedIbex.ts';
import {requireUser,csrfGuard} from '../../app/auth/guards.ts';
import {ApiError} from '../../app/api/errors.ts';
import {success} from '../../app/api/http.ts';
import {CandidateRepository,candidateAuthorized} from './candidateRepository.ts';
import {CandidateQualificationRepository} from './candidateQualificationRepository.ts';
import {AcgPairedIbexRepository} from './pairedRepository.ts';
import {verifiedFile} from './diagnosticConfig.ts';
export function candidateStagedConfigurationRef():AcgPairFile|null {
 const path=process.env.EDA_ACG_STAGED_CONFIG_PATH,sha256=process.env.EDA_ACG_STAGED_CONFIG_SHA256;
 return path?.startsWith('/')&&sha256&&/^[a-f0-9]{64}$/.test(sha256)?{path,sha256}:null;
}
export function registerCandidatePairedRoutes(app:FastifyInstance,repos:Repositories,storage?:StorageService):void {
 const candidates=new CandidateRepository(repos),checks=new CandidateQualificationRepository(repos);
 const authorized=(request:FastifyRequest)=>{if(!candidateAuthorized(repos,request.edaUser!.id))throw new ApiError(403,'MODULE_FORBIDDEN','ACG and DTCO access are required');};
 const read=[requireUser,async(request:FastifyRequest)=>authorized(request)],write=[...read,csrfGuard(repos)];
 const owned=(owner:string,id:string)=>{const row=candidates.get(owner,id);if(!row)throw new ApiError(404,'NOT_FOUND','Candidate preparation not found');return row;};
 const configReady=async(ref:AcgPairFile|null)=>{if(!ref||!storage)return false;try{const config=JSON.parse((await verifiedFile(ref)).toString('utf8'));return config.schemaVersion==='acg.staged-worker-config.v3'&&Object.keys(config).sort().join(',')===['schemaVersion','metadata','dispatch','runRoot','resourcePool'].sort().join(',');}catch{return false;}};
 app.get('/api/acg-cellgen/candidates/:id/paired-options',{preHandler:read},async request=>{
  const owner=request.edaUser!.id,id=String((request.params as {id:string}).id);owned(owner,id);
  const ready=await configReady(candidateStagedConfigurationRef());authorized(request);const row=owned(owner,id),reasons:string[]=[];
  if(!ready)reasons.push('An administrator must configure the v3 paired workflow worker and storage.');
  if(row.status!=='constructed')reasons.push('Complete candidate preparation first.');
  const latest=checks.latest(owner,id);
  if(!latest||!checks.view(latest).available)reasons.push('Complete all eight candidate qualification checks.');
  const result:AcgCandidatePairedOptions={candidateId:id,available:reasons.length===0,reasons};return success(result);
 });
 app.post('/api/acg-cellgen/candidates/:id/paired-runs',{preHandler:write},async request=>{
  const owner=request.edaUser!.id,id=String((request.params as {id:string}).id),body=request.body as Record<string,unknown>|null;owned(owner,id);
  if(!body||typeof body!=='object'||Array.isArray(body)||Object.keys(body).join(',')!=='idempotencyKey'||typeof body.idempotencyKey!=='string'||!/^[A-Za-z0-9_-]{16,128}$/.test(body.idempotencyKey))throw new ApiError(400,'INVALID_PAIRED_REQUEST','Supply only idempotencyKey');
  if(!storage)throw new ApiError(409,'PAIRED_UNAVAILABLE','Paired workflow storage is unavailable');
  const journal=new AcgPairedIbexRepository(repos,storage),config=candidateStagedConfigurationRef();
  // An acknowledged request remains recoverable even after administrator configuration changes.
  const previous=journal.findRequest(owner,body.idempotencyKey);
  if(!previous&&!(await configReady(config)))throw new ApiError(409,'PAIRED_UNAVAILABLE','An administrator must configure the v3 paired workflow worker');
  authorized(request);owned(owner,id);
  try{
   const runId=await journal.reserveCandidateStaged(owner,body.idempotencyKey,id,config??{path:'',sha256:''});authorized(request);
   const row=journal.get(owner,runId);if(!row)throw Error('Paired run unavailable');
   return success({id:runId,status:String(row.status),planSha256:String(row.plan_sha256)});
  }catch(error){if(error instanceof ApiError)throw error;if(!candidateAuthorized(repos,owner))throw new ApiError(403,'MODULE_FORBIDDEN','ACG and DTCO access are required');if(error instanceof Error&&error.message==='Paired request key conflict')throw new ApiError(409,'IDEMPOTENCY_CONFLICT','Request key already belongs to another candidate');request.log.warn({err:error},'candidate paired submission rejected');throw new ApiError(409,'CANDIDATE_PAIRED_UNAVAILABLE','Candidate qualification or paired configuration changed. Recheck candidate qualification and retry.');}
 });
}
