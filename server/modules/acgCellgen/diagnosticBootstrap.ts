import type { JsonObject,ModuleAdapterV1 } from "../../../shared/contracts/v1.ts";
import type { AcgCellgenIdentity } from "../../../shared/contracts/acgCellgen.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { moduleConfigurationHash,verifiedPipelineArtifact } from "../dtco/preparedModuleJob.ts";
import { AcgCellRegistry } from "./registry.ts";
import { AcgBridgeOutcomeService } from "./bridgeOutcome.ts";
import { createAcgCellgenAdapters } from "./adapters.ts";
import { AcgWorkflowRepository } from "./workflowRepository.ts";
import { createAcgGenerationRuntime } from "./generationRuntime.ts";
import { createAcgCharRuntime } from "./charRuntime.ts";
import { verifyCharPvSummary } from "./charInputs.ts";
import { verifiedFile } from "./diagnosticConfig.ts";
import { createAcgPvRuntime } from "./pvRuntime.ts";
import { buildPvInputs } from "./pvInputs.ts";
import { createAcgLefRuntime } from "./lefRuntime.ts";
import { buildLefInputs } from "./lefInputs.ts";
import type { DtcoPipelineArtifactRef } from "../../../shared/contracts/dtcoPipeline.ts";
import { createAcgModelVariantRuntime } from "./modelVariantRuntime.ts";
import { buildModelVariantInputs } from "./modelVariantInputs.ts";
import { buildGenerationInputs } from "./generationInputs.ts";
import { loadAcgDiagnosticConfig } from "./diagnosticConfig.ts";
import { loadDerivativeBinding, buildDerivativeGenerationInputs } from "./sourceDerivativeGeneration.ts";
import type { AcgCoordinatorRuntime } from "./coordinator.ts";

/** Select the exact published model file belonging to its producer result. */
export function selectPublishedModelFile(refs:DtcoPipelineArtifactRef[], file:{path:string;sha256:string}, role:(id:string)=>string|undefined):DtcoPipelineArtifactRef {
 if(typeof file.path!=="string" || file.path.startsWith('/') || file.path.split('/').some(x=>!x || x==='.' || x==='..'))throw new Error("Invalid model path");
 const found=refs.filter(r=>r.relativePath===`results/acg-model-variant/${r.resultId}/output/model-variant/${file.path}` && r.sha256===file.sha256 && role(r.artifactId)==='modelFile');
 if(found.length!==1)throw new Error("Missing model output");
 return found[0];
}

