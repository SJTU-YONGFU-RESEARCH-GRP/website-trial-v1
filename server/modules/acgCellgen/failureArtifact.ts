import { createHash, randomUUID } from "node:crypto";
import { constants } from "node:fs";
import fs from "node:fs/promises";
import type { CoreStepExecutionContextV1 } from "../../app/process/coreContext.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { ProcessRunResult } from "../../app/process/safeProcess.ts";
import type { StorageService } from "../../app/storage/storage.ts";

/** Retain only fixed evidence paths from the fenced native step. Missing outputs are normal on early errors. */
export async function retainAcgFailureArtifact(context:CoreStepExecutionContextV1, process:ProcessRunResult, repositories:Repositories, storage:StorageService):Promise<string|null> {
 const job=context.job;if(job.workspaceRelativePath!==`jobs/${job.id}`)throw new Error("Unexpected job workspace");
 const sources:{path:string;role:string;mediaType:string}[]=[];
 if(context.step.stepKey==="pv")sources.push(
  {path:"output/pv/pv_summary.json",role:"pv.failure-report",mediaType:"application/json"},
  ...["sky130A_mr.lyrdb","sky130A_feol.lyrdb","lvs.lvsdb","lvs.log","extracted.klayout.sp"].map(name=>({path:`output/pv/${name}`,role:`pv.${name}`,mediaType:"text/plain"})),
  ...["pv-mapping-evidence.json","source-cell.sp","normalized-cell.sp","cell.sp","lef-evidence.json"].map(name=>({path:`input/${name}`,role:`pv.input.${name}`,mediaType:name.endsWith('.json')?"application/json":"text/plain"}))
 );
 if(context.step.stepKey==="pex")sources.push(
  {path:"output/pex/extraction-evidence.json",role:"pex.evidence",mediaType:"application/json"},
  {path:"output/pex/extracted.rc.spice",role:"pex.extracted-netlist",mediaType:"text/plain"}
 );
 if(context.step.stepKey==="generate"){
  const directory=`${job.workspaceRelativePath}/output/generation/route`;
  try{const resolved=await storage.resolveExisting(directory);if(resolved!==storage.resolve(directory))throw new Error("Generation route directory contains a symlink");const names=(await fs.readdir(resolved)).filter(name=>/^[A-Za-z0-9_.-]+\.verification\.json$/.test(name)).sort();if(names.length===1)sources.push({path:`output/generation/route/${names[0]}`,role:"generate.failure-report",mediaType:"application/json"});}catch(error){if((error as NodeJS.ErrnoException).code!=="ENOENT")throw error;}
 }
 const staged:{id:string;destination:string;bytes:Buffer;role:string;mediaType:string}[]=[];
 try {
  for(const source of sources){
   const relative=`${job.workspaceRelativePath}/${source.path}`,absolute=storage.resolve(relative);let resolved:string;
   try{resolved=await storage.resolveExisting(relative);}catch(error){if((error as NodeJS.ErrnoException).code==="ENOENT")continue;throw error;}
   if(resolved!==absolute)throw new Error("Failure report path contains a symlink");
   const handle=await fs.open(absolute,constants.O_RDONLY|constants.O_NOFOLLOW);let bytes:Buffer;
   try {const before=await handle.stat();if(!before.isFile() || before.size<=0 || before.size>(source.role==="pex.extracted-netlist" ? 160 : 16)*1024*1024)throw new Error("Invalid failure report size");bytes=await handle.readFile();const after=await handle.stat();if(before.size!==bytes.length || before.size!==after.size || before.mtimeMs!==after.mtimeMs || before.ctimeMs!==after.ctimeMs)throw new Error("Failure report changed during read");}finally{await handle.close();}
   if(source.path.startsWith("input/")){const item=job.inputManifest.files.find(f=>f.relativePath===source.path.slice(6));if(!item || item.sha256!==createHash("sha256").update(bytes).digest("hex"))throw new Error("Failure evidence input differs from frozen manifest");}
   const id=randomUUID(),destination=`${job.workspaceRelativePath}/artifacts/acg-failure-${id}`;await fs.writeFile(await storage.safeDestination(destination),bytes,{flag:"wx",mode:0o440});staged.push({id,destination,bytes,role:source.role,mediaType:source.mediaType});
  }
  if(!staged.length)return null;
  return repositories.database.transaction(()=>{
   const current=repositories.jobs.get(job.id),step=repositories.jobs.steps(job.id).find(s=>s.id===context.step.id);
   const bound=repositories.database.sqlite.prepare("SELECT w.owner_id,w.status,w.cancel_requested FROM acg_cellgen_stages s JOIN acg_cellgen_workflows w ON w.id=s.workflow_id WHERE s.job_id=? AND s.module_id=? AND s.status='preparing'").get(job.id,job.moduleId) as {owner_id:string;status:string;cancel_requested:number}|undefined;
   if(!current || current.ownerId!==job.ownerId || current.status!=="running" || repositories.jobs.isCancelRequested(job.id) || !step || step.status!=="running" || step.processId!==process.processId || step.processGroupId!==process.processGroupId || !bound || bound.owner_id!==job.ownerId || bound.status!=="running" || bound.cancel_requested)throw new Error("Failure report process is no longer live and fenced");
   for(const item of staged)repositories.artifacts.insert({id:item.id,jobId:job.id,resultId:null,ownerId:job.ownerId,moduleId:job.moduleId,stepId:step.id,role:item.role,relativePath:item.destination,mediaType:item.mediaType,sizeBytes:item.bytes.length,sha256:createHash("sha256").update(item.bytes).digest("hex"),visibility:"private",createdAt:context.now()});return staged[0].id;
  });
 }catch(error){await Promise.all(staged.map(item=>fs.unlink(storage.resolve(item.destination)).catch(()=>{})));throw error;}
}
