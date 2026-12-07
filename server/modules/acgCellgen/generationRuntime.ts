import path from "node:path";
import fs from "node:fs/promises";
import { createHash } from "node:crypto";
import type { ModuleAdapterV1 } from "../../../shared/contracts/v1.ts";
import type { AcgCellgenIdentity } from "../../../shared/contracts/acgCellgen.ts";
import type { CoreStepExecutionContextV1 } from "../../app/process/coreContext.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { AcgBridgeOutcomeService } from "./bridgeOutcome.ts";
import { validateIdentity } from "./contracts.ts";
import { parseNativeAccessProfile,deriveNativeAccessConfig,validateNativeAccessSidecar } from "./nativeAccess.ts";
import { deriveArrangementReplay,verifyArrangementReplay } from "./arrangementReplay.ts";
import { buildAcgNativePlan, type AcgNativeBindings } from "./nativePlan.ts";
import { executeAcgNativeStep, validateGenerationOutput } from "./nativeExecution.ts";
import { parseDerivativeGenerationOutput, derivativeGenerationArtifacts } from "./sourceDerivativeGeneration.ts";
import { normalizePinLabels, netlistPorts } from "./pinLabelNormalization.ts";
import { parseRetainedLayoutOutput, retainedLayoutGenerationArtifacts } from "./retainedLayoutGeneration.ts";

async function accessSidecarPath(workspace: string, stem: string): Promise<string> {
 const paths = [`output/generation/route/${stem}.access.json`, `output/generation/gds/${stem}.access.json`];
 const found: {relative: string; bytes: Buffer}[] = [];
 for (const relative of paths) {
  const file = path.join(workspace, relative);
  let stat;
  try { stat = await fs.lstat(file); } catch (error) {
   if ((error as NodeJS.ErrnoException).code === 'ENOENT') continue;
   throw error;
  }
  if (!stat.isFile() || stat.size > 16*1024*1024 || await fs.realpath(file) !== file)
   throw new Error('Invalid native access sidecar');
  found.push({relative, bytes: await fs.readFile(file)});
 }
 if (!found.length || (found.length === 2 && !found[0]!.bytes.equals(found[1]!.bytes)))
  throw new Error('Missing or conflicting native access sidecars');
 return found[0]!.relative;
}