/** Opt-in only from server process environment, never from an HTTP request. */
export async function createConfiguredAcgDiagnostic(repos:Repositories,storage:StorageService,override?:{ref:{path:string;sha256:string};authorize:(ownerId:string,jobId:string)=>boolean}):Promise<{adapters:ModuleAdapterV1[];runtime:AcgCoordinatorRuntime}|null>{
 const filename=override?.ref.path??process.env.EDA_ACG_DIAGNOSTIC_CONFIG,sha256=override?.ref.sha256??process.env.EDA_ACG_DIAGNOSTIC_SHA256;
 const authorize=override?.authorize??((ownerId:string)=>repos.users.get(ownerId)?.role==="admin");
 if(!filename && !sha256)return null;
 if(!filename || !sha256)throw new Error("Both diagnostic config path and hash are required");
 const load=()=>loadAcgDiagnosticConfig({path:filename,sha256},"/usr/bin/podman");
 const config=await load(),derivative=config.derivative?await loadDerivativeBinding(config.derivative):undefined,repository=new AcgWorkflowRepository(repos),outcomes=new AcgBridgeOutcomeService(repos,storage,new AcgCellRegistry(repos.database,repos,storage));
 const native=createAcgGenerationRuntime({...(derivative?{derivative}:{}),imageId:config.imageId,imageDigest:config.imageDigest,containerStorage:config.containerStorage,nativeProfileSha256:config.nativeProfile.sha256,referenceScale:config.referenceScale,substrate:config.substrate,
  lefWriterPath:config.assets.lefWriter.path,modelVariantScriptPath:config.assets.modelVariant.path,pvScriptPath:config.assets.pvDriver.path,pexScriptPath:config.assets.pexDriver.path,charBridgeScriptPath:config.assets.charBridge.path,
  drcDeckPath:config.assets.pdkDrcDeck.path,feolDeckPath:config.assets.pvFeolDeck.path,lvsDeckPath:config.assets.pdkLvsDeck.path,klayoutPath:"/usr/bin/klayout"},repos,storage,outcomes,authorize);
 const model=createAcgModelVariantRuntime({imageId:config.imageId,imageDigest:config.imageDigest,containerStorage:config.containerStorage,nativeProfileSha256:config.nativeProfile.sha256,referenceScale:config.referenceScale,substrate:config.substrate,lefWriterPath:config.assets.lefWriter.path,modelVariantScriptPath:config.assets.modelVariant.path,pvScriptPath:config.assets.pvDriver.path,pexScriptPath:config.assets.pexDriver.path,charBridgeScriptPath:config.assets.charBridge.path,drcDeckPath:config.assets.pdkDrcDeck.path,feolDeckPath:config.assets.pvFeolDeck.path,lvsDeckPath:config.assets.pdkLvsDeck.path,klayoutPath:"/usr/bin/klayout"},repos,storage,outcomes,authorize);
 const lef=createAcgLefRuntime({imageId:config.imageId,imageDigest:config.imageDigest,containerStorage:config.containerStorage,nativeProfileSha256:config.nativeProfile.sha256,referenceScale:config.referenceScale,substrate:config.substrate,lefWriterPath:config.assets.lefWriter.path,modelVariantScriptPath:config.assets.modelVariant.path,pvScriptPath:config.assets.pvDriver.path,pexScriptPath:config.assets.pexDriver.path,charBridgeScriptPath:config.assets.charBridge.path,drcDeckPath:config.assets.pdkDrcDeck.path,feolDeckPath:config.assets.pvFeolDeck.path,lvsDeckPath:config.assets.pdkLvsDeck.path,klayoutPath:"/usr/bin/klayout"},repos,storage,outcomes,authorize);
 const pv=createAcgPvRuntime({imageId:config.imageId,imageDigest:config.imageDigest,containerStorage:config.containerStorage,pdkRoot:config.pdkRoot,nativeProfileSha256:config.nativeProfile.sha256,referenceScale:config.referenceScale,substrate:config.substrate,lefWriterPath:config.assets.lefWriter.path,modelVariantScriptPath:config.assets.modelVariant.path,pvScriptPath:config.assets.pvDriver.path,pexScriptPath:config.assets.pexDriver.path,charBridgeScriptPath:config.assets.charBridge.path,drcDeckPath:config.assets.pdkDrcDeck.path,feolDeckPath:config.assets.pvFeolDeck.path,lvsDeckPath:config.assets.pdkLvsDeck.path,klayoutPath:"/usr/bin/klayout"},config.pdkInventory,repos,storage,outcomes,authorize);
 const char=config.charRuntime ? createAcgCharRuntime({imageId:config.imageId,imageDigest:config.imageDigest,containerStorage:config.containerStorage,nativeProfileSha256:config.nativeProfile.sha256,referenceScale:config.referenceScale,substrate:config.substrate,lefWriterPath:config.assets.lefWriter.path,modelVariantScriptPath:config.assets.modelVariant.path,pvScriptPath:config.assets.pvDriver.path,pexScriptPath:config.charRuntime.pexDriver.path,charBridgeScriptPath:config.charRuntime.charBridge.path,drcDeckPath:config.assets.pdkDrcDeck.path,feolDeckPath:config.assets.pvFeolDeck.path,lvsDeckPath:config.assets.pdkLvsDeck.path,klayoutPath:"/usr/bin/klayout",...config.charRuntime},repos,storage,outcomes,authorize):undefined;
 const runtime:AcgCoordinatorRuntime={
  async prepare(ownerId,id,stageId){
   const current=await load(),workflow=repository.get(ownerId,id),stage=repository.stages(ownerId,id).find(s=>s.id===stageId),owner=repos.users.get(ownerId);
   if(!workflow || !stage || !owner || !stage.job_id || !authorize(ownerId,String(stage.job_id)) || !["generate","model-variant","lef","pv",...(char?["char-bridge"]:[])].includes(String(stage.kind)))throw new Error("Diagnostic stage runtime is unavailable");
   const snapshot=JSON.parse(String(workflow.identity_json)) as {identity:AcgCellgenIdentity;configSha256:string};
   if(snapshot.configSha256!==current.configSha256 || snapshot.identity.imageDigest!==current.imageDigest || snapshot.identity.nativeProfileSha256!==current.nativeProfile.sha256)throw new Error("Diagnostic workflow snapshot differs from loaded configuration");
   let inputs;let layoutTop:string|undefined;
   if(stage.kind==="generate")inputs=derivative?await buildDerivativeGenerationInputs(derivative.binding):await buildGenerationInputs(snapshot.identity,current.generation);
   else if(stage.kind==="model-variant")inputs=await buildModelVariantInputs(snapshot.identity,current.assets.modelInventory,current.assets.modelEntry,current.assets.modelVariant);
   else if(stage.kind==="char-bridge") {
    if(!current.charRuntime || !char)throw new Error("Characterization runtime unavailable");
    const findRefs=(kind:string)=>{const s=repository.stages(ownerId,id).find(x=>x.kind===kind && x.status==="succeeded");if(!s)throw new Error("Prior successful stage required: "+kind);return JSON.parse(String(s.artifacts_json||"[]")) as DtcoPipelineArtifactRef[];};
    const one=(refs:DtcoPipelineArtifactRef[],role:string)=>{const found=refs.filter(r=>repos.artifacts.get(r.artifactId)?.role===role);if(found.length!==1)throw new Error("Unique prior artifact required: "+role);return found[0];};
    const gen=findRefs("generate"),lef=findRefs("lef"),pv=findRefs("pv"),model=findRefs("model-variant");const gds=one(gen,"gds"),lefFile=one(lef,"lef"),lefEvidence=one(lef,"lefEvidence"),pvSummary=one(pv,"pv"),modelManifest=one(model,"modelVariant");
    const read=(r:DtcoPipelineArtifactRef)=>verifiedPipelineArtifact(repos,storage,ownerId,r);
    const e=JSON.parse((await read(lefEvidence)).toString('utf8')),m=JSON.parse((await read(modelManifest)).toString('utf8'));const bridge=JSON.parse((await verifiedFile(current.charRuntime.bridgeTemplate)).toString('utf8')),cell=bridge.scanLibcharConfig?.cells?.[0];
    if(e.gdsSha256!==gds.sha256 || e.lefSha256!==lefFile.sha256 || e.subckt!==snapshot.identity.cellName || typeof e.topcell!=="string" || !cell || !Array.isArray(cell.inputs))throw new Error("Characterization source evidence differs");
    verifyCharPvSummary(await read(pvSummary),gds.sha256,[...cell.inputs,cell.output,cell.power,cell.ground,...Object.keys(cell.bodyPins||{})]);
    if(m.schemaVersion!=="acg.sky130.nfet-vth0-variant.v1" || !Array.isArray(m.files) || !m.files.length || m.files.length>100)throw new Error("Invalid model manifest");
    inputs=[{relativePath:'cell.gds',role:'generation-gds',artifact:gds},{relativePath:'cell.lef',role:'lef',artifact:lefFile},{relativePath:'lef-evidence.json',role:'lef-evidence',artifact:lefEvidence},{relativePath:'pv-summary.json',role:'pv',artifact:pvSummary},{relativePath:'model-manifest.json',role:'model-manifest',artifact:modelManifest},...await Promise.all(([['pex-template.json',current.charRuntime.pexTemplate],['bridge-template.json',current.charRuntime.bridgeTemplate]] as const).map(async ([relativePath,ref])=>({relativePath,role:'char-template',content:await verifiedFile(ref),sha256:ref.sha256})))];
    for(const f of m.files){const found=selectPublishedModelFile(model,f,id=>repos.artifacts.get(id)?.role);await read(found);inputs.push({relativePath:'model/'+f.path,role:'model-file',artifact:found});}
   }
   else {const generation=repository.stages(ownerId,id).find(s=>s.kind==="generate" && s.status==="succeeded");const refs=JSON.parse(String(generation?.artifacts_json || "[]")) as DtcoPipelineArtifactRef[];const byRole=(role:string)=>refs.find(r=>repos.artifacts.get(r.artifactId)?.role===role);const gds=byRole("gds"),manifest=byRole("generation");if(!gds || !manifest)throw new Error("Verified generation artifacts required");if(stage.kind==="lef")inputs=await buildLefInputs(snapshot.identity,current.assets,current.generation.netlist,gds,manifest);else {const lefStage=repository.stages(ownerId,id).find(s=>s.kind==="lef" && s.status==="succeeded");const lefRefs=JSON.parse(String(lefStage?.artifacts_json||"[]")) as DtcoPipelineArtifactRef[];const evidenceRef=lefRefs.find(r=>repos.artifacts.get(r.artifactId)?.role==="lefEvidence");if(!evidenceRef)throw new Error("Verified LEF evidence required");const evidence=JSON.parse((await verifiedPipelineArtifact(repos,storage,ownerId,evidenceRef)).toString("utf8"));if(evidence.schemaVersion!=="acg.lef.evidence.v1" || evidence.gdsSha256!==gds.sha256 || evidence.manifestSha256!==manifest.sha256 || evidence.netlistSha256!==snapshot.identity.sourceHashes.netlist || evidence.subckt!==snapshot.identity.cellName || typeof evidence.topcell!=="string" || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(evidence.topcell))throw new Error("LEF evidence does not bind PV layout top");layoutTop=evidence.topcell;inputs=await buildPvInputs(snapshot.identity,current.assets,current.generation.netlist,current.pdkRoot,current.pdkInventory,gds,layoutTop);inputs.push({relativePath:"lef-evidence.json",role:"acg-lef-evidence",artifact:evidenceRef});}}
   return {inputs,parameters:{acgCellgenIdentity:JSON.parse(JSON.stringify(snapshot.identity)),acgDiagnostic:true,...(layoutTop?{acgLayoutTop:layoutTop}:{})} as JsonObject,configurationHash:moduleConfigurationHash(repos,stage.kind==="generate"?"acg-cellgen":stage.kind==="model-variant"?"acg-model-variant":stage.kind==="lef"?"acg-lef-writer":stage.kind==="pv"?"acg-pv":"acg-char-bridge")};
  },
  async artifacts(ownerId,id,stageId){const stage=repository.stages(ownerId,id).find(s=>s.id===stageId),job=stage?.job_id?repos.jobs.get(String(stage.job_id)):null;if(!job || job.ownerId!==ownerId || !job.resultId)throw new Error("Diagnostic child result is unavailable");return repos.artifacts.listJob(job.id).filter(a=>a.resultId===job.resultId).map(a=>({sourceJobId:job.id,resultId:job.resultId!,artifactId:a.id,relativePath:a.relativePath,sha256:a.sha256,sizeBytes:a.sizeBytes}));}
 };
 return {adapters:createAcgCellgenAdapters(repos,{"acg-cellgen":native,"acg-model-variant":model,"acg-lef-writer":lef,"acg-pv":pv,...(char?{"acg-char-bridge":char}:{})},true,authorize),runtime};
}
