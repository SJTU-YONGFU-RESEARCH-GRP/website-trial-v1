import fs from 'node:fs/promises';
import path from 'node:path';
import {createHash} from 'node:crypto';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {verifiedPipelineArtifact} from '../dtco/preparedModuleJob.ts';
import {CandidateQualificationRepository} from './candidateQualificationRepository.ts';
import {canonical} from './pairedReports.ts';
import type {SitePdnBranch,SitePdnKind,SitePdnRef} from './sitePdnChild.ts';

const digest=(x:string|Buffer)=>createHash('sha256').update(x).digest('hex');
type Base={technologyLef:SitePdnRef;selectedLef:SitePdnRef;commonGds:SitePdnRef;policy:unknown;selectedMasters:string[]};
async function readSitePdnResult(repos:Repositories,storage:StorageService,owner:string,qualification:string,token:string,fence:string,branch:SitePdnBranch,kind:SitePdnKind){
  const row=repos.database.sqlite.prepare('SELECT * FROM acg_qualification_site_pdn_children WHERE qualification_id=? AND owner_id=? AND branch=? AND kind=? AND claim_token=? AND claim_fence=?').get(qualification,owner,branch,kind,token,fence) as {job_id:string;request_json:string;request_sha256:string}|undefined;
  if(!row||digest(row.request_json)!==row.request_sha256)throw Error('Missing bound SITE/PG child');
  const job=repos.jobs.get(row.job_id);if(!job||job.ownerId!==owner||job.moduleId!=='acg-site-pdn'||job.status!=='succeeded'||!job.resultId)throw Error('SITE/PG child has no successful result');
  const result=repos.results.get(job.moduleId,job.resultId,owner,false);if(!result||result.provenance.origin!=='computed'||result.provenance.jobId!==job.id||result.provenance.parserId!=='acg-site-pdn')throw Error('SITE/PG result provenance changed');
  const hits=repos.artifacts.listResult(job.moduleId,job.resultId).filter(a=>a.role==='site-pdn-'+kind&&a.jobId===job.id&&a.ownerId===owner&&result.artifactIds.includes(a.id));if(hits.length!==1)throw Error('SITE/PG output artifact missing or ambiguous');
  const a=hits[0]!,ref={artifactId:a.id,sourceJobId:job.id,resultId:job.resultId,relativePath:a.relativePath,sha256:a.sha256,sizeBytes:a.sizeBytes};
  const raw=await verifiedPipelineArtifact(repos,storage,owner,ref),absolute=await storage.resolveExisting(a.relativePath),step=JSON.parse(row.request_json) as {phase:string;closure:SitePdnRef[]};
  if(step.phase!==kind||!Array.isArray(step.closure)||!step.closure.length)throw Error('SITE/PG source closure missing');
  return {value:JSON.parse(raw.toString('utf8')) as Record<string,unknown>,output:{path:absolute,sha256:a.sha256},jobId:job.id,resultId:job.resultId,sourceClosure:step.closure};
}

/** Authenticate the first completed phase before preparing the physical measurement. */
export async function resolveSitePdnFixture(repos:Repositories,storage:StorageService,owner:string,qualification:string,token:string,fence:string,branch:SitePdnBranch){
 const q=new CandidateQualificationRepository(repos);
 if(!q.active(owner,qualification,token,fence))throw Error('Qualification claim changed');
 const fixture=await readSitePdnResult(repos,storage,owner,qualification,token,fence,branch,'fixture');
 if(!q.active(owner,qualification,token,fence))throw Error('Qualification claim changed');
 if(fixture.value.schemaVersion!=='acg.common-site-pdn.v1'||!Array.isArray(fixture.value.observedInstances)||!Array.isArray(fixture.value.nativePdnShapes))throw Error('SITE/PG fixture report is incomplete');
 return fixture;
}

/** Derive scientific inputs only from successful owner-bound platform results. */
export async function resolveSitePdnResults(repos:Repositories,storage:StorageService,owner:string,qualification:string,token:string,fence:string,branch:SitePdnBranch,base:Base){
 const q=new CandidateQualificationRepository(repos), active=()=>q.active(owner,qualification,token,fence);if(!active())throw Error('Qualification claim changed');
 const fixture=await readSitePdnResult(repos,storage,owner,qualification,token,fence,branch,'fixture'),measurement=await readSitePdnResult(repos,storage,owner,qualification,token,fence,branch,'measurement');if(!active())throw Error('Qualification claim changed');
 if(fixture.value.schemaVersion!=='acg.common-site-pdn.v1'||measurement.value.schemaVersion!=='acg.site-pdn-selected-measurement.v1'||measurement.value.status!=='PRE_RUN_RAIL_SITE_GEOMETRY_MEASURED'||!Array.isArray(fixture.value.observedInstances)||!Array.isArray(fixture.value.nativePdnShapes))throw Error('SITE/PG report is incomplete');
 const request={schemaVersion:'acg.scoped-site-pdn-observation-request.v1',...base,observations:{instances:fixture.value.observedInstances,stripes:fixture.value.nativePdnShapes}};
 const receipt=(x:typeof fixture)=>({schemaVersion:'acg.site-pdn-platform-result-receipt.v1',output:x.output,ownerId:owner,jobId:x.jobId,resultId:x.resultId,exitCode:0,sourceClosure:x.sourceClosure});
 return {request,requestSha256:digest(canonical(request)),fixture:{output:fixture.output,receipt:receipt(fixture)},measurement:{output:measurement.output,receipt:receipt(measurement)}};
}