/** Concrete generation adapter. Its caller must supply verified admin-only bindings. */
export function createAcgGenerationRuntime(bindings:AcgNativeBindings,repos:Repositories,storage:StorageService,outcomes:AcgBridgeOutcomeService, authorize:(ownerId:string,jobId:string)=>boolean=(ownerId)=>repos.users.get(ownerId)?.role==='admin'):ModuleAdapterV1 {
 const validate:ModuleAdapterV1["validateDraft"]=async context=>{
  try {validateIdentity(context.job.parameters.acgCellgenIdentity);const id=context.job.parameters.acgCellgenIdentity;
   if(bindings.retainedLayout){
    const retained=bindings.retainedLayout;
    if(id.sourceHashes.retainedLayoutProducer!==retained.producer.sha256 || id.sourceHashes.retainedLayoutRequest!==retained.request.sha256)throw new Error("Declared layout identity differs from the frozen binding");
    for(const [name,hash] of [["layout-request.json",retained.request.sha256]] as const){const file=context.files.find(entry=>entry.relativePath===name);if(!file || file.sha256!==hash)throw new Error(`Frozen declared layout input differs: ${name}`);}
    if(context.job.parameters.acgDiagnostic!==true || !authorize(context.job.ownerId,context.job.id))throw new Error("Generation runtime requires an authorized research diagnostic");
    return {valid:true,errors:[],warnings:["Declared retained research layout; not native MR synthesis."]};
   }
   if(bindings.derivative){
    const derivative=bindings.derivative;
    if(id.sourceHashes.derivativeProducer!==derivative.binding.producer.sha256 || id.sourceHashes.derivativeRequest!==derivative.binding.request.sha256)throw new Error("Derivative generation identity differs from the frozen binding");
    const expected:[string,string][]=[["derivative/request.json",derivative.binding.request.sha256],["derivative/source_derivative.py",derivative.binding.producer.sha256],...Object.entries(derivative.binding.files).map(([relativePath,ref]):[string,string]=>[relativePath,ref.sha256])];
    for(const [name,hash] of expected){const file=context.files.find(entry=>entry.relativePath===name);if(!file || file.sha256!==hash)throw new Error(`Frozen derivative input differs: ${name}`);}
    if(context.job.parameters.acgDiagnostic!==true || !authorize(context.job.ownerId,context.job.id))throw new Error("Generation runtime requires an authorized research diagnostic");
    return {valid:true,errors:[],warnings:["Declared source-derivative layout generation; not native MR synthesis."]};
   }
   for(const [name,key] of [["generation-config.json","generationConfig"],["rules.json","generationRules"],["cell.sp","netlist"]] as const){const file=context.files.find(f=>f.relativePath===name);if(!file || file.sha256!==id.sourceHashes[key])throw new Error(`Frozen input ${name} differs`);}
   if(id.controls.pin_access_count==="supported" && (!context.files.some(f=>f.relativePath==="native-access-profile.json" && f.sha256===id.sourceHashes.nativeAccessProfile) || !context.files.some(f=>f.relativePath==="native-access-source" && f.sha256===id.sourceHashes.nativeAccessSource) || !context.files.some(f=>f.relativePath==="generation-access-config.json")))throw new Error("Missing bound native access inputs");
   if(id.controls.tx_arrangement==="supported" && (!context.files.some(f=>f.relativePath==="arrangement-base.json" && f.sha256===id.sourceHashes.arrangementBase) || !context.files.some(f=>f.relativePath==="arrangement-replay.json")))throw new Error("Missing bound arrangement replay inputs");
   if(context.job.parameters.acgDiagnostic!==true || !authorize(context.job.ownerId,context.job.id))throw new Error("Generation runtime requires an authorized research diagnostic");
   return {valid:true,errors:[],warnings:["Diagnostic generation cannot qualify a research library."]};
  }catch(error){return {valid:false,warnings:[],errors:[{type:"validation",code:"ACG_GENERATION_INVALID",message:error instanceof Error?error.message:"Invalid generation input",stepId:null,retryable:false,details:null}]};}
 };
 return {moduleId:"acg-cellgen",async capabilities(){return [];},validate,validateDraft:validate,
  async buildPlan(context){if(bindings.retainedLayout){const check=await validate(context);if(!check.valid)throw new Error(check.errors[0].message);return buildAcgNativePlan("generate",context.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity,path.join(context.storageRoot,context.job.workspaceRelativePath),context.job.toolConfigurations,bindings);}const configured=context.job.toolConfigurations.find(t=>t.toolId==="acg-cellgen-podman");const live=configured && repos.tools.get(configured.id);if(!live || live.executablePath!=="/usr/bin/podman" || (live.environmentNames.length!==1 || live.environmentNames[0]!=="XDG_RUNTIME_DIR" || Object.keys(live.environment).length!==1) || live.environment.XDG_RUNTIME_DIR!==bindings.containerStorage.xdgRuntimeDir)throw new Error("Podman runtime environment differs from frozen diagnostic");const result=await validate(context);if(!result.valid)throw new Error(result.errors[0].message);return buildAcgNativePlan("generate",context.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity,path.join(context.storageRoot,context.job.workspaceRelativePath),context.job.toolConfigurations,bindings);},
  async executeStep(context){return executeAcgNativeStep(context as CoreStepExecutionContextV1,repos,storage,outcomes);},
  async parseResult(context){
   if(bindings.retainedLayout){
    const identity=context.job.parameters.acgCellgenIdentity;validateIdentity(identity);
    await parseRetainedLayoutOutput(context.workspacePath,identity);
    const retainedResult={title:"Research cell declared retained layout",summary:{diagnostic:true,retainedLayout:true},data:{diagnostic:true,eligible:false,retainedLayout:true,nativeGeneration:false,unappliedControls:["pin_access_count","pin_offset_phase","tx_arrangement","vth0Scale"]},artifactRoles:["generation","generation-verification","gds"],parserId:"acg-cellgen",parserVersion:"1"};
    return retainedResult as unknown as Awaited<ReturnType<NonNullable<ModuleAdapterV1["parseResult"]>>>;
   }
   if(bindings.derivative){
    const identity=context.job.parameters.acgCellgenIdentity;validateIdentity(identity);
    await parseDerivativeGenerationOutput(context.workspacePath,identity);
    const derivativeResult={title:"Research cell source-derivative generation",summary:{diagnostic:true,derivative:true},data:{diagnostic:true,eligible:false,derivative:true,unappliedControls:["pin_access_count","pin_offset_phase","tx_arrangement","vth0Scale"]},artifactRoles:["generation","gds"],parserId:"acg-cellgen",parserVersion:"1"};
   return derivativeResult as unknown as Awaited<ReturnType<NonNullable<ModuleAdapterV1["parseResult"]>>>;
   }
   const identity=context.job.parameters.acgCellgenIdentity;validateIdentity(identity);
   for(const [name,key] of [["generation-config.json","generationConfig"],["rules.json","generationRules"],["cell.sp","netlist"]] as const){
    const filename=path.join(context.workspacePath,"input",name);if(await fs.realpath(filename)!==filename)throw new Error("Generation input is not a canonical file");
    const digest=createHash("sha256").update(await fs.readFile(filename)).digest("hex");
    if(digest!==identity.sourceHashes[key] || !context.job.inputManifest.files.some(f=>f.relativePath===name && f.sha256===digest))throw new Error("Generation source hash differs after native execution");
   }
   const stem=await validateGenerationOutput(context.workspacePath);
   const controls=["pin_access_count","pin_offset_phase","tx_arrangement","vth0Scale"];
   if(identity.controls.pin_access_count==="supported") {
    const read=async(name:string,expected?:string)=>{const f=path.join(context.workspacePath,"input",name);if(await fs.realpath(f)!==f)throw new Error("Noncanonical native access input");const b=await fs.readFile(f),sha256=createHash("sha256").update(b).digest("hex");if((expected && sha256!==expected) || !context.job.inputManifest.files.some(x=>x.relativePath===name && x.sha256===sha256))throw new Error("Native access input hash differs");return b;};
    const p=parseNativeAccessProfile(await read("native-access-profile.json",identity.sourceHashes.nativeAccessProfile),identity);await read("native-access-source",identity.sourceHashes.nativeAccessSource);const actual=await read("generation-access-config.json"),base=await read("generation-config.json",identity.sourceHashes.generationConfig);if(!actual.equals(deriveNativeAccessConfig(base,p)))throw new Error("Native access configuration differs");
    const file=path.join(context.workspacePath,await accessSidecarPath(context.workspacePath,stem));if(await fs.realpath(file)!==file)throw new Error("Noncanonical native access sidecar");validateNativeAccessSidecar(await fs.readFile(file),stem,p);controls.splice(controls.indexOf("pin_access_count"),1);controls.splice(controls.indexOf("pin_offset_phase"),1);
   }
   if(identity.controls.tx_arrangement==="supported") {
    const read=async(name:string)=>{const f=path.join(context.workspacePath,"input",name);if(await fs.realpath(f)!==f)throw new Error("Noncanonical arrangement input");const b=await fs.readFile(f),sha256=createHash("sha256").update(b).digest("hex");if(!context.job.inputManifest.files.some(x=>x.relativePath===name && x.sha256===sha256))throw new Error("Arrangement input hash differs");return b;};
    const base=await read("arrangement-base.json");if(createHash("sha256").update(base).digest("hex")!==identity.sourceHashes.arrangementBase)throw new Error("Arrangement base source differs");
    const replay=await read("arrangement-replay.json"),derived=await deriveArrangementReplay(identity,base);if(!replay.equals(derived))throw new Error("Arrangement input is not the derived replay");
    const output=path.join(context.workspacePath,"output/arrangement-placement.json");if(await fs.realpath(output)!==output)throw new Error("Noncanonical arrangement output");verifyArrangementReplay(replay,await fs.readFile(output));controls.splice(controls.indexOf("tx_arrangement"),1);
   }
   return {title:"Research cell generation diagnostic",summary:{diagnostic:true},data:{diagnostic:true,eligible:false,unappliedControls:controls},artifactRoles:["generation","generation-verification","gds",...(identity.controls.pin_access_count==="supported"?["native-access"]:[]),...(identity.controls.tx_arrangement==="supported"?["arrangement-placement"]:[])],parserId:"acg-cellgen",parserVersion:"1"};},
  async publishResult(){},
  async collectArtifacts(context){if(bindings.retainedLayout){const identity=context.job.parameters.acgCellgenIdentity;validateIdentity(identity);await parseRetainedLayoutOutput(context.workspacePath,identity);return retainedLayoutGenerationArtifacts(identity);}if(bindings.derivative){const identity=context.job.parameters.acgCellgenIdentity;validateIdentity(identity);await parseDerivativeGenerationOutput(context.workspacePath,identity);return derivativeGenerationArtifacts(identity);}const stem=await validateGenerationOutput(context.workspacePath);const identity=context.job.parameters.acgCellgenIdentity;validateIdentity(identity);
   // Remove MR layout labels that are not declared netlist ports (for example the internal node of a two-stage
   // buffer). Geometry is unchanged; the routed manifest records both hashes and the dropped labels so the
   // published GDS, its manifest and downstream LEF/PV/PEX/characterization stay mutually consistent.
   const netlist=await fs.readFile(path.join(context.workspacePath,"input","cell.sp"),"utf8");
   const gdsPath=path.join(context.workspacePath,"output/generation/gds",`${stem}.gds`);
   const normalized=normalizePinLabels(await fs.readFile(gdsPath),netlistPorts(netlist));
   if(normalized.report.droppedLabels.length){
    await fs.writeFile(gdsPath,normalized.bytes);
    const manifestPath=path.join(context.workspacePath,"output/generation/route",`${stem}.lvs1_manifest.json`);
    const manifest=JSON.parse(await fs.readFile(manifestPath,"utf8"));
    manifest.gdsSha256=normalized.report.normalizedGdsSha256;
    manifest.pinLabelNormalization=normalized.report;
    await fs.writeFile(manifestPath,JSON.stringify(manifest,null,2)+"\n");
   }
   return [...(identity.controls.pin_access_count==="supported"?[{role:"native-access",relativePath:await accessSidecarPath(context.workspacePath,stem),mediaType:"application/json",required:true,publish:false}]:[]),...(identity.controls.tx_arrangement==="supported"?[{role:"arrangement-placement",relativePath:"output/arrangement-placement.json",mediaType:"application/json",required:true,publish:false}]:[]),{role:"generation-verification",relativePath:`output/generation/route/${stem}.verification.json`,mediaType:"application/json",required:true,publish:false},{role:"generation",relativePath:`output/generation/route/${stem}.lvs1_manifest.json`,mediaType:"application/json",required:true,publish:false},{role:"gds",relativePath:`output/generation/gds/${stem}.gds`,mediaType:"application/octet-stream",required:true,publish:false}];}
 };
}
