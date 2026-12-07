import {registerFixedLayouts, registerSampledLayouts} from "../dtco/sampledLayouts.ts";
import {validNfetVth0Scale} from './contracts.ts';
import {registerInteractionSubmissionRoutes} from './interactionSubmissionRoutes.ts';
import {registerCandidatePairedRoutes} from './candidatePairedRoutes.ts';
import {registerCandidateRepeatRoutes} from './candidateRepeatRoutes.ts';
import {registerCandidateRoutes} from './candidateRoutes.ts';
import {registerCellInteractionRoutes} from './cellInteractionRoutes.ts';
import { registerPairedSubmissionRoutes } from './pairedSubmissionRoutes.ts';
import { registerResearchDiagnosticRoutes } from './researchDiagnosticRoutes.ts';
import { registerResearchLibraryPreparationRoutes } from './researchLibraryPreparationRoutes.ts';
import { readPairedRun } from './pairedReadModel.ts';
import { experimentalCatalogRef, experimentalOwnerAllowed } from './experimentalBootstrap.ts';
import { experimentalIdentity, loadAcgExperimentalCatalog } from './experimentalCatalog.ts';
import { AcgWorkflowRepository } from './workflowRepository.ts';
import { inspectWorkflowsInOrder } from './workflowInspection.ts';
import { readCharacterizationSummary } from './characterizationView.ts';
import { readWorkflowAppliedNative } from './workflowAppliedNativeView.ts';
import type { StorageService } from '../../app/storage/storage.ts';
import { readConfiguredGoldenPv } from './goldenPvEvidence.ts';
import type { FastifyInstance, FastifyRequest } from "fastify";
import type { AcgCellgenAttempt, AcgCellgenOptions, AcgCellRegistryRecord, AcgWorkflowAttempt, AcgWorkflowCancellation } from "../../../shared/contracts/acgCellgen.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import { allowPublicRunner, csrfGuard, requireUser } from "../../app/auth/guards.ts";
import { ApiError } from "../../app/api/errors.ts";
import { success } from "../../app/api/http.ts";

