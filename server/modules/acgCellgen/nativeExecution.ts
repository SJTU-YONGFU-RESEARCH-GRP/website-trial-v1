import fs from "node:fs/promises";
import path from "node:path";
import type { CoreStepExecutionContextV1 } from "../../app/process/coreContext.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { AcgBridgeOutcomeService } from "./bridgeOutcome.ts";
import { executeAcgCharacterizationBridge } from "./bridgeExecution.ts";
import { retainAcgFailureArtifact } from "./failureArtifact.ts";
import { parseDerivativeGenerationOutput } from "./sourceDerivativeGeneration.ts";
import { parseRetainedLayoutOutput } from "./retainedLayoutGeneration.ts";

/** Execute exactly the worker's frozen native step; reports remain owner-private. */
export async function executeAcgNativeStep(context:CoreStepExecutionContextV1,repositories:Repositories,storage:StorageService,outcomes:AcgBridgeOutcomeService):Promise<{exitCode:number;outputs:Record<string,string>}> {
 const allowed:Record<string,string[]>={"acg-cellgen":["generate"],"acg-model-variant":["model-variant"],"acg-lef-writer":["lef"],"acg-pv":["pv"],"acg-char-bridge":["pex","char-bridge"]};
 if(!allowed[context.job.moduleId]?.includes(context.step.stepKey))throw new Error("Native step does not match ACG child module");
 if(context.step.stepKey==="char-bridge") {
  // The declared latch characterization runs the versioned latch producer directly; its declared result is parsed by
  // the char adapter's parser, not by the combinational bridge report validator.
  if(context.job.inputManifest.files.some(file=>file.relativePath==="latch-request.json")) {
   const process=await context.runPlannedProcess();
   return {exitCode:process.exitCode,outputs:{}};
  }
  const outcome=await executeAcgCharacterizationBridge(context,outcomes);
  return {exitCode:0,outputs:{reportSha256:outcome.sha256}};
 }
 const process=await context.runPlannedProcess();
 if(process.exitCode===0 && context.step.stepKey==="generate") {
  // Source-derivative generation publishes a declared derivative; validate it with its own parser.
  const derivativeResult=path.join(context.workspacePath,"output/derived/geometry-result.json");
  const derivative=await fs.realpath(derivativeResult).then(()=>true).catch(()=>false);
  try {
   if(derivative) await parseDerivativeGenerationOutput(context.workspacePath,context.job.parameters.acgCellgenIdentity as never);
   else if(await retainedLayoutOutput(context.workspacePath)) await parseRetainedLayoutOutput(context.workspacePath,context.job.parameters.acgCellgenIdentity as never);
   else await validateGenerationOutput(context.workspacePath);
  } catch(error) {
   const artifactId=await retainAcgFailureArtifact(context,process,repositories,storage);
   const reason=error instanceof Error ? error.message.slice(0,300) : "Invalid generation output";
   throw {type:"validation",code:"ACG_GENERATION_OUTPUT_INVALID",message:reason,stepId:context.step.id,retryable:false,details:{nativeExitCode:process.exitCode,...(artifactId?{failureArtifactId:artifactId}:{})}};
  }
 }
 // Persist real PEX evidence before the next step: bridge rejection must not hide it.
 const artifactId=process.exitCode===0 && context.step.stepKey!=="pex"?null:await retainAcgFailureArtifact(context,process,repositories,storage);
 return {exitCode:process.exitCode,outputs:artifactId?(process.exitCode===0?{evidenceArtifactId:artifactId}:{failureArtifactId:artifactId}):{}};
}

/** The generator can return zero even when GDS conversion failed. */
export async function validateGenerationOutput(workspace:string):Promise<string> {
 const route=path.join(workspace,"output/generation/route"),gds=path.join(workspace,"output/generation/gds");
 const directory=async(file:string,label:string)=>{try{if(await fs.realpath(file)!==file)throw new Error();}catch{throw new Error(`Missing or unsafe ${label} directory`);}};
 await directory(route,"routing");await directory(gds,"GDS");
 const names=(await fs.readdir(route)).filter(n=>/^[A-Za-z0-9_.-]+\.lvs1_manifest\.json$/.test(n));
 if(names.length!==1)throw new Error("Expected exactly one routed manifest");
 const stem=names[0].slice(0,-".lvs1_manifest.json".length);
 const read=async(file:string,label:string)=>{try{if(await fs.realpath(file)!==file)throw new Error();const stat=await fs.lstat(file);if(!stat.isFile() || !stat.size || stat.size>16*1024*1024)throw new Error();return await fs.readFile(file);}catch{throw new Error(`Missing or invalid ${label}`);}};
 const parse=async(file:string,label:string)=>{const bytes=await read(file,label);try{return JSON.parse(bytes.toString("utf8"));}catch{throw new Error(`Malformed ${label}`);}};
 const manifest=await parse(path.join(route,names[0]),"routed manifest");
 if(manifest.mode!=="routed" || manifest.schema_version!==1)throw new Error("Invalid routed manifest");
 const verification=await parse(path.join(route,`${stem}.verification.json`),"generation verification report");
 if(verification.hard_gate_pass!==true)throw new Error("Generation verification hard gate failed");
 const bytes=await read(path.join(gds,`${stem}.gds`),"GDS file");
 if(bytes.length<100 || bytes.readUInt32BE(0)!==0x00060002)throw new Error("Malformed GDS file");
 return stem;
}

/** True only when the generation workspace publishes a declared retained-layout manifest. */
async function retainedLayoutOutput(workspace:string):Promise<boolean>{
 try{
  const route=await fs.realpath(path.join(workspace,'output/generation/route'));
  const names=(await fs.readdir(route)).filter((name)=>/^[A-Za-z0-9_.-]+\.lvs1_manifest\.json$/.test(name));
  if(names.length!==1)return false;
  const manifest=JSON.parse((await fs.readFile(path.join(route,names[0]!))).toString('utf8')) as {provenance?:{producerSchema?:unknown}};
  return manifest.provenance?.producerSchema==='acg.retained-layout.v1';
 }catch{return false;}
}