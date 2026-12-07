import {createHash,randomUUID} from 'node:crypto';
import fs from 'node:fs/promises';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {AcgPairedIbexPlan} from '../../../shared/contracts/acgPairedIbex.ts';
import {readPairedRun} from './pairedReadModel.ts';
import {canonical,pairedComparison} from './pairedReports.ts';
import {boundedPairedOutput} from './pairedNativeRuntime.ts';
/** Completion/recovery path only. Never called by GET. No new result or metric is invented. */
export async function publishPairedComparison(repos:Repositories,storage:StorageService,owner:string,id:string,ownsFence:()=>boolean){
 const authorized=()=>{const u=repos.users.get(owner);return ownsFence()&&!!u?.enabled&&!u.deletedAt&&u.allowedModules.includes('acg')&&u.allowedModules.includes('dtco');};
 if(!authorized())return;
 const run=repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_runs WHERE id=? AND owner_id=?').get(id,owner) as Record<string,unknown>|undefined;
 if(!run||run.status!=='succeeded'||run.cancel_requested)return;
 const rows=repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_branches WHERE run_id=? ORDER BY kind').all(id) as Record<string,unknown>[];
 const view=await readPairedRun(repos,storage,owner,id);if(!view||view.branches.length!==2||view.branches.some(b=>b.status!=='succeeded'||!b.result))return;
 if(view.branches.some(b=>b.result!.artifacts.some(a=>a.role==='comparative-ppa')))return;
 // Legacy pairs without a native-job shared-lock keep their genuine metrics, without a report.
 if(view.branches.some(b=>!b.result!.artifacts.some(a=>a.role==='shared-lock')))return;
 const treatment=rows.find(r=>r.kind==='treatment'),job=treatment&&repos.jobs.get(String(treatment.job_id));
 if(!job?.resultId||job.ownerId!==owner||job.moduleId!=='acg-paired-ibex'||job.status!=='succeeded')return;
 const result=repos.results.get(job.moduleId,job.resultId,owner,false);if(!result)return;
 const payload=pairedComparison(id,JSON.parse(String(run.plan_json)) as AcgPairedIbexPlan,String(run.plan_sha256),view.branches.map(b=>{const row=rows.find(r=>r.kind===b.kind),j=row&&repos.jobs.get(String(row.job_id));if(!j?.resultId)throw Error('Missing paired source');return {kind:b.kind,jobId:j.id,resultId:j.resultId,result:b.result!};}));
 const bytes=Buffer.from(canonical(payload)+'\n'),sha256=createHash('sha256').update(bytes).digest('hex'),relativePath=`jobs/${job.id}/artifacts/paired-comparison-${sha256}.json`,file=await storage.safeDestination(relativePath);
 try{await fs.writeFile(file,bytes,{flag:'wx',mode:0o600});}catch(e){if((e as NodeJS.ErrnoException).code!=='EEXIST')throw e;if(!(await boundedPairedOutput(file)).equals(bytes))throw Error('Paired report file changed');}
 const again=await readPairedRun(repos,storage,owner,id);if(!authorized()||canonical(again)!==canonical(view))return;
 const artifact={id:randomUUID(),jobId:job.id,resultId:job.resultId,ownerId:owner,moduleId:'acg-paired-ibex' as const,stepId:null,role:'comparative-ppa',relativePath,mediaType:'application/json',sizeBytes:bytes.length,sha256,visibility:'private' as const,createdAt:new Date().toISOString()};
 repos.database.transaction(()=>{if(!authorized()||JSON.stringify(repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_runs WHERE id=? AND owner_id=?').get(id,owner))!==JSON.stringify(run)||JSON.stringify(repos.database.sqlite.prepare('SELECT * FROM acg_paired_ibex_branches WHERE run_id=? ORDER BY kind').all(id))!==JSON.stringify(rows)||JSON.stringify(repos.results.get(job.moduleId,job.resultId!,owner,false))!==JSON.stringify(result))return;
 repos.artifacts.insert(artifact);const updated={...result,artifactIds:[...result.artifactIds,artifact.id]};repos.database.sqlite.prepare('UPDATE acg_paired_ibex_results SET record_json=? WHERE id=? AND owner_id=?').run(JSON.stringify(updated),job.resultId,owner);
 const refs=JSON.parse(String(treatment!.artifacts_json));refs.push({sourceJobId:job.id,resultId:job.resultId,artifactId:artifact.id,relativePath,sha256,sizeBytes:bytes.length});repos.database.sqlite.prepare('UPDATE acg_paired_ibex_branches SET artifacts_json=? WHERE id=? AND run_id=?').run(JSON.stringify(refs),String(treatment!.id),id);});
}
