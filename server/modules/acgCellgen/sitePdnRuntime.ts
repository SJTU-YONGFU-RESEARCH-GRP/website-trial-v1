import fs from 'node:fs/promises';
import {constants} from 'node:fs';
import path from 'node:path';
import {createHash} from 'node:crypto';
import type {ModuleAdapterV1,StepExecutionContextV1} from '../../../shared/contracts/v1.ts';
import type {Repositories} from '../../app/db/repositories.ts';
import type {CoreStepExecutionContextV1} from '../../app/process/coreContext.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import type {SitePdnRef} from './sitePdnChild.ts';
import {canonical} from './pairedReports.ts';

export type SitePdnRuntimeConfig={wrapper:SitePdnRef;openroad:SitePdnRef;klayout:SitePdnRef;timeoutSeconds:number;fixtureSource:SitePdnRef;measurementSource:SitePdnRef;fixtureClosure:SitePdnRef[];measurementClosure:SitePdnRef[];configRef?:SitePdnRef};
const digest=(x:string|Buffer)=>createHash('sha256').update(x).digest('hex');
async function verifiedExecutable(ref:SitePdnRef):Promise<void>{
 if(!ref || typeof ref.path!=='string' || !path.isAbsolute(ref.path) || await fs.realpath(ref.path)!==ref.path || !/^[a-f0-9]{64}$/.test(ref.sha256))throw Error('Invalid SITE/PG executable reference');
 const fd=await fs.open(ref.path,constants.O_RDONLY|constants.O_NOFOLLOW);try{const a=await fd.stat();if(!a.isFile()||a.size<1||a.size>512*1024*1024)throw Error('Invalid SITE/PG executable size');const h=createHash('sha256'),buffer=Buffer.alloc(1024*1024);let offset=0;for(;;){const n=(await fd.read(buffer,0,buffer.length,offset)).bytesRead;if(!n)break;h.update(buffer.subarray(0,n));offset+=n;if(offset>a.size)throw Error('SITE/PG executable changed');}const b=await fd.stat();if(offset!==a.size||a.ino!==b.ino||a.dev!==b.dev||a.size!==b.size||a.mtimeMs!==b.mtimeMs||a.ctimeMs!==b.ctimeMs||h.digest('hex')!==ref.sha256)throw Error('SITE/PG executable changed');}finally{await fd.close();}
}
type Binding={owner_id:string;kind:'fixture'|'measurement';request_json:string;request_sha256:string;claim_token:string;claim_fence:string;status:string;current_token:string;current_fence:string;generation:string};
function active(repos:Repositories,owner:string,job:string):Binding {
 const b=repos.database.sqlite.prepare("SELECT c.*,q.status,q.claim_token current_token,q.claim_fence current_fence,g.token generation FROM acg_qualification_site_pdn_children c JOIN acg_candidate_qualification q ON q.id=c.qualification_id AND q.owner_id=c.owner_id JOIN worker_fence_generation g ON g.id=1 WHERE c.job_id=?").get(job) as Binding|undefined;
 const u=repos.users.get(owner);
 if(!b||b.owner_id!==owner||b.status!=='checking'||b.claim_token!==b.current_token||b.claim_fence!==b.current_fence||b.claim_fence!==b.generation||!u?.enabled||u.deletedAt||!u.allowedModules.includes('acg')||!u.allowedModules.includes('dtco'))throw Error('Site/PDN qualification claim changed');
 if(digest(b.request_json)!==b.request_sha256)throw Error('Site/PDN request binding changed');
 return b;
}
/** Internal worker adapter: no public route may supply its request or authority. */
export function createSitePdnAdapter(repos:Repositories,config:SitePdnRuntimeConfig):ModuleAdapterV1 {
 async function check(owner:string,job:string) {
  const b=active(repos,owner,job),q=JSON.parse(b.request_json) as {schemaVersion:string;phase:string;output:string;source:SitePdnRef;closure:SitePdnRef[]};
  if(q.schemaVersion!=='acg.site-pdn-managed-step.v1'||q.phase!==b.kind||canonical(q.source)!==canonical(b.kind==='fixture'?config.fixtureSource:config.measurementSource)||canonical(q.closure)!==canonical(b.kind==='fixture'?config.fixtureClosure:config.measurementClosure))throw Error('Site/PDN phase or fixed producer source differs');
  const j=repos.jobs.get(job);if(!j||j.ownerId!==owner||j.moduleId!=='acg-site-pdn')throw Error('Site/PDN job differs');
  if(config.configRef)await verifiedFile(config.configRef,1024*1024);await verifiedFile(config.wrapper,4*1024*1024);await verifiedExecutable(b.kind==='fixture'?config.openroad:config.klayout);
  if(active(repos,owner,job).request_sha256!==b.request_sha256)throw Error('Site/PDN binding changed');
  return {b,q};
 }
 const validate:ModuleAdapterV1['validateDraft']=async ctx=>{try{const {b}=await check(ctx.job.ownerId,ctx.job.id);const f=ctx.files.find(x=>x.relativePath==='site-pdn-request.json');if(ctx.files.length!==1||!f||f.sha256!==b.request_sha256)throw Error('Frozen SITE/PG request differs');return {valid:true,errors:[],warnings:[]};}catch(e){return {valid:false,warnings:[],errors:[{type:'validation',code:'SITE_PDN_INVALID',message:e instanceof Error?e.message:'Invalid SITE/PG request',stepId:null,retryable:false,details:null}]};}};
 async function read(ctx:StepExecutionContextV1){const {b,q}=await check(ctx.job.ownerId,ctx.job.id);const expected=path.join(ctx.workspacePath,'output','site-pdn');if(q.output!==expected)throw Error('SITE/PG output escapes owning workspace');const input=await fs.readFile(path.join(ctx.workspacePath,'input','site-pdn-request.json'));if(digest(input)!==b.request_sha256)throw Error('SITE/PG request changed');return {b,q};}
 async function parse(ctx:StepExecutionContextV1){const {b}=await read(ctx),file=path.join(ctx.workspacePath,'output','site-pdn',b.kind==='fixture'?'report.json':'measurement.json');const st=await fs.lstat(file);if(!st.isFile()||st.isSymbolicLink()||st.size<1||st.size>32*1024*1024)throw Error('Invalid SITE/PG output');const raw=await fs.readFile(file),out=JSON.parse(raw.toString('utf8')) as {schemaVersion?:string;status?:string};if(b.kind==='fixture'?out.schemaVersion!=='acg.common-site-pdn.v1':out.schemaVersion!=='acg.site-pdn-selected-measurement.v1'||out.status!=='PRE_RUN_RAIL_SITE_GEOMETRY_MEASURED')throw Error('SITE/PG producer output differs');await check(ctx.job.ownerId,ctx.job.id);return b;}
 return {moduleId:'acg-site-pdn',async capabilities(){return [];},validateDraft:validate,
  async buildPlan(ctx){const v=await validate(ctx);if(!v.valid)throw Error(v.errors[0]!.message);const {b}=await check(ctx.job.ownerId,ctx.job.id),ref=b.kind==='fixture'?config.openroad:config.klayout,tool=ctx.job.toolConfigurations.find(t=>t.toolId===(b.kind==='fixture'?'acg-site-openroad':'acg-site-klayout')&&t.enabled&&t.executablePath===ref.path);if(!tool||tool.interpreterPath||tool.entryPoint||tool.environmentNames.length||!Number.isSafeInteger(config.timeoutSeconds)||config.timeoutSeconds<1||config.timeoutSeconds>7200||tool.timeoutSeconds<config.timeoutSeconds)throw Error('SITE/PG tool or bounded timeout unavailable');const root=path.resolve(ctx.storageRoot,ctx.job.workspaceRelativePath),request=path.join(root,'input','site-pdn-request.json');const argv=b.kind==='fixture'?['-no_init','-exit','-threads','1','-python',config.wrapper.path,'--request',request,'--request-sha256',b.request_sha256]:['-b','-r',config.wrapper.path,'-rd',`request=${request}`,'-rd',`request_sha256=${b.request_sha256}`];return {schemaVersion:'eda.job-plan.v1',capabilityVersion:'acg.site-pdn-managed.v1',sweep:null,warnings:['Observed R0 representatives only.'],steps:[{id:b.kind,name:'Measure SITE/PG '+b.kind,description:'Run candidate-bound geometry producer',required:true,weight:1,inputRoles:['site-pdn-request'],outputRoles:['site-pdn-'+b.kind],process:{toolConfigurationId:tool.id,executableDisplay:tool.executablePath!,argv,cwdRelative:'.',environmentNames:[],timeoutSeconds:config.timeoutSeconds,expectedOutputs:[`output/site-pdn/${b.kind==='fixture'?'report.json':'measurement.json'}`]}}]};},
  async executeStep(ctx){const {b}=await read(ctx),tool=(ctx as CoreStepExecutionContextV1).runtimeToolConfigurations.find(t=>t.toolId===(b.kind==='fixture'?'acg-site-openroad':'acg-site-klayout'));if(!tool||tool.executablePath!==(b.kind==='fixture'?config.openroad.path:config.klayout.path))throw Error('SITE/PG runtime tool changed');const result=await (ctx as CoreStepExecutionContextV1).runPlannedProcess();if(result.exitCode!==0||result.signal||result.timedOut||result.outputLimitExceeded)throw Error('SITE/PG producer failed');await check(ctx.job.ownerId,ctx.job.id);return {exitCode:0,outputs:{}};},
  async parseResult(ctx){const b=await parse(ctx);return {title:'SITE/PG '+b.kind,summary:{},data:{scope:'R0 observed representatives'},artifactRoles:['site-pdn-'+b.kind],parserId:'acg-site-pdn',parserVersion:'1'};},async publishResult(){},
  async collectArtifacts(ctx){const b=await parse(ctx);return [{role:'site-pdn-'+b.kind,relativePath:`output/site-pdn/${b.kind==='fixture'?'report.json':'measurement.json'}`,mediaType:'application/json',required:true,publish:false}];}
 };
}
