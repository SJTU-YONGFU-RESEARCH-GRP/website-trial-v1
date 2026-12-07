import { describe, expect, it } from "vitest";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { createHash } from "node:crypto";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories, RESULT_TABLES } from "../../server/app/db/repositories.ts";
import { ScanRepository } from "../../server/modules/dtco/scanRepository.ts";
import { verifyScanAcceptance, verifyStageSdc, verifyStageRouterDrc, classifyScanFailureGate } from "../../server/modules/dtco/scanAcceptance.ts";
import { StorageService } from "../../server/app/storage/storage.ts";

// Synthetic graph and evidence exercise the verifier; they are not an M0 acceptance report.
const lock={version:1,source:{ref:"synthetic",hash:"a".repeat(64)},bounds:{widthUm:{min:.42,max:5},lengthUm:{min:.42,max:3}},defaultAxes:{widthsUm:Array.from({length:11},(_,i)=>(i+1)*.42),lengthsUm:Array.from({length:5},(_,i)=>(i+1)*.42)},normalizedClockPeriodNs:10,variables:[{name:"W_nmos",parameterSource:"geometry"},{name:"L_nmos",parameterSource:"geometry"}]};
describe("scan acceptance",()=>{
 it("rejects incorrect graph edges and every tampered reference, including repeated artifact ids",async()=>{
  const root=await mkdtemp(path.join(tmpdir(),"scan-acceptance-")); const db=new EdaDatabase(":memory:");
  try {
   db.migrate(); const repos=makeRepositories(db), owner=repos.users.create({username:"owner",password:"valid test password"}).id;
   const scans=new ScanRepository(db), id=scans.reserve(owner,"test",lock,{seeds:[1,2,3]},{model:"b".repeat(64)}).id;
   const storage=new StorageService(root); await storage.initialize();
   let report=await verifyScanAcceptance(repos,storage,id,owner,"/missing/manifest");
   const check=(name:string)=>report.checks.find(c=>c.name===name)!;
   expect(check("shared-stage-graph").passed).toBe(true); expect(check("rank-correlation").passed).toBe(false); expect(check("locked-sdc").passed).toBe(false); expect(report.passed).toBe(false);
   const stages=scans.stages(id), s1=stages.find(s=>s.kind==="S1")!, s2=stages.find(s=>s.kind==="S2")!, other=stages.find(s=>s.kind==="S1" && s.pointIndex===1)!;
   db.sqlite.prepare("UPDATE dtco_scan_dependencies SET prerequisite_id=? WHERE stage_id=?").run(other.id,s2.id);
   report=await verifyScanAcceptance(repos,storage,id,owner,"/missing/manifest"); expect(check("shared-stage-graph").passed).toBe(false);
   const manifest={schemaVersion:'eda.input-manifest.v1' as const,files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:new Date().toISOString()};
   const job=repos.jobs.createDraft(owner,"spice-iv-scan",'run','scan',manifest), result="synthetic-result", artifact="synthetic-artifact", at=new Date().toISOString(), bytes=Buffer.from("fixture"), hash=createHash('sha256').update(bytes).digest('hex');
   await writeFile(path.join(root,"sample.png"),bytes);
   db.sqlite.prepare("UPDATE jobs SET status='succeeded',result_id=? WHERE id=?").run(result,job.id);
   db.sqlite.prepare('INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)').run(artifact,job.id,result,owner,'spice-iv-scan',null,'output','sample.png','image/png',bytes.length,hash,'private',at);
   db.sqlite.prepare(`INSERT INTO ${RESULT_TABLES['spice-iv-scan']} VALUES(?,?,?,?,?,?,?)`).run(result,owner,'private',JSON.stringify({provenance:{origin:'computed',jobId:job.id},artifactIds:[artifact],data:{}}),at,at,null);
   const ref={artifactId:artifact,sourceJobId:job.id,resultId:result,relativePath:'sample.png',sha256:hash,sizeBytes:bytes.length};
   db.sqlite.prepare("UPDATE dtco_scan_stages SET status='succeeded',job_id=?,artifacts_json=? WHERE id=?").run(job.id,JSON.stringify([ref,{...ref,sha256:'d'.repeat(64)}]),s1.id);
   report=await verifyScanAcceptance(repos,storage,id,owner,"/missing/manifest");
   expect(report.artifactFailures).toContain(`${s1.id}: artifact verification failed`);
   await writeFile(path.join(root,"sample.png"),Buffer.from("changed"));
   report=await verifyScanAcceptance(repos,storage,id,owner,"/missing/manifest");
   expect(report.artifactFailures.filter(x=>x===`${s1.id}: artifact verification failed`)).toHaveLength(2);
  } finally {db.close(); await rm(root,{recursive:true,force:true});}
 });
 it("requires retained SDC bytes and matching make-resolved provenance",async()=>{
  const root=await mkdtemp(path.join(tmpdir(),"scan-sdc-")); const db=new EdaDatabase(":memory:");
  try {
   db.migrate(); const repos=makeRepositories(db), owner=repos.users.create({username:"owner",password:"valid test password"}).id;
   const scans=new ScanRepository(db), id=scans.reserve(owner,"sdc",lock,{seeds:[1,2,3]},{model:"b".repeat(64)}).id;
   const storage=new StorageService(root); await storage.initialize();
   const stage=scans.stages(id).find(s=>s.kind==="S4")!, input={schemaVersion:"eda.input-manifest.v1" as const,files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:new Date().toISOString()};
   const job=repos.jobs.createDraft(owner,"ibex-flow","run","scan",input), result="result-sdc", at=new Date().toISOString();
   db.sqlite.prepare("UPDATE jobs SET status='succeeded',result_id=? WHERE id=?").run(result,job.id);
   const rendered="create_clock -period 10 [get_ports clk]\n", hash=createHash("sha256").update(rendered).digest("hex");
   const drc=Buffer.from(JSON.stringify({detailedroute__route__drc_errors:0})), drcHash=createHash("sha256").update(drc).digest("hex");
   const evidence={schemaVersion:"dtco.ibex.provenance.v1",renderedSDCsha256:hash,normalizedClockPeriodNs:10,routerDrc:{count:0},resolvedConfig:{SDC_FILE:["/test/work/scan-rendered.sdc"]},artifacts:{sdc:{path:"/test/output/ibex/artifacts/rendered.sdc",sha256:hash},"route-drc-metrics":{path:"/test/output/ibex/artifacts/route-drc-metrics.json",sha256:drcHash}}};
   const bytes=[Buffer.from(rendered),Buffer.from(JSON.stringify(evidence)),drc], roles=["sdc","provenance","route-drc-metrics"], refs=[];
   for(let i=0;i<3;i++) {
    const rel=`evidence-${i}`, digest=createHash("sha256").update(bytes[i]).digest("hex"), artifact=`artifact-${i}`;
    await writeFile(path.join(root,rel),bytes[i]);
    db.sqlite.prepare("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)").run(artifact,job.id,result,owner,"ibex-flow",null,roles[i],rel,"text/plain",bytes[i].length,digest,"private",at);
    refs.push({artifactId:artifact,sourceJobId:job.id,resultId:result,relativePath:rel,sha256:digest,sizeBytes:bytes[i].length});
   }
   db.sqlite.prepare(`INSERT INTO ${RESULT_TABLES["ibex-flow"]} VALUES(?,?,?,?,?,?,?)`).run(result,owner,"private",JSON.stringify({provenance:{origin:"computed",jobId:job.id},artifactIds:refs.map(r=>r.artifactId),data:{provenance:evidence,scanMetrics:{routerDrcCount:0}}}),at,at,null);
   db.sqlite.prepare("UPDATE dtco_scan_stages SET status='succeeded',job_id=?,artifacts_json=? WHERE id=?").run(job.id,JSON.stringify(refs),stage.id);
   const saved=scans.stages(id).find(s=>s.id===stage.id)!;
   expect(await verifyStageSdc(repos,storage,owner,saved,rendered,10)).toBe(true);
   expect(await verifyStageRouterDrc(repos,storage,owner,saved)).toBe(true);
   expect(await verifyStageRouterDrc(repos,storage,owner,{...saved,artifacts:saved.artifacts.filter(r=>r.artifactId!==refs[2].artifactId)})).toBe(false);
   await writeFile(path.join(root,"evidence-2"),JSON.stringify({detailedroute__route__drc_errors:1}));
   expect(await verifyStageRouterDrc(repos,storage,owner,saved)).toBe(false);
   await writeFile(path.join(root,"evidence-2"),drc);
   expect(await verifyStageSdc(repos,storage,owner,saved,rendered,11)).toBe(false);
   expect(await verifyStageSdc(repos,storage,owner,saved,rendered+" ",10)).toBe(false);
   const bad={...evidence,resolvedConfig:{SDC_FILE:["/other/work/scan-rendered.sdc"]}};
   db.sqlite.prepare(`UPDATE ${RESULT_TABLES["ibex-flow"]} SET record_json=? WHERE id=?`).run(JSON.stringify({provenance:{origin:"computed",jobId:job.id},artifactIds:refs.map(r=>r.artifactId),data:{provenance:bad}}),result);
   expect(await verifyStageSdc(repos,storage,owner,saved,rendered,10)).toBe(false);
   const badBytes=Buffer.from(JSON.stringify(bad)), badHash=createHash("sha256").update(badBytes).digest("hex");
   await writeFile(path.join(root,"evidence-1"),badBytes);
   db.sqlite.prepare("UPDATE artifacts SET sha256=?,size_bytes=? WHERE id=?").run(badHash,badBytes.length,refs[1].artifactId);
   const badStage={...saved,artifacts:[refs[0],{...refs[1],sha256:badHash,sizeBytes:badBytes.length}]};
   expect(await verifyStageSdc(repos,storage,owner,badStage,rendered,10)).toBe(false);
   expect(await verifyStageSdc(repos,storage,owner,{...saved,artifacts:[refs[0]]},rendered,10)).toBe(false);
   await writeFile(path.join(root,"evidence-0"),"changed");
   expect(await verifyStageSdc(repos,storage,owner,saved,rendered,10)).toBe(false);
  } finally { db.close(); await rm(root,{recursive:true,force:true}); }
 });

});


