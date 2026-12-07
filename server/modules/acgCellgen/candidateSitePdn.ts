import {setTimeout as delay} from 'node:timers/promises';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {ModuleRegistry} from '../../app/modules/registry.ts';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import {loadSitePdnRuntimeConfig} from './sitePdnBootstrap.ts';
import {reserveSitePdnChild,enqueueSitePdnChild} from './sitePdnChild.ts';
import {materializeSitePdnMeasurementRequest,materializeSitePdnRegistry} from './sitePdnResult.ts';

class SitePdnChildFailure extends Error {
 constructor(readonly jobId:string){super('SITE/PG child failed ('+jobId+')');}
}
type SitePdnOutcome=Awaited<ReturnType<typeof materializeSitePdnRegistry>>|{failedStage:'fixture'|'measurement';jobId:string};

/** Existing module queues run the children; this wait owns no separate scheduler. */
export async function prepareCandidateSitePdn(input:{
 repos:Repositories;storage:StorageService;registry:ModuleRegistry;owner:string;qualification:string;token:string;fence:string;
 config:AcgPairFile;technologyLef:AcgPairFile;commonGds:AcgPairFile;catalog:Record<'reference'|'treatment',AcgPairFile>;
 branches:Record<'reference'|'treatment',{liberty:AcgPairFile;lef:AcgPairFile}>;
 masters:Record<'reference'|'treatment',string[]>;placement:unknown;active:()=>boolean;signal:AbortSignal;cancelJob:(id:string)=>void;
}){
 const {repos,storage,registry,owner,qualification,token,fence,signal,active}=input;
 const config=await loadSitePdnRuntimeConfig({EDA_ACG_SITE_PDN_CONFIG:input.config.path,EDA_ACG_SITE_PDN_CONFIG_SHA256:input.config.sha256});
 if(!config)throw Error('SITE/PG administrator configuration missing');
 const check=()=>{if(signal.aborted||!active())throw Error('SITE/PG qualification cancelled or fence lost');};
 const cancel=()=>{const rows=repos.database.sqlite.prepare('SELECT job_id FROM acg_qualification_site_pdn_children WHERE qualification_id=? AND owner_id=? AND claim_token=? AND claim_fence=?').all(qualification,owner,token,fence) as {job_id:string}[];for(const row of rows){const job=repos.jobs.get(row.job_id);if(job&&['queued','running'].includes(job.status)){try{repos.jobs.requestCancel(job.id);}catch(error){if(['queued','running'].includes(repos.jobs.get(job.id)?.status??''))console.error('SITE/PG cancellation request failed',error);}input.cancelJob(job.id);}}};
 const onAbort=()=>cancel();signal.addEventListener('abort',onAbort,{once:true});
 const wait=async(id:string)=>{for(;;){check();const job=repos.jobs.get(id);if(!job||job.ownerId!==owner||job.moduleId!=='acg-site-pdn')throw Error('SITE/PG child identity changed');if(job.status==='succeeded')return;if(job.status==='failed')throw new SitePdnChildFailure(id);if(['cancelled','interrupted'].includes(job.status))throw Error('SITE/PG child failed: '+job.status);await delay(100,undefined,{signal});}};
 const run=async(branch:'reference'|'treatment',kind:'fixture'|'measurement',step:Parameters<typeof reserveSitePdnChild>[8])=>{
  check();const id=reserveSitePdnChild(repos,storage,owner,qualification,token,fence,branch,kind,step);
  const job=repos.jobs.get(id)!;
  // Re-entry must never prepare an already enqueued or successful child again.
  if(job.status==='draft')await enqueueSitePdnChild(repos,storage,registry,owner,qualification,token,fence,id);
  await wait(id);
 };
 try{
  const outputs={} as Record<'reference'|'treatment',SitePdnOutcome>;
  for(const branch of ['reference','treatment'] as const){
   check();const selected=input.branches[branch],base={technologyLef:input.technologyLef,selectedLef:selected.lef,commonGds:input.commonGds,policy:input.placement,selectedMasters:input.masters[branch]};
   let stage:'fixture'|'measurement'='fixture';
   try{
    await run(branch,'fixture',{source:config.fixtureSource,closure:config.fixtureClosure,inputs:{tech:input.technologyLef,lef:selected.lef,liberty:selected.liberty,catalog:input.catalog[branch]}});
    stage='measurement';
    const request=await materializeSitePdnMeasurementRequest(repos,storage,owner,qualification,token,fence,branch,base,config.measurementClosure);
    await run(branch,'measurement',{source:config.measurementSource,closure:config.measurementClosure,inputs:{request}});
    outputs[branch]=await materializeSitePdnRegistry(repos,storage,owner,qualification,token,fence,branch,base);
   }catch(error){
    if(!(error instanceof SitePdnChildFailure))throw error;
    check();
    outputs[branch]={failedStage:stage,jobId:error.jobId};
   }
  }
  check();
  return outputs;
 }catch(error){cancel();throw error;}finally{signal.removeEventListener('abort',onAbort);}
}
