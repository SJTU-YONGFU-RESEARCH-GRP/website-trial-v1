import {describe,it,expect} from 'vitest';
import {mkdtemp,writeFile,rm} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import path from 'node:path';
import os from 'node:os';
import {pairedLock} from '../../server/modules/acgCellgen/pairedReports.ts';
import {readPairedRun} from '../../server/modules/acgCellgen/pairedReadModel.ts';
const hash=(x:string|Buffer)=>createHash('sha256').update(x).digest('hex');
describe('paired read projection',()=>{
 it('returns only owner-bound verified evidence and retains partial failures',async()=>{
  const dir=await mkdtemp(path.join(os.tmpdir(),'pair-read-'));try{
   const file={path:'/private',sha256:'a'.repeat(64)},plan={common:{gds:file,sdc:file},branches:{reference:{liberty:file,lef:file},treatment:{liberty:file,lef:file}}};
   const metrics={wnsNs:0,tnsNs:0,powerW:.1,areaUm2:1,irDropV:0,minimumClockPeriodNs:11.52,maxFrequencyMHz:86.81,routerDrcCount:0,privateField:'/private'};
   const records:Record<string,{role:string;id:string;jobId:string;resultId:string;ownerId:string;relativePath:string;sha256:string;sizeBytes:number}>={};
   async function add(role:string,bytes:string){const b=Buffer.from(bytes),name=path.join(dir,role);await writeFile(name,b);records[role]={role,id:role,jobId:'job',resultId:'result',ownerId:'owner',relativePath:name,sha256:hash(b),sizeBytes:b.length};}
   await add('gds','GDS');await add('def','DEF');await add('spef','SPEF');await add('sta','finish report_clock_min_period\n---\ncore_clk period_min = 11.52 fmax = 86.81\n===\n');await add('route-drc-metrics',JSON.stringify({detailedroute__route__drc_errors:0}));
   const evidence={schemaVersion:'acg.paired-ibex.provenance.v1',planSha256:'b'.repeat(64),branch:'reference',selectedLibertySha256:file.sha256,selectedLefSha256:file.sha256,commonGdsSha256:file.sha256,renderedSDCsha256:file.sha256,artifacts:Object.fromEntries(Object.values(records).map(a=>[a.role,{sha256:a.sha256}]))};await add('provenance',JSON.stringify(evidence));
   const refs=Object.values(records).map(a=>({artifactId:a.id,sourceJobId:'job',resultId:'result',relativePath:a.relativePath,sha256:a.sha256,sizeBytes:a.sizeBytes}));
   const run={id:'run',status:'failed',created_at:'now',finished_at:'later',plan_json:JSON.stringify(plan),plan_sha256:'b'.repeat(64)};
   const branches=[{kind:'reference',status:'succeeded',job_id:'job',artifacts_json:JSON.stringify(refs)},{kind:'treatment',status:'failed',error_json:JSON.stringify({code:'TOOL_CRASH',message:'/private'})}];
   const result={provenance:{origin:'computed',jobId:'job',parserId:'acg-paired-ibex',parserVersion:'2'},artifactIds:Object.values(records).map(a=>a.id),data:{metrics}};
   const repos={database:{sqlite:{prepare:(q:string)=>q.includes('sqlite_master')?{get:()=>undefined}:q.includes('runs')?{get:(_id:string,owner:string)=>owner==='owner'?run:undefined}:{all:()=>branches}}},jobs:{get:()=>({id:'job',ownerId:'owner',moduleId:'acg-paired-ibex',status:'succeeded',resultId:'result'})},results:{get:()=>result},artifacts:{get:(id:string)=>records[id]}} as never;
   const storage={resolveExisting:async(p:string)=>p} as never;
   const view=await readPairedRun(repos,storage,'owner','run');expect(view?.branches[0].result?.metrics).toMatchObject({minimumClockPeriodNs:11.52,fmaxMHz:86.81});expect(view?.branches[1]).toMatchObject({status:'failed',errorCode:'TOOL_CRASH',result:null});expect(JSON.stringify(view)).not.toContain('/private');
   expect(await readPairedRun(repos,storage,'other','run')).toBeNull();
   records.gds.jobId='foreign-job';expect((await readPairedRun(repos,storage,'owner','run'))?.branches[0]).toMatchObject({errorCode:'PAIRED_EVIDENCE_UNAVAILABLE',result:null});records.gds.jobId='job';
   result.provenance.parserVersion='1';expect((await readPairedRun(repos,storage,'owner','run'))?.branches[0].result).toBeNull();result.provenance.parserVersion='2';
   metrics.areaUm2=-1;expect((await readPairedRun(repos,storage,'owner','run'))?.branches[0].result).toBeNull();metrics.areaUm2=1;
   let changed=false;const racingStorage={resolveExisting:async(p:string)=>{if(!changed){changed=true;records.gds.jobId='foreign-job';}return p;}} as never;
   expect((await readPairedRun(repos,racingStorage,'owner','run'))?.branches[0].result).toBeNull();records.gds.jobId='job';
   // Mutation while the later branch reads must invalidate the already-read reference.
   const second: typeof records={};
   for(const [role,record] of Object.entries(records)){
    const id=`second-${role}`, relativePath=path.join(dir,id);
    const bytes=role==='provenance'?Buffer.from(JSON.stringify({...evidence,branch:'treatment'})):await (await import('node:fs/promises')).readFile(record.relativePath);
    await writeFile(relativePath,bytes);second[id]={...record,id,jobId:'job2',resultId:'result2',relativePath,sha256:hash(bytes),sizeBytes:bytes.length};
   }
   const secondRefs=Object.values(second).map(a=>({artifactId:a.id,sourceJobId:'job2',resultId:'result2',relativePath:a.relativePath,sha256:a.sha256,sizeBytes:a.sizeBytes}));
   const secondResult={...result,provenance:{...result.provenance,jobId:'job2'},artifactIds:Object.keys(second)};
   const twoRows=[branches[0],{kind:'treatment',status:'succeeded',job_id:'job2',artifacts_json:JSON.stringify(secondRefs)}];
   const bothRepos={database:{sqlite:{prepare:(q:string)=>q.includes('sqlite_master')?{get:()=>undefined}:q.includes('runs')?{get:()=>run}:{all:()=>twoRows}}},jobs:{get:(id:string)=>({id,ownerId:'owner',moduleId:'acg-paired-ibex',status:'succeeded',resultId:id==='job'?'result':'result2'})},results:{get:(_m:string,id:string)=>id==='result'?result:secondResult},artifacts:{get:(id:string)=>records[id]??second[id]}} as never;
   const laterRace={resolveExisting:async(p:string)=>{if(p===second['second-sta'].relativePath)records.gds.jobId='foreign-job';return p;}} as never;
   const raced=await readPairedRun(bothRepos,laterRace,'owner','run');
   expect(raced?.branches[0]).toMatchObject({result:null,errorCode:'PAIRED_EVIDENCE_UNAVAILABLE'});
   expect(raced?.branches[1].result).not.toBeNull();records.gds.jobId='job';
   // Same-size byte tampering cannot retain successful metrics or authorize publication.
   for (const role of ['gds','def','spef']) {
    const original=Buffer.from(role.toUpperCase());
    await writeFile(records[role].relativePath,Buffer.alloc(original.length,120));
    expect((await readPairedRun(repos,storage,'owner','run'))?.branches[0]).toMatchObject({result:null,errorCode:'PAIRED_EVIDENCE_UNAVAILABLE'});
    await writeFile(records[role].relativePath,original);
   }
   // A source changed during later branch JSON verification is checked at the final read boundary.
   const lateByteRace={resolveExisting:async(p:string)=>{if(p===second['second-sta'].relativePath)await writeFile(records.gds.relativePath,'BAD');return p;}} as never;
   expect((await readPairedRun(bothRepos,lateByteRace,'owner','run'))?.branches[0].result).toBeNull();
   await writeFile(records.gds.relativePath,'GDS');
   // No await follows the final metadata fence: later physical IO cannot hide a run/result change.
   const lateResultRace={resolveExisting:async(p:string)=>{if(p===second['second-spef'].relativePath)metrics.areaUm2=2;return p;}} as never;
   expect((await readPairedRun(bothRepos,lateResultRace,'owner','run'))?.branches[0].result).toBeNull();metrics.areaUm2=1;
   const lateRunRace={resolveExisting:async(p:string)=>{if(p===second['second-spef'].relativePath)run.status='cancelled';return p;}} as never;
   expect(await readPairedRun(bothRepos,lateRunRace,'owner','run')).toBeNull();run.status='failed';
   // Additive report projection is hash-bound and never writes a report on GET.
   Object.assign(plan.common,Object.fromEntries(['activity','flow','masterList','rtl','technology','toolchain'].map(k=>[k,file])));run.plan_json=JSON.stringify(plan);
   await add('shared-lock',JSON.stringify(pairedLock(plan as never,'b'.repeat(64))));
   refs.push({artifactId:'shared-lock',sourceJobId:'job',resultId:'result',relativePath:records['shared-lock'].relativePath,sha256:records['shared-lock'].sha256,sizeBytes:records['shared-lock'].sizeBytes});result.artifactIds.push('shared-lock');branches[0].artifacts_json=JSON.stringify(refs);
   const locked=await readPairedRun(repos,storage,'owner','run');expect(locked?.branches[0].result?.sharedLock?.commonSha256).toMatch(/^[a-f0-9]{64}$/);expect(locked?.branches[0].result?.artifacts.some(a=>a.role==='comparative-ppa')).toBe(false);
   await writeFile(records['shared-lock'].relativePath,'changed-lock');expect((await readPairedRun(repos,storage,'owner','run'))?.branches[0].result).toBeNull();
   await writeFile(records.sta.relativePath,'tampered');expect((await readPairedRun(repos,storage,'owner','run'))?.branches[0].result).toBeNull();
  }finally{await rm(dir,{recursive:true,force:true});}
 });
});