describe("structured scan failure gate",()=>{
 const owner="owner";
 const make=(code:string,type="tool_exit",kind="S4")=>{
  const error={type,code,message:"fixture",stepId:"step",retryable:false,details:null};
  const job={id:"job",ownerId:owner,moduleId:kind==="S4"?"ibex-flow":"spice-iv-scan",status:"failed",error};
  const stage={id:"stage",kind,status:"failed",jobId:"job",error:{code:"SCAN_JOB_TERMINATED",status:"failed",error}} as any;
  return {stage,job};
 };
 it("fails on actual timeout and nonzero exit, unknown errors, or pending work",()=>{
  for(const code of ["TOOL_TIMEOUT","TOOL_EXIT_NONZERO"]) {
   const {stage,job}=make(code,code==="TOOL_TIMEOUT"?"timeout":"tool_exit");
   const result=classifyScanFailureGate([stage],owner,()=>job);
   expect(result.passed).toBe(false); expect(result.detail).toContain("runtime failures=1");
  }
  const {stage,job}=make("UNKNOWN_TOOL_CODE");
  expect(classifyScanFailureGate([stage],owner,()=>job).detail).toContain("indeterminate=1");
  expect(classifyScanFailureGate([{...stage,status:"pending",jobId:null,error:null}],owner,()=>null).passed).toBe(false);
  expect(classifyScanFailureGate([{...stage,error:{...stage.error,error:{...job.error,code:"DRC_LVS_FAIL"}}}],owner,()=>job).passed).toBe(false);
  expect(classifyScanFailureGate([stage],"different-owner",()=>job).passed).toBe(false);
 });
 it("classifies router DRC separately and does not double count blocked descendants",async()=>{
  const {stage,job}=make("DRC_LVS_FAIL");
  const upstream={id:"other",kind:"S4",status:"failed",jobId:null,error:{code:"SCAN_UPSTREAM_TERMINATED"}} as any;
  const gate=classifyScanFailureGate([stage,upstream],owner,()=>job);
  expect(gate.passed).toBe(true);
  expect(await verifyStageRouterDrc({} as any,{} as any,owner,stage)).toBe(false);
  expect(gate.detail).toContain("runtime failures=0, router DRC rejections=1, cancelled/upstream=1, indeterminate=0");
  const fakeSuccess={...stage,status:"succeeded",error:null};
  expect(classifyScanFailureGate([fakeSuccess],owner,()=>job).passed).toBe(false);
 });
});