/** Materialize the registry from owned platform results, never from HTTP inputs. */
export async function materializeSitePdnRegistry(repos:Repositories,storage:StorageService,owner:string,qualification:string,token:string,fence:string,branch:SitePdnBranch,base:Base){
 if(!/^[0-9a-f-]{36}$/.test(qualification)||!['reference','treatment'].includes(branch))throw Error('Invalid qualification identity');
 const result=await resolveSitePdnResults(repos,storage,owner,qualification,token,fence,branch,base);
 const directory=path.resolve(storage.root,'qualification-site-pdn',qualification,branch,result.requestSha256);
 await fs.mkdir(directory,{recursive:true,mode:0o700});if(await fs.realpath(directory)!==directory)throw Error('SITE/PG registry directory is not canonical');
 const put=async(name:string,value:unknown)=>{const bytes=Buffer.from(canonical(value)),p=path.join(directory,name);try{await fs.writeFile(p,bytes,{flag:'wx',mode:0o600});}catch(e){if((e as NodeJS.ErrnoException).code!=='EEXIST')throw e;const st=await fs.lstat(p);if(!st.isFile()||st.isSymbolicLink()||!(await fs.readFile(p)).equals(bytes))throw Error('Existing SITE/PG registry file differs');}return {path:p,sha256:digest(bytes)};};
 const fixtureReceipt=await put('fixture-receipt.json',result.fixture.receipt),physicalReceipt=await put('measurement-receipt.json',result.measurement.receipt);
 const registry={schemaVersion:'acg.site-pdn-producer-registry.v1',records:[{requestSha256:result.requestSha256,fixtureReport:result.fixture.output,fixtureReceipt,physicalMeasurement:result.measurement.output,physicalReceipt}]};
 const registryRef=await put('registry.json',registry);if(!new CandidateQualificationRepository(repos).active(owner,qualification,token,fence))throw Error('Qualification claim changed before registry publication');
 return {request:result.request,registryRef};
}

/** Prepare measurement from an owned completed fixture and server-resolved inputs. */
export async function materializeSitePdnMeasurementRequest(repos:Repositories,storage:StorageService,owner:string,qualification:string,token:string,fence:string,branch:SitePdnBranch,base:Base,closure:SitePdnRef[]){
 if(!/^[0-9a-f-]{36}$/.test(qualification)||!['reference','treatment'].includes(branch))throw Error('Invalid qualification identity');
 const fixture=await resolveSitePdnFixture(repos,storage,owner,qualification,token,fence,branch);
 const expected=['common_site_pdn.py','support_role_resolver.py','research_site_pdn_geometry_v1.py','research_site_pdn_measure_v1.py'];
 const sources=expected.map(name=>{const matches=closure.filter(x=>path.basename(x.path)===name);if(matches.length!==1)throw Error('SITE/PG fixed helper missing or ambiguous');return matches[0]!;});
 const request={schemaVersion:'acg.site-pdn-selected-measure-request.v1',technologyLef:base.technologyLef,selectedLef:base.selectedLef,commonGds:base.commonGds,fixture:fixture.output,placement:base.policy,selectedMasters:base.selectedMasters,sources};
 const bytes=Buffer.from(canonical(request)),sha256=digest(bytes),dir=path.resolve(storage.root,'qualification-site-pdn',qualification,branch,'measurement-input');
 await fs.mkdir(dir,{recursive:true,mode:0o700});if(await fs.realpath(dir)!==dir)throw Error('SITE/PG input directory is not canonical');
 const file=path.join(dir,sha256+'.json');try{await fs.writeFile(file,bytes,{flag:'wx',mode:0o600});}catch(e){if((e as NodeJS.ErrnoException).code!=='EEXIST')throw e;const st=await fs.lstat(file);if(!st.isFile()||st.isSymbolicLink()||!(await fs.readFile(file)).equals(bytes))throw Error('Existing SITE/PG input differs');}
 if(!new CandidateQualificationRepository(repos).active(owner,qualification,token,fence))throw Error('Qualification claim changed before measurement request');
 return {path:file,sha256};
}
