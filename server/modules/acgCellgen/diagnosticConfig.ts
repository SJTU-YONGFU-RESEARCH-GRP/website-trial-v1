import { createHash } from "node:crypto";
import { constants } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import type { GenerationSource,GenerationSources } from "./generationInputs.ts";
const exec=promisify(execFile);
type Ref={path:string;sha256:string};
export type ContainerStorage={graphRoot:string;runRoot:string;xdgRuntimeDir:string};
/** Host-side binding for a declared source-derivative generation producer (config-level). */
export type DerivativeConfigBinding={producer:Ref;request:Ref;files:Record<string,Ref>};
const object=(x:unknown):x is Record<string,unknown>=>!!x && typeof x==="object" && !Array.isArray(x);
export async function verifiedFile(ref:Ref,maxBytes=16*1024*1024):Promise<Buffer>{
 if(!Number.isSafeInteger(maxBytes) || maxBytes<1 || maxBytes>64*1024*1024)throw new Error("Invalid administrator asset size limit");
 if(!ref || typeof ref.path!=="string" || !path.isAbsolute(ref.path) || await fs.realpath(ref.path)!==ref.path || !/^[a-f0-9]{64}$/.test(ref.sha256))throw new Error("Invalid administrator asset reference");
 const fd=await fs.open(ref.path,constants.O_RDONLY|constants.O_NOFOLLOW);let bytes:Buffer;
 try{const a=await fd.stat();if(!a.isFile() || a.size<=0 || a.size>maxBytes)throw new Error("Invalid administrator asset size");bytes=Buffer.alloc(a.size);let offset=0;while(offset<bytes.length){const n=(await fd.read(bytes,offset,bytes.length-offset,offset)).bytesRead;if(!n)break;offset+=n;}const extra=Buffer.alloc(1);const overflow=(await fd.read(extra,0,1,offset)).bytesRead;if(offset!==bytes.length || overflow)throw new Error("Administrator asset changed during read");const b=await fd.stat();if(a.size!==bytes.length || a.size!==b.size || a.mtimeMs!==b.mtimeMs || a.ctimeMs!==b.ctimeMs)throw new Error("Administrator asset changed during read");}finally{await fd.close();}
 if(createHash("sha256").update(bytes).digest("hex")!==ref.sha256)throw new Error("Administrator asset hash differs");return bytes;
}
export async function verifyPexFence(evidence:Ref, driver:Ref):Promise<void> {
 const fence=JSON.parse((await verifiedFile(evidence)).toString("utf8"));
 if(fence.schemaVersion!=="acg.pex-process-fence.v1" || fence.pexDriverSha256!==driver.sha256 || fence.sameProcessGroup!==true || fence.cancelTest!=="PASS" || fence.hardKillTest!=="PASS")throw new Error("PEX process fencing is not verified");
}
/** Load only an explicit administrator-pinned diagnostic snapshot. Never enables public admission. */
export async function loadAcgDiagnosticConfig(config:Ref,podmanPath:string):Promise<{configSha256:string;imageId:string;imageDigest:string;nativeProfile:Ref;generation:GenerationSources;referenceScale:number;substrate:string;assets:Record<string,GenerationSource>;containerStorage:ContainerStorage;pdkRoot:string;pdkInventory:Ref;derivative?:DerivativeConfigBinding;charRuntime?:{pexInventory:Ref;charInventory:Ref;runtimeVerifier:Ref;pexTemplate:Ref;bridgeTemplate:Ref;pexDriver:Ref;charBridge:Ref;scanLibchar:Ref;ppaCharacterize:Ref;processFenceEvidence:Ref;staticChar?:Ref;latchProducer?:Ref;sequentialProducer?:Ref;pexInterpreter:string;charInterpreter:string}}> {
 if(!path.isAbsolute(podmanPath) || await fs.realpath(podmanPath)!==podmanPath)throw new Error("Podman must be an administrator-configured canonical executable");
 const json:unknown=JSON.parse((await verifiedFile(config)).toString("utf8"));
 if(!object(json) || json.schemaVersion!=="acg.diagnostic-config.v1" || json.status!=="diagnostic-ineligible" || json.publicRuntimeEnabled!==false || typeof json.imageId!=="string" || !/^[a-f0-9]{64}$/.test(json.imageId) || typeof json.imageDigest!=="string" || !/^[a-f0-9]{64}$/.test(json.imageDigest) || !object(json.assets) || !object(json.controls) || Object.keys(json.controls).length!==5 || ["cell_height","pin_access_count","pin_offset_phase","tx_arrangement","vth0"].some(k=>(json.controls as Record<string,unknown>)[k]!=="unavailable"))throw new Error("Invalid diagnostic configuration");
 const containerStorage=json.containerStorage as ContainerStorage;
 for(const name of ["graphRoot","runRoot","xdgRuntimeDir"] as const){const value=containerStorage?.[name];if(typeof value!=="string" || !path.isAbsolute(value) || await fs.realpath(value)!==value || !(await fs.stat(value)).isDirectory())throw new Error("Invalid pinned container storage path");}
 const nativeProfile=json.nativeProfile as Ref;
 const profile:unknown=JSON.parse((await verifiedFile(nativeProfile)).toString("utf8"));
 if(!object(profile) || profile.schemaVersion!=="acg.native-profile.v1" || profile.profile!=="sky130-legacy" || !object(profile.generation) || typeof profile.referenceScale!=="number" || !Number.isFinite(profile.referenceScale) || profile.referenceScale<=0 || typeof profile.substrate!=="string" || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(profile.substrate))throw new Error("Invalid diagnostic physical profile");
 const generation=profile.generation as unknown as GenerationSources;
 await Promise.all([verifiedFile(generation.config),verifiedFile(generation.rules),verifiedFile(generation.netlist),...(generation.arrangementBase?[verifiedFile(generation.arrangementBase,65536)]:[]),...(generation.nativeAccessProfile?[verifiedFile(generation.nativeAccessProfile,65536)]:[]),...(generation.nativeAccessSource?[verifiedFile(generation.nativeAccessSource)]:[])]);
 const required=["modelVariant","modelInventory","modelEntry","lefWriter","lefLayerMap","pvDriver","pvTopCheck","pvFeolDeck","pdkDrcDeck","pdkLvsDeck","pexDriver","charBridge"];
 const assets:Record<string,GenerationSource>={};
 for(const name of required){const ref=json.assets[name] as Ref;await verifiedFile(ref);assets[name]=ref;}
 for(const name of ["pvReference","pvMappingEvidence","officialDerivedConversion","officialDerivedEquivalence"]){if(json.assets[name]){const ref=json.assets[name] as Ref;await verifiedFile(ref);assets[name]=ref;}}
 if(json.assets.lefProfile){const ref=json.assets.lefProfile as Ref;await verifiedFile(ref);assets.lefProfile=ref;}
 const inspection:unknown=JSON.parse((await verifiedFile(json.imageInspection as Ref)).toString("utf8"));
 if(!Array.isArray(inspection) || inspection.length!==1 || inspection[0]?.Id!==json.imageId || inspection[0]?.Digest!==`sha256:${json.imageDigest}`)throw new Error("Image inspection receipt differs");
 const actual=JSON.parse((await exec(podmanPath,["--root",containerStorage.graphRoot,"--runroot",containerStorage.runRoot,"image","inspect",`sha256:${json.imageId}`],{timeout:10000,maxBuffer:1024*1024,env:{PATH:"/usr/local/bin:/usr/bin:/bin",HOME:"/tmp",LANG:"C.UTF-8",LC_ALL:"C.UTF-8",XDG_RUNTIME_DIR:containerStorage.xdgRuntimeDir}})).stdout) as unknown;
 if(!Array.isArray(actual) || actual.length!==1 || actual[0]?.Id!==json.imageId || actual[0]?.Digest!==`sha256:${json.imageDigest}`)throw new Error("Local image differs from frozen receipt");
 if(typeof json.pdkRoot!=="string" || !path.isAbsolute(json.pdkRoot) || await fs.realpath(json.pdkRoot)!==json.pdkRoot)throw new Error("Invalid PDK root");
 const pdkInventory=json.pdkInventory as Ref;await verifiedFile(pdkInventory);
 let charRuntime: {pexInventory:Ref;charInventory:Ref;runtimeVerifier:Ref;pexTemplate:Ref;bridgeTemplate:Ref;pexDriver:Ref;charBridge:Ref;scanLibchar:Ref;ppaCharacterize:Ref;processFenceEvidence:Ref;staticChar?:Ref;latchProducer?:Ref;sequentialProducer?:Ref;pexInterpreter:string;charInterpreter:string}|undefined;
 if(json.charRuntime){const x=json.charRuntime as typeof charRuntime;if(!x)throw new Error("Invalid characterization configuration");for(const key of ["pexInventory","charInventory","runtimeVerifier","pexTemplate","bridgeTemplate","pexDriver","charBridge","scanLibchar","ppaCharacterize","processFenceEvidence"] as const)await verifiedFile(x[key]);for(const key of ["staticChar","latchProducer","sequentialProducer"] as const)if(x[key])await verifiedFile(x[key]);await verifyPexFence(x.processFenceEvidence,x.pexDriver);for(const key of ["pexInterpreter","charInterpreter"] as const)if(typeof x[key]!=="string" || !path.isAbsolute(x[key]))throw new Error("Invalid characterization interpreter");charRuntime=x;}

 let derivative:DerivativeConfigBinding|undefined;
 if(json.derivative!==undefined){
  const raw=json.derivative;
  if(!object(raw) || Object.keys(raw).sort().join(',')!=='files,producer,request' || !object(raw.files) || !Object.keys(raw.files).length || Object.keys(raw.files).length>16)throw new Error('Invalid derivative configuration');
  for(const key of ['producer','request'] as const){const ref=raw[key];if(!object(ref) || typeof ref.path!=='string' || !path.isAbsolute(ref.path) || typeof ref.sha256!=='string' || !/^[a-f0-9]{64}$/.test(ref.sha256))throw new Error('Invalid derivative configuration reference');await verifiedFile(ref as Ref);}
  for(const [name,ref] of Object.entries(raw.files as Record<string,unknown>)){
   if(!name || name.startsWith('/') || name.split('/').some((part:string)=>!part || part==='.' || part==='..'))throw new Error('Unsafe derivative input name');
   if(!object(ref) || typeof ref.path!=='string' || !path.isAbsolute(ref.path) || typeof ref.sha256!=='string' || !/^[a-f0-9]{64}$/.test(ref.sha256))throw new Error('Invalid derivative input reference');
   await verifiedFile(ref as Ref);
  }
  derivative={producer:raw.producer as Ref,request:raw.request as Ref,files:raw.files as Record<string,Ref>};
 }
 return {pdkRoot:json.pdkRoot,pdkInventory,configSha256:config.sha256,imageId:json.imageId,imageDigest:json.imageDigest,nativeProfile,generation,referenceScale:profile.referenceScale,substrate:profile.substrate,assets,containerStorage,...(derivative?{derivative}:{}),...(charRuntime?{charRuntime}:{})};
}
