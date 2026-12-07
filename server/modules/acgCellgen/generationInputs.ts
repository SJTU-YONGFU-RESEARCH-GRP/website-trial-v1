import { createHash } from "node:crypto";
import { constants } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import type { AcgCellgenIdentity } from "../../../shared/contracts/acgCellgen.ts";
import type { PreparedModuleInput } from "../dtco/preparedModuleJob.ts";
import { validateIdentity } from "./contracts.ts";
import { parseNativeAccessProfile,deriveNativeAccessConfig } from "./nativeAccess.ts";
import { deriveArrangementReplay } from "./arrangementReplay.ts";

/** These references come from an administrator-owned frozen configuration, never the API request. */
export interface GenerationSource { path:string; sha256:string }
export interface GenerationSources { config:GenerationSource; rules:GenerationSource; netlist:GenerationSource; arrangementBase?:GenerationSource; nativeAccessProfile?:GenerationSource; nativeAccessSource?:GenerationSource }
export async function buildGenerationInputs(identity:AcgCellgenIdentity,sources:GenerationSources):Promise<PreparedModuleInput[]> {
 validateIdentity(identity);
 const expectedTechnology=identity.profile==="sky130-legacy"?"sky130":"gf180";
 const entries=[{source:sources.config,key:"generationConfig",relativePath:"generation-config.json"},{source:sources.rules,key:"generationRules",relativePath:"rules.json"},{source:sources.netlist,key:"netlist",relativePath:"cell.sp"}] as const;
 const inputs:PreparedModuleInput[]=[];
 for(const entry of entries){
  const source=entry.source;
  if(!source || !path.isAbsolute(source.path) || await fs.realpath(source.path)!==source.path || !/^[a-f0-9]{64}$/.test(source.sha256) || identity.sourceHashes[entry.key]!==source.sha256)throw new Error(`Unbound native generation input: ${entry.key}`);
  const handle=await fs.open(source.path,constants.O_RDONLY|constants.O_NOFOLLOW);let data:Buffer;
  try{const before=await handle.stat();if(!before.isFile() || before.size<=0 || before.size>16*1024*1024)throw new Error("Invalid native generation input size");data=await handle.readFile();const after=await handle.stat();if(data.length!==before.size || before.size!==after.size || before.mtimeMs!==after.mtimeMs || before.ctimeMs!==after.ctimeMs)throw new Error("Native generation input changed during read");}finally{await handle.close();}
  if(createHash("sha256").update(data).digest("hex")!==source.sha256)throw new Error(`Native generation input hash changed: ${entry.key}`);
  if(entry.key==="generationConfig" || entry.key==="generationRules"){
   let parsed:unknown;try{parsed=JSON.parse(data.toString("utf8"));}catch{throw new Error("Malformed native generation JSON: "+entry.key);}
   if(!parsed || typeof parsed!=="object" || Array.isArray(parsed))throw new Error("Invalid native generation object: "+entry.key);
   const fields=parsed as Record<string,unknown>;
   // Native configurations require `tech`; legacy rules may omit technology entirely.
   if(entry.key==="generationConfig" && !Object.hasOwn(fields,"tech"))throw new Error("Missing native generation technology");
   for(const key of ["tech","technology"])if(Object.hasOwn(fields,key) && fields[key]!==expectedTechnology)throw new Error("Native generation technology differs from profile: "+entry.key+"."+key);
   if(entry.key==="generationConfig" && fields.track_num!==identity.variables.cell_height_tracks)throw new Error("Diagnostic height differs from frozen native configuration");
  }
  inputs.push({relativePath:entry.relativePath,role:`acg-${entry.key}`,content:data,sha256:source.sha256});
 }
 if(identity.controls.pin_access_count === "supported" || identity.controls.pin_offset_phase === "supported") {
  if(identity.controls.pin_access_count!=="supported" || identity.controls.pin_offset_phase!=="supported")throw new Error("Incomplete native access controls");
  for(const [ref,key,name] of [[sources.nativeAccessProfile,"nativeAccessProfile","native-access-profile.json"],[sources.nativeAccessSource,"nativeAccessSource","native-access-source"]] as const){
   if(!ref || !path.isAbsolute(ref.path) || await fs.realpath(ref.path)!==ref.path || identity.sourceHashes[key]!==ref.sha256 || !/^[a-f0-9]{64}$/.test(ref.sha256))throw new Error("Unbound native access source");
   const h=await fs.open(ref.path,constants.O_RDONLY|constants.O_NOFOLLOW);let b:Buffer;try{const st=await h.stat();if(!st.isFile() || st.size<1 || st.size>16*1024*1024)throw new Error("Invalid native access source");b=await h.readFile();}finally{await h.close();}if(createHash("sha256").update(b).digest("hex")!==ref.sha256)throw new Error("Native access source hash differs");inputs.push({relativePath:name,role:`acg-${key}`,content:b,sha256:ref.sha256});
  }
  const profile=parseNativeAccessProfile(inputs.find(x=>x.relativePath==="native-access-profile.json")!.content as Buffer,identity);
  const config=deriveNativeAccessConfig(inputs.find(x=>x.relativePath==="generation-config.json")!.content as Buffer,profile);inputs.push({relativePath:"generation-access-config.json",role:"acg-generation-access-config",content:config,sha256:createHash("sha256").update(config).digest("hex")});
 }
 if(identity.controls.tx_arrangement === "supported") {
  const ref=sources.arrangementBase;
  if(!ref || !path.isAbsolute(ref.path) || await fs.realpath(ref.path)!==ref.path || identity.sourceHashes.arrangementBase!==ref.sha256 || !/^[a-f0-9]{64}$/.test(ref.sha256))throw new Error("Unbound arrangement base");
  const h=await fs.open(ref.path,constants.O_RDONLY|constants.O_NOFOLLOW);let base:Buffer;
  try{const stat=await h.stat();if(!stat.isFile() || stat.size<1 || stat.size>65536)throw new Error("Invalid arrangement base size");base=await h.readFile();}finally{await h.close();}
  if(createHash("sha256").update(base).digest("hex")!==ref.sha256)throw new Error("Arrangement base hash differs");
  inputs.push({relativePath:"arrangement-base.json",role:"acg-arrangement-base",content:base,sha256:ref.sha256});
  const replay=await deriveArrangementReplay(identity,base);
  inputs.push({relativePath:"arrangement-replay.json",role:"acg-arrangement-replay",content:replay,sha256:createHash("sha256").update(replay).digest("hex")});
 }
 return inputs;
}
