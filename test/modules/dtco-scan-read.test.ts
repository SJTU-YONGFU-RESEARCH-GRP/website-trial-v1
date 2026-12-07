import { describe, expect, it } from "vitest";
import { EdaDatabase } from "../../server/app/db/database.ts";
import { makeRepositories, RESULT_TABLES } from "../../server/app/db/repositories.ts";
import { ScanRepository, scanModuleFor, type ScanStage } from "../../server/modules/dtco/scanRepository.ts";
import { buildScanReadModel } from "../../server/modules/dtco/scanReadModel.ts";

const lock={version:1,source:{ref:"/secret/source.json",hash:"a".repeat(64)},bounds:{widthUm:{min:.42,max:5},lengthUm:{min:.42,max:3}},defaultAxes:{widthsUm:Array.from({length:11},(_,i)=>(i+1)*.42),lengthsUm:Array.from({length:5},(_,i)=>(i+1)*.42)},normalizedClockPeriodNs:10,variables:[{name:"W_nmos",parameterSource:"geometry"},{name:"L_nmos",parameterSource:"geometry"}]};
const policy={schemaVersion:"dtco.scan.score-policy.v1",l1Formula:"idrive-a-per-cgg-f-v1",l1Unit:"A/F",l3Formula:"wns-ns-v1",l3Unit:"ns",direction:"higher-is-better",sha256:"d".repeat(64)};
const calibrated={schemaVersion:"dtco.scan.score-policy.v2",l1Formula:"calibrated-cell-delay-wns-v1",l1Unit:"ns",l3Formula:"wns-ns-v1",l3Unit:"ns",direction:"higher-is-better",sha256:"1".repeat(64),baselineAssetSha256:"2".repeat(64),referenceAssetSha256:"3".repeat(64),characterizationIdentitySha256:"4".repeat(64),baselineWorstPathNs:100,referenceWorstCellDelayNs:1,clockPeriodNs:110};
function setup() {
 const db=new EdaDatabase(":memory:"); db.migrate(); const repositories=makeRepositories(db);
 const owner=repositories.users.create({username:"owner",password:"valid test password"}).id;
 const other=repositories.users.create({username:"other",password:"valid test password"}).id;
 const scans=new ScanRepository(db), batch=scans.reserve(owner,'read-1',lock,{seeds:[1,2,3]},{model:'b'.repeat(64),executionManifest:'e'.repeat(64),'asset:1:other':policy.sha256,'asset:2:teaching-cells':'f'.repeat(64),'asset:3:other':calibrated.sha256,'asset:4:other':calibrated.baselineAssetSha256,'asset:5:other':calibrated.referenceAssetSha256});
 return {db,repositories,owner,other,scans,id:batch.id};
}
function evidence(ctx:ReturnType<typeof setup>, stage:ScanStage, suffix:string, metrics:unknown, mediaType='image/png', provenance?:unknown) {
 const {db,repositories,owner}=ctx, moduleId=scanModuleFor[stage.kind];
 const manifest={schemaVersion:'eda.input-manifest.v1' as const,files:[],fileCount:0,totalBytes:0,rootHint:null,createdAt:new Date().toISOString()};
 const job=repositories.jobs.createDraft(owner,moduleId,'run','scan',manifest);
 const result=`result-${suffix}`, artifact=`artifact-${suffix}`, hash='c'.repeat(64), at='2026-01-01T00:00:00.000Z', relative=`secret/${suffix}`;
 db.sqlite.prepare("UPDATE jobs SET status='succeeded',result_id=?,parameters_json=? WHERE id=?").run(result,JSON.stringify({scan:{lockDigest:"e".repeat(64),lock}}),job.id);
 db.sqlite.prepare('INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)').run(artifact,job.id,result,owner,moduleId,null,'output',relative,mediaType,2,hash,'private',at);
 db.sqlite.prepare(`INSERT INTO ${RESULT_TABLES[moduleId]} VALUES(?,?,?,?,?,?,?)`).run(result,owner,'private',JSON.stringify({provenance:{origin:'computed',jobId:job.id},artifactIds:[artifact],data:{scanMetrics:metrics,provenance}}),at,at,null);
 const ref={artifactId:artifact,sourceJobId:job.id,resultId:result,relativePath:relative,sha256:hash,sizeBytes:2};
 db.sqlite.prepare("UPDATE dtco_scan_stages SET status='succeeded', job_id=?, artifacts_json=?,started_at=?,finished_at=? WHERE id=?").run(job.id,JSON.stringify([ref]),at,'2026-01-01T00:01:00.000Z',stage.id);
 return {artifact,result,job,ref};
}
describe('scan result read model',()=>{
 it('returns all 165 real pending runs with no fabricated measurements and authorizes ownership',()=>{
  const c=setup(); const model=buildScanReadModel(c.repositories,c.id,c.owner);
  expect(model.runs).toHaveLength(165); expect(model.runs.every(r=>r.status==='pending' && !r.measured && r.l1Score===undefined && r.artifacts.length===0)).toBe(true);
  expect(JSON.stringify(model)).not.toContain('/secret/source.json');
  expect(()=>buildScanReadModel(c.repositories,c.id,c.other)).toThrow('Scan not found');
  expect(()=>buildScanReadModel(c.repositories,'missing',c.owner)).toThrow('Scan not found');
  expect(buildScanReadModel(c.repositories,c.id,c.other,true).id).toBe(c.id); c.db.close();
 });
 it('exposes nested router DRC classification without leaking diagnostics',()=>{
  const c=setup(), row=c.scans.runs(c.id)[0]!, stage=c.scans.stages(c.id).find(s=>s.runId===row.id)!;
  c.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='failed',error_json=? WHERE id=?").run(JSON.stringify({code:"SCAN_JOB_TERMINATED",error:{code:"DRC_LVS_FAIL",message:"private diagnostics"}}),stage.id);
  const result=buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===row.id)!;
  expect(result.stages.find(s=>s.kind==="S4")?.errorCode).toBe("DRC_LVS_FAIL");
  expect(JSON.stringify(result)).not.toContain("private diagnostics"); c.db.close();
 });
 it('checks owned provenance and computes elapsed S1 to S4 only for a complete graph',()=>{
  const c=setup(), stages=c.scans.stages(c.id), run=c.scans.runs(c.id)[0]!;
  const point=Number(run.point_index), s1=stages.find(s=>s.pointIndex===point && s.kind==='S1')!, s4=stages.find(s=>s.runId===run.id)!;
  const a=evidence(c,s1,'s1',{schemaVersion:'dtco.scan.metrics.v1',IdriveA:1,CggF:1,l1Score:1,scorePolicy:policy},'image/png');
  const b=evidence(c,s4,'s4',{schemaVersion:'dtco.scan.metrics.v1',wnsNs:-.2,powerW:.003,areaUm2:50,l3Score:-.2,scorePolicy:policy},'application/gds');
  c.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='succeeded' WHERE batch_id=? AND point_index=? AND kind IN ('S2','benchmark-gate','S3')").run(c.id,point);
  c.db.sqlite.prepare("UPDATE dtco_scan_stages SET finished_at='2026-01-01T00:10:00.000Z' WHERE id=?").run(s4.id);
  let item=buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!;
  expect(item.status).toBe('succeeded'); expect(item.wallClockSeconds).toBe(600); expect(item.measured).toEqual({wns:-.2,power:.003,area:50});
  expect(item.l1Score).toBeUndefined(); expect(item.l3Score).toBeUndefined(); expect(item.artifacts).toHaveLength(2);
  expect(item.artifacts[0]?.previewUrl).toBe(`/api/artifacts/${a.artifact}/download`); expect(item.artifacts[1]?.previewUrl).toBeUndefined();
  expect(JSON.stringify(item)).not.toContain('secret/');
  c.db.sqlite.prepare("UPDATE jobs SET parameters_json='{}' WHERE id=?").run(b.job.id);
  item=buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!; expect(item.l1Score).toBeUndefined(); expect(item.l3Score).toBeUndefined();
  c.db.sqlite.prepare('UPDATE jobs SET parameters_json=? WHERE id=?').run(JSON.stringify({scan:{lockDigest:"e".repeat(64),lock}}),b.job.id);
  c.db.sqlite.prepare('UPDATE artifacts SET owner_id=? WHERE id=?').run(c.other,b.artifact);
  item=buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!; expect(item.artifacts).toHaveLength(1);
  c.db.sqlite.prepare("UPDATE dtco_scan_stages SET status='failed',error_json=? WHERE id=?").run(JSON.stringify({code:'SCAN_NATIVE_FAILED',message:'/secret/engine'}),s4.id);
  item=buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!;
  expect(item.status).toBe('failed'); expect(item.wallClockSeconds).toBeUndefined(); expect(item.measured).toBeUndefined(); expect(item.stages[4]?.errorCode).toBe('SCAN_NATIVE_FAILED'); expect(JSON.stringify(item)).not.toContain('/secret/engine'); c.db.close();
 });
 it('exposes fixed layout mode only with matching locked S3 and S4 lineage',()=>{
  const c=setup(), run=c.scans.runs(c.id)[0]!, stages=c.scans.stages(c.id);
  const s3=stages.find(s=>s.pointIndex===Number(run.point_index) && s.kind==='S3')!, s4=stages.find(s=>s.runId===run.id)!;
  const provenance={physicalMode:'fixed-official-layout-recharacterization',physicalProvenanceSha256:policy.sha256,referenceNetlistSha256:'f'.repeat(64),s2NetlistSha256:'b'.repeat(64)};
  evidence(c,s3,'physical-s3',{},'text/plain',provenance);
  const result=evidence(c,s4,'physical-s4',{},'text/plain',provenance);
  expect(buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!.physicalMode).toBe(provenance.physicalMode);
  c.db.sqlite.prepare("UPDATE jobs SET parameters_json='{}' WHERE id=?").run(result.job.id);
  expect(buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!.physicalMode).toBeUndefined();
  c.db.close();
 });
 it('reads calibrated L1 from S3 and verifies its frozen inputs',()=>{
  const c=setup(), run=c.scans.runs(c.id)[0]!, stages=c.scans.stages(c.id);
  const s3=stages.find(s=>s.pointIndex===Number(run.point_index) && s.kind==='S3')!, s4=stages.find(s=>s.runId===run.id)!;
  evidence(c,s3,'score-s3',{schemaVersion:'dtco.scan.metrics.v1',worstCellDelayNs:2,characterizationIdentitySha256:calibrated.characterizationIdentitySha256,l1Score:-90,scorePolicy:calibrated});
  evidence(c,s4,'score-s4',{schemaVersion:'dtco.scan.metrics.v1',wnsNs:-90,l3Score:-90,scorePolicy:calibrated});
  const result=buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!;
  expect(result.l1Score).toBe(-90); expect(result.l3Score).toBe(-90);
  c.db.close();
 });
 it('does not expose wrong-schema or invalid provenance metrics',()=>{
  const c=setup(), run=c.scans.runs(c.id)[0]!, s4=c.scans.stages(c.id).find(s=>s.runId===run.id)!;
  const e=evidence(c,s4,'bad',{schemaVersion:'other',wnsNs:1,powerW:2,areaUm2:3,l3Score:1});
  let item=buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!; expect(item.measured).toBeUndefined(); expect(item.l3Score).toBeUndefined();
  const at='2026-01-01T00:00:00.000Z';
  c.db.sqlite.prepare('UPDATE ibex_flow_results SET record_json=?,updated_at=? WHERE id=?').run(JSON.stringify({provenance:{origin:'computed',jobId:'other'},artifactIds:[e.artifact],data:{scanMetrics:{schemaVersion:'dtco.scan.metrics.v1',wnsNs:1}}}),at,e.result);
  item=buildScanReadModel(c.repositories,c.id,c.owner).runs.find(r=>r.id===run.id)!; expect(item.measured).toBeUndefined(); expect(item.artifacts).toEqual([]); c.db.close();
 });
});
