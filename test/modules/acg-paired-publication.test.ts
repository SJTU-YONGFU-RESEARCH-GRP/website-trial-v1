import {describe,it,expect,vi} from 'vitest';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import os from 'node:os';import path from 'node:path';
import {publishPairedComparison} from '../../server/modules/acgCellgen/pairedComparisonPublication';
import {readPairedRun} from '../../server/modules/acgCellgen/pairedReadModel';
vi.mock('../../server/modules/acgCellgen/pairedReadModel',()=>({readPairedRun:vi.fn()}));
// In-memory journal seam and synthetic verified read-model fixture: no native run claim.
function fixture(root:string){
 const hash=(n:number)=>n.toString(16).padStart(64,'0'),f=(n:number)=>({path:'/private/'+n,sha256:hash(n)});
 const plan={common:Object.fromEntries(['activity','flow','gds','masterList','rtl','sdc','technology','toolchain'].map((k,i)=>[k,f(i+1)])),branches:{reference:{lef:f(11),liberty:f(12)},treatment:{lef:f(21),liberty:f(22)}}};
 const run={id:'run',owner_id:'owner',status:'succeeded',cancel_requested:0,plan_json:JSON.stringify(plan),plan_sha256:hash(99)};
 const rows=['reference','treatment'].map(kind=>({id:kind,kind,job_id:'job-'+kind,artifacts_json:'[]'}));
 const jobs=rows.map(r=>({id:r.job_id,ownerId:'owner',moduleId:'acg-paired-ibex',status:'succeeded',resultId:'result-'+r.kind}));
 let result:any={id:'result-treatment',artifactIds:[]};const inserted:any[]=[];let enabled=true;
 const view:any={id:'run',branches:rows.map(r=>({kind:r.kind,status:'succeeded',result:{metrics:{powerW:.1},timing:{},provenance:{planSha256:hash(99),libertySha256:(plan.branches as any)[r.kind].liberty.sha256,lefSha256:(plan.branches as any)[r.kind].lef.sha256,commonGdsSha256:plan.common.gds.sha256,sdcSha256:plan.common.sdc.sha256},artifacts:[{id:'lock-'+r.kind,role:'shared-lock',sha256:hash(50),sizeBytes:3}]}}))};
 const repos:any={users:{get:()=>({enabled,deletedAt:null,allowedModules:['acg','dtco']})},jobs:{get:(id:string)=>jobs.find(j=>j.id===id)},results:{get:()=>result},artifacts:{insert:(a:any)=>inserted.push(a)},database:{transaction:(fn:any)=>fn(),sqlite:{prepare:(sql:string)=>({get:()=>run,all:()=>rows,run:(json:string)=>{if(sql.includes('record_json'))result=JSON.parse(json);}})}}};
 const storage:any={safeDestination:async(relative:string)=>path.join(root,path.basename(relative))};
 vi.mocked(readPairedRun).mockImplementation(async()=>view);
 return {repos,storage,view,run,inserted,revoke:()=>{enabled=false;},result:()=>result};
}
describe('completion-only paired report publication',()=>{
 it('registers a private report bound to both jobs, updates the result and is idempotent after projection',async()=>{const dir=await mkdtemp(path.join(os.tmpdir(),'pair-report-'));try{const x=fixture(dir);await publishPairedComparison(x.repos,x.storage,'owner','run',()=>true);expect(x.inserted).toHaveLength(1);const a=x.inserted[0];expect(a).toMatchObject({ownerId:'owner',jobId:'job-treatment',resultId:'result-treatment',visibility:'private',role:'comparative-ppa'});const body=JSON.parse(await readFile(path.join(dir,path.basename(a.relativePath)),'utf8'));expect(body.branches.map((b:any)=>b.jobId)).toEqual(['job-reference','job-treatment']);expect(x.result().artifactIds).toContain(a.id);x.view.branches[1].result.artifacts.push(a);await publishPairedComparison(x.repos,x.storage,'owner','run',()=>true);expect(x.inserted).toHaveLength(1);}finally{await rm(dir,{recursive:true,force:true});}});
 it('does not invent reports for legacy/missing-lock results, incomplete pairs or revoked owners',async()=>{const dir=await mkdtemp(path.join(os.tmpdir(),'pair-report-'));try{const x=fixture(dir);x.view.branches[0].result.artifacts=[];await publishPairedComparison(x.repos,x.storage,'owner','run',()=>true);expect(x.inserted).toHaveLength(0);x.view.branches[0].result=null;await publishPairedComparison(x.repos,x.storage,'owner','run',()=>true);expect(x.inserted).toHaveLength(0);x.revoke();await publishPairedComparison(x.repos,x.storage,'owner','run',()=>true);expect(x.inserted).toHaveLength(0);}finally{await rm(dir,{recursive:true,force:true});}});
 it('rechecks the owner fence after asynchronous storage preparation',async()=>{const dir=await mkdtemp(path.join(os.tmpdir(),'pair-report-'));try{const x=fixture(dir);const resolve=x.storage.safeDestination;x.storage.safeDestination=async(r:string)=>{x.revoke();return resolve(r);};await publishPairedComparison(x.repos,x.storage,'owner','run',()=>true);expect(x.inserted).toHaveLength(0);}finally{await rm(dir,{recursive:true,force:true});}});
});