const options: AcgCellgenOptions = {
  available: false,
  reason: "A verified digest-bound cell generation runtime and complete native control mapping are not configured.",
  profiles: ["gf180-strict", "sky130-legacy"],
  controls: {cell_height_tracks:"unavailable",pin_access_count:"unavailable",pin_offset_phase:"unavailable",tx_arrangement:"unavailable",vth0Scale:"unavailable"},
  researchNotice: "Research cell libraries are not foundry-signoff qualified.",
};
function publicAttempt(row: AcgCellRegistryRecord): AcgCellgenAttempt {
  const d=row.kpi_snapshot.diagnosis;
  return {id:row.id,profile:row.identity.profile,cellName:row.identity.cellName,variables:row.identity.variables,status:row.status,code:row.code,createdAt:row.createdAt,
    diagnosis:{metricCount:d.metricCount,mismatches:d.mismatches,issueCount:d.issues.length}};
}
/** Only owner-visible, redacted metadata; artifact paths and raw tool diagnostics stay private. */
export function registerAcgCellgenRoutes(app: FastifyInstance, repositories: Repositories, storage?: StorageService): void {
  registerSampledLayouts(app, repositories);
  registerFixedLayouts(app, repositories);
  registerInteractionSubmissionRoutes(app,repositories,storage);
  registerCandidateRoutes(app, repositories, storage);
  registerCandidatePairedRoutes(app,repositories,storage);
  registerCandidateRepeatRoutes(app,repositories,storage);
  registerResearchDiagnosticRoutes(app, repositories, storage);
  registerCellInteractionRoutes(app, repositories, storage);
  registerPairedSubmissionRoutes(app, repositories, storage);
  registerResearchLibraryPreparationRoutes(app, repositories, storage);
  const read=[allowPublicRunner(repositories),async (request: FastifyRequest)=>{
    if (!request.edaUser!.allowedModules.includes("acg") && request.edaUser!.role!=="admin") throw new ApiError(403,"MODULE_FORBIDDEN","ACG access is required");
  }];
  const get=(owner:string,id:string):AcgCellRegistryRecord|null=>{
    const row=repositories.database.sqlite.prepare("SELECT * FROM acg_cell_registry WHERE id=? AND owner_id=?").get(id,owner) as Record<string,unknown>|undefined;
    if(!row)return null;
    return {id:String(row.id),ownerId:owner,identity:JSON.parse(String(row.identity_json)),status:row.status as AcgCellRegistryRecord["status"],code:row.code as AcgCellRegistryRecord["code"],kpi_snapshot:JSON.parse(String(row.kpi_snapshot)),evidence:null,createdAt:String(row.created_at)};
  };
  const workflowView=async(owner:string,id:string):Promise<AcgWorkflowAttempt|null>=>{
    const w=repositories.database.sqlite.prepare("SELECT * FROM acg_cellgen_workflows WHERE id=? AND owner_id=?").get(id,owner) as Record<string,unknown>|undefined;
    if(!w)return null;
    const identity=JSON.parse(String(w.identity_json)).identity;
    const stages=repositories.database.sqlite.prepare("SELECT * FROM acg_cellgen_stages WHERE workflow_id=? ORDER BY ordinal").all(id) as Record<string,unknown>[];
    const charStage=stages.find(stage=>stage.kind==='char-bridge' && stage.status==='succeeded');
    const charJob=charStage?.job_id?repositories.jobs.get(String(charStage.job_id)):null;
    const result=charJob?.resultId && charJob.ownerId===owner ? repositories.results.get(charJob.moduleId,charJob.resultId,owner,false):null;
    const characterization=storage && charJob?.status==='succeeded' && result?.provenance.origin==='computed' && result.provenance.jobId===charJob.id && result.provenance.parserId==='acg-char-bridge' ? await readCharacterizationSummary(storage,repositories.artifacts.listJob(charJob.id).filter(a=>a.ownerId===owner && a.resultId===charJob.resultId)):undefined;
    const appliedNativeParameters=storage?await readWorkflowAppliedNative(repositories,storage,owner,id):undefined;
    return {id:String(w.id),profile:identity.profile,cellName:identity.cellName,variables:identity.variables,characterization,appliedNativeParameters,status:w.status as AcgWorkflowAttempt["status"],createdAt:String(w.created_at),stages:stages.map(stage=>{
      const job=stage.job_id?repositories.jobs.get(String(stage.job_id)):null;
      const error=stage.error_json?JSON.parse(String(stage.error_json)):job?.error;
      return {kind:stage.kind as AcgWorkflowAttempt["stages"][number]["kind"],status:stage.status==="preparing" && job && ["queued","running","failed","cancelled","interrupted"].includes(job.status)?job.status:String(stage.status),errorCode:typeof error?.code==="string"?error.code:null,
        artifacts:job && job.ownerId===owner?repositories.artifacts.listJob(job.id).filter(a=>a.ownerId===owner).map(a=>({id:a.id,role:a.role,sizeBytes:a.sizeBytes,sha256:a.sha256})):[]};
    })};
  };
  const experimental=async(owner:string)=>{
    if(!experimentalOwnerAllowed(repositories,owner))return null;
    try {
      const required=[['acg-cellgen','acg-cellgen-podman'],['acg-model-variant','acg-model-python'],['acg-lef-writer','acg-lef-podman'],['acg-pv','acg-pv-podman'],['acg-char-bridge','acg-pex-python'],['acg-char-bridge','acg-char-python']] as const;
      if(required.some(([module,id])=>{const tool=repositories.tools.active(module).find(t=>t.toolId===id);const health=tool&&repositories.tools.latestHealth(tool.id);return !tool || health?.status!=='healthy' || health.selfTestPassed!==true;}))return null;
      const ref=experimentalCatalogRef();return ref?await loadAcgExperimentalCatalog(ref,'/usr/bin/podman'):null;
    }catch{return null;}
  };
  app.get('/api/acg-cellgen/experimental-options',{preHandler:read},async request=>{
    const catalog=await experimental(request.edaUser!.id);
    const heights=catalog?[...catalog.entries.keys()].sort():[];
    return success({available:!!catalog,...(catalog?{catalogSha256:catalog.catalogSha256}:{}),reason:catalog?null:'Experimental research execution is unavailable or not authorized.',profile:'sky130-legacy',cellName:'sky130_inverter',heights,capabilities:catalog?[{cellName:'sky130_inverter',heights,arrangements:[],accessCombinations:catalog ? [...catalog.entries].map(([height,e])=>({height,values:e.accessCombinations??[]})) : []},...(catalog.arrangementEntry?[{cellName:'sky130_fd_sc_hd__nand2_2',heights:[9],arrangements:['fold','interdigit']}]:[])]:[],continuousNfetVth0:!!catalog,nfetVth0Scales:catalog?[.95,1,1.05]:[],researchNotice:'Single-cell research only; results remain pending qualification and do not enable a library or Ibex run.'});
  });
  app.post('/api/acg-cellgen/experimental-workflows',{preHandler:[...read,csrfGuard(repositories)]},async request=>{
    const body=request.body as Record<string,unknown>|null;
    if(!body || typeof body!=='object' || Array.isArray(body) || !['cellHeightTracks,idempotencyKey,nfetVth0Scale','cellHeightTracks,cellName,idempotencyKey,nfetVth0Scale,txArrangement','cellHeightTracks,cellName,idempotencyKey,nfetVth0Scale,pinAccessCount,pinOffsetPhase,txArrangement'].includes(Object.keys(body).sort().join(',')) || ![7,9].includes(body.cellHeightTracks as number) || !validNfetVth0Scale(body.nfetVth0Scale) || typeof body.idempotencyKey!=='string' || !/^[A-Za-z0-9_-]{16,128}$/.test(body.idempotencyKey))throw new ApiError(400,'INVALID_EXPERIMENT','Invalid experimental settings');
    const owner=request.edaUser!.id,catalog=await experimental(owner);if(!catalog)throw new ApiError(403,'EXPERIMENT_UNAVAILABLE','Experimental research execution is unavailable or not authorized');
    const expectedCatalog=request.headers['if-match'];
    if(expectedCatalog!==undefined && expectedCatalog!=='"'+catalog.catalogSha256+'"')throw new ApiError(412,'CATALOG_CHANGED','Experimental catalog changed. Refresh the design preflight before submitting.');
    const height=body.cellHeightTracks as 7|9,scale=body.nfetVth0Scale;
    const cell=body.cellName??'sky130_inverter',arrangement=body.txArrangement??'fold',count=body.pinAccessCount??1,phase=body.pinOffsetPhase??0;
    if(![1,2].includes(count as number) || ![0,1].includes(phase as number))throw new ApiError(400,'INVALID_EXPERIMENT','Unsupported native access vector');
    if((cell!=='sky130_inverter' && cell!=='sky130_fd_sc_hd__nand2_2') || (arrangement!=='fold' && arrangement!=='interdigit') || (cell==='sky130_inverter' && arrangement!=='fold'))throw new ApiError(400,'INVALID_EXPERIMENT','Unsupported cell or arrangement');
    const entry=cell==='sky130_inverter'?catalog.entries.get(height):height===9?catalog.arrangementEntry:undefined;if(!entry)throw new ApiError(400,'INVALID_EXPERIMENT','Unsupported cell profile');
    if((count!==1 || phase!==0) && (cell!=='sky130_inverter' || !catalog.entries.get(height)?.accessCombinations?.some(v=>v[0]===count && v[1]===phase)))throw new ApiError(400,'INVALID_EXPERIMENT','Unsupported native access combination');
    const workflows=new AcgWorkflowRepository(repositories);let id:string;
    try{id=workflows.reserve(owner,body.idempotencyKey,experimentalIdentity(catalog,height,scale,cell,arrangement,count as 1|2,phase as 0|1),entry.ref.sha256,catalog.catalogSha256);}catch(error){if(error instanceof Error && error.message==='Workflow idempotency conflict')throw new ApiError(409,'IDEMPOTENCY_CONFLICT','Request key already used for different settings');throw error;}
    return success({id,status:workflows.get(owner,id)!.status});
  });
  app.get("/api/acg-cellgen/workflows",{preHandler:read},async request=>{
    const owner=request.edaUser!.id,rows=repositories.database.sqlite.prepare("SELECT id FROM acg_cellgen_workflows WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT 200").all(owner) as {id:string}[];
    return success((await inspectWorkflowsInOrder(rows,row=>workflowView(owner,row.id))).filter(Boolean));
  });
  app.get("/api/acg-cellgen/workflows/:id",{preHandler:read},async request=>{
    const row=await workflowView(request.edaUser!.id,String((request.params as {id:string}).id));
    if(!row)throw new ApiError(404,"NOT_FOUND","Cell generation workflow not found");return success(row);
  });
  app.post('/api/acg-cellgen/workflows/:id/cancel',{preHandler:[requireUser,async(request:FastifyRequest)=>{
    if(!request.edaUser!.allowedModules.includes('acg') && request.edaUser!.role!=='admin')throw new ApiError(403,'MODULE_FORBIDDEN','ACG access is required');
  },csrfGuard(repositories)]},async request=>{
    if(request.body!==undefined && (!request.body || typeof request.body!=='object' || Array.isArray(request.body) || Object.keys(request.body).length))throw new ApiError(400,'INVALID_WORKFLOW_REQUEST','Cancellation accepts no parameters.');
    const owner=request.edaUser!.id,id=String((request.params as {id:string}).id),workflows=new AcgWorkflowRepository(repositories);
    if(!workflows.get(owner,id))throw new ApiError(404,'NOT_FOUND','Cell generation workflow not found');
    workflows.cancel(owner,id);
    const row=workflows.get(owner,id)!;
    const result:AcgWorkflowCancellation={id:String(row.id),status:row.status as AcgWorkflowCancellation['status'],cancelRequested:Boolean(row.cancel_requested)};
    return success(result);
  });
  const requirePairedOwner=(owner:string)=>{const user=repositories.users.get(owner);if(!user?.enabled || user.deletedAt || !user.allowedModules.includes('acg') || !user.allowedModules.includes('dtco'))throw new ApiError(403,'MODULE_FORBIDDEN','ACG and DTCO access are required');};
  const pairedRead=[requireUser,async(request:FastifyRequest)=>requirePairedOwner(request.edaUser!.id)];
  app.get('/api/acg-cellgen/paired-runs',{preHandler:pairedRead},async request=>{
    const owner=request.edaUser!.id,rows=repositories.database.sqlite.prepare('SELECT id FROM acg_paired_ibex_runs WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT 50').all(owner) as {id:string}[];
    const result=(await inspectWorkflowsInOrder(rows,row=>readPairedRun(repositories,storage,owner,row.id))).filter(Boolean);requirePairedOwner(owner);return success(result);
  });
  app.get('/api/acg-cellgen/paired-runs/:id',{preHandler:pairedRead},async request=>{
    const owner=request.edaUser!.id,value=await readPairedRun(repositories,storage,owner,String((request.params as {id:string}).id));requirePairedOwner(owner);if(!value)throw new ApiError(404,'NOT_FOUND','Paired run not found');return success(value);
  });
  app.get("/api/acg-cellgen/golden-pv", { preHandler: read }, async () => success(await readConfiguredGoldenPv()));
  app.get("/api/acg-cellgen/options",{preHandler:read},async()=>success(options));
  app.get("/api/acg-cellgen/attempts",{preHandler:read},async request=>{
    const owner=request.edaUser!.id;
    const rows=repositories.database.sqlite.prepare("SELECT id FROM acg_cell_registry WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT 200").all(owner) as {id:string}[];
    return success(rows.map(row=>publicAttempt(get(owner,row.id)!)));
  });
  app.get("/api/acg-cellgen/attempts/:id",{preHandler:read},async request=>{
    const row=get(request.edaUser!.id,String((request.params as {id:string}).id));
    if(!row)throw new ApiError(404,"NOT_FOUND","Cell generation attempt not found");
    return success(publicAttempt(row));
  });
}
