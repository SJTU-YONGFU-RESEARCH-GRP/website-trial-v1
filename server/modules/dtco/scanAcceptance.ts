import { createHash } from "node:crypto";
import type { Repositories } from "../../app/db/repositories.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { validateDtcoScan } from "../../../shared/contracts/dtcoScan.ts";
import { evaluateRhoGate, fitQuadraticResponseSurface, summarizeWallClockSeconds } from "../../../shared/dtcoScanAnalysis.ts";
import { buildScanReadModel, type ScanReadModel } from "./scanReadModel.ts";
import { ScanRepository, scanModuleFor, type ScanStage } from "./scanRepository.ts";
import { verifiedPipelineArtifact } from "./preparedModuleJob.ts";
import { loadScanLock, renderScanSdc } from "./scanLock.ts";
import { loadScanScorePolicy, sameScanScorePolicy, calibratedWns, type ScanScorePolicyMetadata } from "./scanScorePolicy.ts";
import { DatabaseSync } from "node:sqlite";
import { realpath, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { makeRepositories } from "../../app/db/repositories.ts";
import type { EdaDatabase } from "../../app/db/database.ts";
import { normalizeRelativePath } from "../../app/storage/storage.ts";

export interface ScanAcceptanceCheck { name: string; passed: boolean; detail: string }
/** Quantitative checks consume every persisted run; partial or duplicate exports cannot pass. */
export function evaluateScanMeasurements(model: ScanReadModel, policy: ScanScorePolicyMetadata | null = null): ScanAcceptanceCheck[] {
 const runs=model.runs, checks: ScanAcceptanceCheck[]=[];
 const check=(name:string,passed:boolean,detail:string)=>checks.push({name,passed,detail});
 const pairs=new Map<string,Set<number>>();
 for(const r of runs) { const key=JSON.stringify([r.widthUm,r.lengthUm]); const seeds=pairs.get(key)??new Set<number>(); seeds.add(r.seed); pairs.set(key,seeds); }
 const widths=new Set(runs.map(r=>r.widthUm)), lengths=new Set(runs.map(r=>r.lengthUm)), seeds=new Set(runs.map(r=>r.seed));
 check("complete-grid",runs.length===165 && new Set(runs.map(r=>r.id)).size===165 && widths.size===11 && lengths.size===5 && seeds.size===3 && pairs.size===55 && [...pairs.values()].every(s=>s.size===3),`${runs.length} runs, ${pairs.size} geometries, ${seeds.size} seeds`);
 check("terminal-success",model.status==="succeeded" && runs.length===165 && runs.every(r=>r.status==="succeeded" && r.stages.length===5 && r.stages.every(s=>s.status==="succeeded")),"All runs and their five stages must succeed");
 const capacity=summarizeWallClockSeconds(runs.map(r=>r.wallClockSeconds ?? NaN));
 check("capacity",runs.length===165 && capacity.ok && capacity.value.passed,capacity.ok?JSON.stringify(capacity.value):capacity.reason);
 const validScores=policy?.l1Formula === "calibrated-cell-delay-wns-v1" && checks.find(c=>c.name==="complete-grid")?.passed && checks.find(c=>c.name==="terminal-success")?.passed && runs.every(r=>{
  const e=r.scoreEvidence;
  return !!e && sameScanScorePolicy(e.l1Policy,policy) && sameScanScorePolicy(e.l3Policy,policy) && typeof e.worstCellDelayNs === "number" && e.worstCellDelayNs>0 && Number.isFinite(e.worstCellDelayNs) && e.characterizationIdentitySha256===policy.characterizationIdentitySha256 && r.l1Score===calibratedWns(policy,e.worstCellDelayNs) && Number.isFinite(r.l3Score) && r.l3Score===r.measured?.wns;
 });
 const rho=validScores ? evaluateRhoGate(runs.map(r=>r.l3Score!),runs.map(r=>r.l1Score!)) : null;
 check("rank-correlation",!!rho && rho.ok && rho.value.passed, rho ? (rho.ok ? `rho=${rho.value.rho}` : rho.reason) : "Unavailable: missing or mismatched locked score policy or measurements");
 const completeMetrics=runs.length===165 && runs.every(r=>[r.measured?.wns,r.measured?.power,r.measured?.area].every(v=>typeof v==="number" && Number.isFinite(v)));
 const surface=fitQuadraticResponseSurface(runs.map(r=>({width:r.widthUm,length:r.lengthUm,wns:r.measured?.wns??NaN,power:r.measured?.power??NaN,area:r.measured?.area??NaN})));
 check("response-surface",completeMetrics && surface.ok && surface.value.sampleCount===165,surface.ok?`${surface.value.sampleCount} measured samples`:surface.reason);
 return checks;
}

/** Checks recorded make resolution and retained bytes; it does not assert independent tool tracing. */
export async function verifyStageSdc(repositories:Repositories,storage:StorageService,ownerId:string,stage:ScanStage,rendered:string,period:number):Promise<boolean> {
 try {
  if(stage.kind!=="S4" || stage.status!=="succeeded" || !stage.jobId) return false;
  const job=repositories.jobs.get(stage.jobId);
  if(!job || job.ownerId!==ownerId || job.moduleId!=="ibex-flow" || job.status!=="succeeded" || !job.resultId) return false;
  const result=repositories.results.get("ibex-flow",job.resultId,ownerId,false);
  if(!result || result.provenance.origin!=="computed" || result.provenance.jobId!==job.id) return false;
  const refs=(role:string)=>stage.artifacts.filter(ref=>ref.sourceJobId===job.id && repositories.artifacts.get(ref.artifactId)?.role===role);
  const sdcs=refs("sdc"), provenance=refs("provenance");
  if(sdcs.length!==1 || provenance.length!==1) return false;
  const [sdcBytes,provenanceBytes]=await Promise.all([verifiedPipelineArtifact(repositories,storage,ownerId,sdcs[0]),verifiedPipelineArtifact(repositories,storage,ownerId,provenance[0])]);
  const expected=createHash("sha256").update(rendered).digest("hex"), evidence=JSON.parse(provenanceBytes.toString("utf8"));
  const resultEvidence=(result.data as Record<string,unknown>).provenance;
  if(JSON.stringify(resultEvidence)!==JSON.stringify(evidence) || !sdcBytes.equals(Buffer.from(rendered)) || evidence.schemaVersion!=="dtco.ibex.provenance.v1" || evidence.renderedSDCsha256!==expected || evidence.normalizedClockPeriodNs!==period || sdcs[0].sha256!==expected || evidence.artifacts?.sdc?.sha256!==expected) return false;
  const resolved=evidence.resolvedConfig?.SDC_FILE, artifactPath=evidence.artifacts?.sdc?.path;
  if(!Array.isArray(resolved) || resolved.length!==1 || typeof resolved[0]!=="string" || typeof artifactPath!=="string" || !path.isAbsolute(resolved[0]) || !path.isAbsolute(artifactPath) || path.basename(resolved[0])!=="scan-rendered.sdc" || path.basename(artifactPath)!=="rendered.sdc") return false;
  return path.resolve(resolved[0],"../..")===path.resolve(artifactPath,"../../../..");
 } catch { return false; }
}

/** Verify the retained detailed-router marker count; this is not foundry DRC or LVS. */
export async function verifyStageRouterDrc(repositories:Repositories,storage:StorageService,ownerId:string,stage:ScanStage):Promise<boolean> {
 try {
  if(stage.kind!=="S4" || stage.status!=="succeeded" || !stage.jobId) return false;
  const job=repositories.jobs.get(stage.jobId);
  if(!job || job.ownerId!==ownerId || job.moduleId!=="ibex-flow" || job.status!=="succeeded" || !job.resultId) return false;
  const result=repositories.results.get("ibex-flow",job.resultId,ownerId,false);
  if(!result || result.provenance.origin!=="computed" || result.provenance.jobId!==job.id) return false;
  const refs=(role:string)=>stage.artifacts.filter(r=>r.sourceJobId===job.id && repositories.artifacts.get(r.artifactId)?.role===role);
  const metrics=refs("route-drc-metrics"), provenance=refs("provenance");
  if(metrics.length!==1 || provenance.length!==1) return false;
  const [raw,evidenceRaw]=await Promise.all([verifiedPipelineArtifact(repositories,storage,ownerId,metrics[0]),verifiedPipelineArtifact(repositories,storage,ownerId,provenance[0])]);
  const route=JSON.parse(raw.toString("utf8")), evidence=JSON.parse(evidenceRaw.toString("utf8")), data=result.data as any;
  return route?.detailedroute__route__drc_errors===0 && evidence.routerDrc?.count===0 && data.scanMetrics?.routerDrcCount===0 && evidence.artifacts?.["route-drc-metrics"]?.sha256===metrics[0].sha256 && JSON.stringify(data.provenance)===JSON.stringify(evidence);
 } catch { return false; }
}

/** Classify known failures without inferring tool crashes from message text.
 * Physical rejection does not waive the separate strict 165-success/artifact gates. */
export function classifyScanFailureGate(stages: readonly ScanStage[], ownerId: string, getJob: (id:string) => {id:string;ownerId:string;moduleId:string;status:string;error:unknown} | null | undefined): ScanAcceptanceCheck {
 const counts={runtime:0,physical:0,cancelled:0,indeterminate:0};
 const record=(v:unknown): v is Record<string,unknown> => !!v && typeof v === "object" && !Array.isArray(v);
 const runtimeCodes=new Set(["TOOL_CRASH","TOOL_TIMEOUT","TOOL_EXIT_NONZERO","TOOL_OUTPUT_MISSING","TOOL_OUTPUT_INVALID","LOG_LIMIT","WORKER_ERROR","WORKER_RESTART","WORKER_SHUTDOWN","EMPTY_PLAN"]);
 const coordinatorCodes=new Set(["SCAN_PREPARATION_FAILED","SCAN_PREPARATION_INTERRUPTED","SCAN_JOB_MISSING","SCAN_ARTIFACT_INVALID","SCAN_FORBIDDEN"]);
 for(const stage of stages) {
  const job=stage.jobId ? getJob(stage.jobId) : null;
  if(stage.jobId && (!job || job.id!==stage.jobId || job.ownerId!==ownerId || stage.kind==="benchmark-gate" || job.moduleId!==scanModuleFor[stage.kind])) { counts.indeterminate++; continue; }
  if(stage.status==="succeeded") {
   if(stage.error != null || (stage.kind==="benchmark-gate" ? !!stage.jobId : !job || job.status!=="succeeded" || job.error!=null)) counts.indeterminate++;
   continue;
  }
  if(["pending","preparing","queued","running"].includes(stage.status)) {counts.indeterminate++;continue;}
  const e=stage.error;
  if(stage.status==="cancelled" && !stage.jobId && e==null) {counts.cancelled++;continue;}
  if(!record(e) || typeof e.code!=="string") {counts.indeterminate++;continue;}
  if(e.code==="SCAN_UPSTREAM_TERMINATED" && !stage.jobId && ["failed","interrupted"].includes(stage.status)) {counts.cancelled++;continue;}
  if(coordinatorCodes.has(e.code) && ["failed","interrupted"].includes(stage.status)) {counts.runtime++;continue;}
  if(e.code!=="SCAN_JOB_TERMINATED" || !job || !["failed","interrupted"].includes(stage.status) || e.status!==job.status || !["failed","cancelled","interrupted"].includes(job.status) || !record(e.error) || !record(job.error) || typeof e.error.code!=="string" || JSON.stringify(e.error)!==JSON.stringify(job.error)) {counts.indeterminate++;continue;}
  const code=e.error.code, type=e.error.type;
  if(code==="DRC_LVS_FAIL" && type==="tool_exit" && stage.kind==="S4" && job.status==="failed") counts.physical++;
  else if((code==="JOB_CANCELLED" || code==="CANCEL_REQUESTED") && type==="cancelled" && job.status==="cancelled") counts.cancelled++;
  else if(runtimeCodes.has(code)) counts.runtime++;
  else counts.indeterminate++;
 }
 if(!stages.length) counts.indeterminate++;
 return {name:"zero-tool-crash",passed:counts.runtime===0 && counts.indeterminate===0,detail:`runtime failures=${counts.runtime}, router DRC rejections=${counts.physical}, cancelled/upstream=${counts.cancelled}, indeterminate=${counts.indeterminate}; physical rejections still fail the strict success and evidence gates`};
}

/** Registry/artifact verifier. Call against one batch after execution; it never changes job state. */
export async function verifyScanAcceptance(repositories:Repositories,storage:StorageService,batchId:string,ownerId:string, manifestPath?:string) {
 const scans=new ScanRepository(repositories.database), batch=scans.get(batchId);
 const model=buildScanReadModel(repositories,batchId,ownerId);
 const loaded=await loadScanLock(manifestPath);
 let policy: ScanScorePolicyMetadata | null=null;
 try { if(loaded.available) policy=await loadScanScorePolicy(loaded.value); } catch { /* Invalid or changed policy fails closed. */ }
 const checks=evaluateScanMeasurements(model,policy);
 const check=(name:string,passed:boolean,detail:string)=>checks.push({name,passed,detail});
 const stages=scans.stages(batchId), dependencies=scans.dependencies(batchId);
 const runRows=scans.runs(batchId), expectedEdges=new Set<string>();
 let graph=stages.length===385 && dependencies.length===330 && runRows.length===165;
 const nodes=new Set(stages.map(s=>s.id));
 graph &&= nodes.size===385;
 for(let point=0;point<55;point++) {
  const shared=["S1","S2","benchmark-gate","S3"].map(kind=>stages.filter(s=>s.pointIndex===point && s.kind===kind && s.runId===null));
  const pointRuns=runRows.filter(r=>Number(r.point_index)===point);
  const physical=stages.filter(s=>s.pointIndex===point && s.kind==="S4");
  if(shared.some(x=>x.length!==1)||pointRuns.length!==3||physical.length!==3||new Set(pointRuns.map(r=>r.seed)).size!==3) {graph=false; continue;}
  for(let i=1;i<4;i++) expectedEdges.add(`${shared[i][0].id}:${shared[i-1][0].id}`);
  for(const run of pointRuns) {
   const matches=physical.filter(s=>s.runId===run.id);
   if(matches.length!==1) graph=false;
   else expectedEdges.add(`${matches[0].id}:${shared[3][0].id}`);
  }
 }
 const actualEdges=new Set(dependencies.map(d=>`${d.stage_id}:${d.prerequisite_id}`));
 graph &&= expectedEdges.size===330 && actualEdges.size===330 && [...expectedEdges].every(e=>actualEdges.has(e));
 check("shared-stage-graph",graph,"Exact 55 shared chains and 165 corresponding physical stages with all dependency edges required");
 let locked=false;
 try {
  const text=String(batch!.snapshot_json), snapshot=JSON.parse(text);
  const valid=validateDtcoScan(snapshot.lock,{widthsUm:snapshot.widthsUm,lengthsUm:snapshot.lengthsUm,seeds:snapshot.seeds});
  const expected=valid.ok?valid.value.points:[];
  locked=valid.ok && createHash("sha256").update(text).digest("hex")===batch!.snapshot_hash && expected.length===model.runs.length && expected.every(p=>model.runs.some(r=>r.widthUm===p.widthUm && r.lengthUm===p.lengthUm && r.seed===p.seed)) && runRows.every(r=>{ const i=Number(r.point_index); return Number(r.width_um)===snapshot.widthsUm[Math.floor(i/snapshot.lengthsUm.length)] && Number(r.length_um)===snapshot.lengthsUm[i%snapshot.lengthsUm.length] && snapshot.seeds.includes(Number(r.seed)); });
 } catch { /* Invalid stored snapshots fail acceptance. */ }
 check("locked-grid",locked,"Stored scan hash and all W/L/seed combinations must match the validated lock");
 let manifestMatches=false;
 try {
  const snapshot=JSON.parse(String(batch!.snapshot_json));
  if(loaded.available) {
   const expected:Record<string,string>={executionManifest:loaded.value.digest};
   loaded.value.assets.forEach((asset,i)=>expected[`asset:${i}:${asset.role}`]=asset.sha256);
   loaded.value.tools.forEach(tool=>expected[`tool:${tool.name}`]=tool.sha256);
   const canon=(v:unknown):string=>Array.isArray(v)?`[${v.map(canon).join(",")}]`:v && typeof v==="object"?`{${Object.entries(v).sort(([a],[b])=>a.localeCompare(b)).map(([k,x])=>`${JSON.stringify(k)}:${canon(x)}`).join(",")}}`:JSON.stringify(v);
   manifestMatches=canon(snapshot.lock)===canon(loaded.lock) && canon(snapshot.inputHashes)===canon(expected);
  }
 } catch { /* corrupt snapshot */ }
 if (!manifestMatches) { const rank=checks.find(c=>c.name==="rank-correlation")!; rank.passed=false; rank.detail="Unavailable: batch does not match the current locked manifest"; }
 check("locked-inputs",manifestMatches,"Current manifest, lock, input bytes and tool bytes must match the stored snapshot");
 const physicalStages=stages.filter(s=>s.kind==="S4");
 let sdcPassed=false;
 if(loaded.available && manifestMatches && physicalStages.length===165) {
  const rendered=renderScanSdc(loaded.lock,loaded.value.sdcTemplate);
  const outcomes=await Promise.all(physicalStages.map(stage=>verifyStageSdc(repositories,storage,ownerId,stage,rendered,loaded.lock.normalizedClockPeriodNs)));
  sdcPassed=outcomes.every(Boolean);
 }
 check("locked-sdc",sdcPassed,"All 165 results must retain the locked rendered SDC and record its GNU Make resolved binding; this is not independent tool-consumption tracing");
 const drcPassed=physicalStages.length===165 && (await Promise.all(physicalStages.map(stage=>verifyStageRouterDrc(repositories,storage,ownerId,stage)))).every(Boolean);
 check("router-drc",drcPassed,"All 165 detailed-router marker counts must be zero; this is not independent foundry DRC or LVS");
 checks.push(classifyScanFailureGate(stages,ownerId,id=>repositories.jobs.get(id)));
 const verified=new Set<string>(), failures:string[]=[], jobs=new Set<string>();
 let childrenBound=manifestMatches;
 const required:Record<string,RegExp[]>={S1:[/\.png$/i,/metrics\.json$/i],S2:[/\.(?:sp|spice|cir)$/i],S3:[/\.lib$/i],S4:[/\.gds$/i,/\.def$/i,/\.spef$/i,/(?:^|[\/_.-])(?:sta|timing)(?:[\/_.-]|$)/i,/(?:^|[\/_.-])(?:ir|pdn)(?:[\/_.-]|$)/i]};
 for(const stage of stages) {
  if(stage.kind!=="benchmark-gate") {
   const job=stage.jobId && repositories.jobs.get(stage.jobId);
   if(!job || job.moduleId!==scanModuleFor[stage.kind] || job.ownerId!==ownerId || job.status!=="succeeded" || jobs.has(job.id)) failures.push(`${stage.id}: invalid bound job`);
   if(job) {
    jobs.add(job.id);
    const scan=job.parameters?.scan as Record<string,unknown> | undefined;
    const rows=runRows.filter(r=>Number(r.point_index)===stage.pointIndex);
    const row=stage.kind==="S4"?rows.find(r=>r.id===stage.runId):rows[0];
    if(!loaded.available || !scan || scan.lockDigest!==loaded.value.digest || JSON.stringify(scan.lock)!==JSON.stringify(loaded.lock) || !row || scan.widthUm!==Number(row.width_um) || scan.lengthUm!==Number(row.length_um) || (stage.kind==="S4" && scan.seed!==Number(row.seed))) childrenBound=false;
    if(stage.kind==="S4" && loaded.available) {
     const template=loaded.value.assets.find(a=>a.role==="sdc-template");
     if(!template || !job.inputManifest.files.some(f=>f.role==="sdc-template" && f.sha256===template.sha256)) childrenBound=false;
    }
   } else childrenBound=false;
  } else {
   const parent=stages.find(s=>s.pointIndex===stage.pointIndex && s.kind==="S2" && s.runId===null);
   const key=(r:unknown)=>JSON.stringify(r,Object.keys(r as object).sort());
   if(stage.jobId || !parent || parent.status!=="succeeded" || stage.artifacts.length!==parent.artifacts.length || stage.artifacts.map(key).sort().join("|")!==parent.artifacts.map(key).sort().join("|")) failures.push(`${stage.id}: invalid pass-through`);
  }
  if(!stage.artifacts.length) { failures.push(`${stage.id}: no artifacts`); continue; }
  const goodPaths:string[]=[];
  for(const ref of stage.artifacts) {
   try {
    if(stage.kind!=="benchmark-gate" && ref.sourceJobId!==stage.jobId) throw new Error("wrong child");
    await verifiedPipelineArtifact(repositories,storage,ownerId,ref);
    verified.add(ref.artifactId); goodPaths.push(ref.relativePath);
   } catch { failures.push(`${stage.id}: artifact verification failed`); }
  }
  for(const pattern of required[stage.kind]??[]) if(!goodPaths.some(p=>pattern.test(p))) failures.push(`${stage.id}: required ${stage.kind} output missing`);
 }
 check("child-lock-bindings",childrenBound && jobs.size===330,"Every native child must carry its locked geometry, manifest digest, and S4 SDC template");
 check("artifact-integrity",failures.length===0 && verified.size>0,`${verified.size} unique artifact files verified; ${failures.length} failures`);
 const modes=[...new Set(model.runs.map(r=>r.physicalMode).filter(Boolean))];
 const physicalProvenance = modes.length === 1 && model.runs.every(r=>r.physicalMode===modes[0]) ? {mode:modes[0], limitation:modes[0] === "fixed-official-layout-recharacterization" ? "Fixed official cell layouts · electrical recharacterization; resized transistor geometry is not layout-verified." : "Geometry-matched supplied provenance; no independent LVS assertion."} : null;
 return {physicalProvenance,schemaVersion:"dtco.scan.acceptance.v1" as const,batchId,verifiedAt:new Date().toISOString(),passed:checks.every(c=>c.passed),checks,artifactFailures:failures,runs:model.runs};
}

/** CLI reads an existing registry and storage without migrations, WAL changes, or writes. */
async function main() {
 const args=process.argv.slice(2), options:Record<string,string>={};
 for(let i=0;i<args.length;i+=2) { if(!["--database","--storage","--batch","--owner","--lock"].includes(args[i]) || !args[i+1] || options[args[i]]) throw new Error("Expected --database PATH --storage PATH --batch ID --owner ID --lock PATH"); options[args[i]]=args[i+1]; }
 if(["--database","--storage","--batch","--owner","--lock"].some(k=>!options[k])) throw new Error("Expected --database PATH --storage PATH --batch ID --owner ID --lock PATH");
 const sqlite=new DatabaseSync(options["--database"],{readOnly:true});
 try {
  const repositories=makeRepositories({sqlite} as EdaDatabase), root=await realpath(options["--storage"]);
  if(!(await stat(root)).isDirectory()) throw new Error("invalid storage root");
  const storage={resolveExisting:async (relative:string)=>{const resolved=await realpath(path.join(root,normalizeRelativePath(relative))); if(!resolved.startsWith(root+path.sep)) throw new Error("artifact outside storage"); return resolved;}} as StorageService;
  const report=await verifyScanAcceptance(repositories,storage,options["--batch"],options["--owner"],options["--lock"]);
  process.stdout.write(JSON.stringify(report,null,2)+"\n"); if(!report.passed) process.exitCode=1;
 } finally {sqlite.close();}
}
if(process.argv[1] && path.resolve(process.argv[1])===fileURLToPath(import.meta.url)) main().catch(()=>{process.stderr.write("Scan acceptance verification failed. Check arguments and registry access.\n");process.exitCode=1;});
