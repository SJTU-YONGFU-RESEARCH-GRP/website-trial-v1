import path from "node:path";
import type { AcgCellgenIdentity } from "../../../shared/contracts/acgCellgen.ts";
import type { JobPlanV1, PlannedStepV1, ToolConfigurationSnapshotV1 } from "../../../shared/contracts/v1.ts";
import type { AcgWorkflowStage } from "./workflowRepository.ts";
import { validateIdentity } from "./contracts.ts";

/** Admin-owned, verified bindings only; request bodies never supply paths or arguments. */
import { buildDerivativeGenerationPlan, type DerivativeBinding, type ParsedDerivativeRequest } from './sourceDerivativeGeneration.ts';
import { buildRetainedLayoutPlan, type RetainedLayoutBinding } from './retainedLayoutGeneration.ts';

export interface AcgNativeBindings {
 imageId: string;
 imageDigest: string;
 containerStorage: {graphRoot:string;runRoot:string;xdgRuntimeDir:string};
 pdkRoot?:string;
 nativeProfileSha256: string;
 referenceScale: number;
 substrate: string;
 lefWriterPath: string;
 modelVariantScriptPath: string;
 pvScriptPath: string;
 pexScriptPath: string;
 charBridgeScriptPath: string;
 drcDeckPath: string;
 feolDeckPath: string;
 lvsDeckPath: string;
 klayoutPath: string;
 /** Present only for catalog cells whose generation source is a declared layout derivative. */
 derivative?:{binding:DerivativeBinding;parsed:ParsedDerivativeRequest};
 /** Present only for retained-layout cells (stateful classes without a native MR input). */
 retainedLayout?:RetainedLayoutBinding;
 /** Declared transparent-latch characterization producer (only for retained-layout latch cells). */
 latchProducer?:{path:string;sha256:string};
 /** Declared sequential (DFF_RESET/DFF_SET) characterization producer. */
 sequentialProducer?:{path:string;sha256:string};
}
const wanted:Record<AcgWorkflowStage,string[]>={generate:["acg-cellgen-podman"],"model-variant":["acg-model-python"],lef:["acg-lef-podman"],pv:["acg-pv-podman"],"char-bridge":["acg-pex-python","acg-char-python"]};
/** Fixed native CLI plans use only server-owned workspace locations and immutable tool bindings. */
export function buildAcgNativePlan(stage:AcgWorkflowStage,identity:AcgCellgenIdentity,workspace:string,tools:ToolConfigurationSnapshotV1[],bindings:AcgNativeBindings & {staticChar?:{path:string;sha256:string}},layoutTop?:string,charCategory?:"combinational"|"static-tie"|"transparent-latch"|"sequential"):JobPlanV1 {
 validateIdentity(identity);
 if(!path.isAbsolute(workspace) || !/^[a-f0-9]{64}$/.test(bindings.imageId) || !/^[a-f0-9]{64}$/.test(bindings.imageDigest) || identity.imageDigest!==bindings.imageDigest)throw new Error("Invalid frozen image or workspace");
 if(![bindings.containerStorage.graphRoot,bindings.containerStorage.runRoot,bindings.containerStorage.xdgRuntimeDir].every(value=>path.isAbsolute(value)))throw new Error("Invalid pinned container storage");
 if(bindings.nativeProfileSha256!==identity.nativeProfileSha256 || !Number.isFinite(bindings.referenceScale) || bindings.referenceScale<=0 || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(bindings.substrate))throw new Error("Invalid frozen physical profile");
 for(const value of [bindings.lefWriterPath,bindings.modelVariantScriptPath,bindings.pvScriptPath,bindings.pexScriptPath,bindings.charBridgeScriptPath,bindings.drcDeckPath,bindings.feolDeckPath,bindings.lvsDeckPath,bindings.klayoutPath]) if(!path.isAbsolute(value))throw new Error("Native asset paths must be server configured");
 const configs=wanted[stage].map(id=>{const tool=tools.find(x=>x.toolId===id && x.enabled && x.executablePath && path.isAbsolute(x.executablePath));if(!tool)throw new Error("Missing configured native tool: "+id);return tool;});
 const make=(id:string,name:string,tool:ToolConfigurationSnapshotV1,argv:string[],expectedOutputs:string[]):PlannedStepV1=>({id,name,description:"Frozen research cell workflow native step",required:true,weight:1,inputRoles:[],outputRoles:[],process:{toolConfigurationId:tool.id,executableDisplay:tool.executablePath!,argv,cwdRelative:".",environmentNames:[],timeoutSeconds:tool.timeoutSeconds,expectedOutputs}});
 let steps:PlannedStepV1[];
 if(stage==="generate" && bindings.derivative){
  steps=buildDerivativeGenerationPlan({identity,binding:bindings.derivative.binding,parsed:bindings.derivative.parsed,workspace,containerStorage:bindings.containerStorage,imageId:bindings.imageId,toolConfigurationId:configs[0].id,timeoutSeconds:Math.max(120,Math.min(1800,configs[0].timeoutSeconds))}).steps;
 }
 else if(stage==="generate" && bindings.retainedLayout){
  const host=tools.find(x=>x.toolId==="acg-cellgen-host" && x.enabled && x.executablePath && path.isAbsolute(x.executablePath));
  if(!host)throw new Error("Missing configured host layout tool: acg-cellgen-host");
  steps=buildRetainedLayoutPlan({identity,binding:bindings.retainedLayout,workspace,toolConfigurationId:host.id,executablePath:host.executablePath!,timeoutSeconds:host.timeoutSeconds}).steps;
 }
 else if(stage==="generate") steps=[make("generate","Generate cell layout",configs[0],["--root",bindings.containerStorage.graphRoot,"--runroot",bindings.containerStorage.runRoot,"run","--rm","--memory","16g","--memory-swap","16g","--pids-limit","512","--network=none","--userns=keep-id","--user",`${process.getuid?.() ?? -1}:${process.getgid?.() ?? -1}`,"--volume",`${workspace}:/work:rw`,`sha256:${bindings.imageId}`,"/opt/acg/bin/autocell","--config",(identity.controls.pin_access_count==="supported"?"/work/input/generation-access-config.json":"/work/input/generation-config.json"),"--rules","/work/input/rules.json","--netlist","/work/input/cell.sp","--output","/work/output/generation"],[])];
 else if(stage==="model-variant") steps=[make("model-variant","Build model variant",configs[0],["input/model-variant.py","--source","input/model-source","--inventory","input/model-inventory.json","--inventory-sha256",identity.sourceHashes.modelSourceInventory || "","--scale",String(identity.variables.vth0Scale),"--output","output/model-variant"],["output/model-variant/variant-manifest.json"])];
 else if(stage==="lef") steps=[make("lef","Write research LEF",configs[0],["--root",bindings.containerStorage.graphRoot,"--runroot",bindings.containerStorage.runRoot,"run","--rm","--memory","16g","--memory-swap","16g","--pids-limit","512","--network=none","--userns=keep-id","--user",`${process.getuid?.() ?? -1}:${process.getgid?.() ?? -1}`,"--volume",`${workspace}:/work:rw`,`sha256:${bindings.imageId}`,"/usr/bin/klayout","-b","-r","/work/input/lef-writer.py","-rd","request=/work/input/lef-request.json"],["output/lef/cell.lef","output/lef/evidence.json"])];
 else if(stage==="pv") {
  if(layoutTop && !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(layoutTop))throw new Error("Invalid PV layout top");
  if(identity.profile!=="sky130-legacy")throw new Error("GF180 native PV plan is not yet verified");
  if(!bindings.pdkRoot || !path.isAbsolute(bindings.pdkRoot))throw new Error("Frozen PDK root required");
  steps=[make("pv","Run physical verification",configs[0],["--root",bindings.containerStorage.graphRoot,"--runroot",bindings.containerStorage.runRoot,"run","--rm","--memory","16g","--memory-swap","16g","--pids-limit","512","--network=none","--userns=keep-id","--user",`${process.getuid?.() ?? -1}:${process.getgid?.() ?? -1}`,"--volume",`${workspace}:/work:rw`,"--volume",`${bindings.pdkRoot}:/pdk:ro`,`sha256:${bindings.imageId}`,"/usr/bin/python3","/work/input/pv_sky130.py","--gds","/work/input/cell.gds","--netlist","/work/input/cell.sp","--topcell",layoutTop ?? identity.cellName,"--run-dir","/work/output/pv","--drc-deck","/pdk/libs.tech/klayout/drc/sky130A_mr.drc","--feol-deck","/work/input/decks/sky130A-feol.lydrc","--lvs-deck",identity.sourceHashes.pvParallelLvsDeck?"/work/input/decks/sky130-reference-parallel.lvs":"/pdk/libs.tech/klayout/lvs/sky130.lvs","--klayout","/usr/bin/klayout","--reference-scale",String(bindings.referenceScale),"--substrate",bindings.substrate,"--timeout-seconds","180"],["output/pv/pv_summary.json"])];
 } else if(charCategory==="sequential"){
  if(!bindings.sequentialProducer || !/^[a-f0-9]{64}$/.test(bindings.sequentialProducer.sha256) || !path.isAbsolute(bindings.sequentialProducer.path))throw new Error("Sequential characterization binding is not configured");
  steps=[make("char-bridge","Assemble declared sequential characterization",configs[1],[bindings.sequentialProducer.path,"--input","work/char-request.json","--output","output/acg-char-bridge"],["output/acg-char-bridge/result.json","output/acg-char-bridge/candidate.lib","output/acg-char-bridge/manifest.json"])];
 } else if(charCategory==="transparent-latch"){
  if(!bindings.latchProducer || !/^[a-f0-9]{64}$/.test(bindings.latchProducer.sha256) || !path.isAbsolute(bindings.latchProducer.path))throw new Error("Transparent latch characterization binding is not configured");
  steps=[make("char-bridge","Assemble declared latch characterization",configs[1],[bindings.latchProducer.path,"--input","work/char-request.json","--output","output/acg-char-bridge"],["output/acg-char-bridge/result.json","output/acg-char-bridge/candidate.lib","output/acg-char-bridge/manifest.json"])];
 } else {
  // Zero-input catalog cells dispatch to the static-tie producer; all other cells keep char_bridge.py.
  const staticTie=charCategory==="static-tie";
  if(staticTie && (!bindings.staticChar || !/^[a-f0-9]{64}$/.test(bindings.staticChar.sha256)))throw new Error("Static characterization binding is not configured");
  const stageStatic=staticTie && path.dirname(bindings.staticChar!.path)!==path.dirname(bindings.charBridgeScriptPath);
  const charScript=stageStatic ? path.join(workspace,'work/static-runtime/acg_cellgen/static_char.py')
    : staticTie ? bindings.staticChar!.path : bindings.charBridgeScriptPath;
  if(!charScript || !path.isAbsolute(charScript))throw new Error("Native asset paths must be server configured");
  // Reserve time for the reference run and both direct transitions within the step deadline.
  const trialTimeout = charCategory === "combinational" ? Math.floor(configs[1].timeoutSeconds / 3) : 600;
  steps=[make("pex","Extract distributed RC",configs[0],[bindings.pexScriptPath,"--input","work/pex-request.json","--output","output/pex","--timeout","120"],["output/pex/extracted.rc.spice","output/pex/extraction-evidence.json"]),make("char-bridge","Compare characterization",configs[1],[charScript,"--input","work/char-request.json","--output","output/acg-char-bridge","--timeout",String(trialTimeout)],["output/acg-char-bridge/result.json"])];
 }
 if(stage==="generate" && identity.controls.tx_arrangement==="supported") {
  if(identity.profile!=="sky130-legacy" || identity.cellName!=="sky130_fd_sc_hd__nand2_2" || identity.variables.cell_height_tracks!==9)throw new Error("Unsupported arrangement replay topology/profile/height");
  steps[0].process!.argv.push("--placement-input","/work/input/arrangement-replay.json","--placement-output","/work/output/arrangement-placement.json");
 }
 // The limited M02 service and rootless Podman must share the same systemd slice.
 if (process.env.M02_CAMPAIGN_SLICE === "m02campaign.slice") {
  for (const step of steps) {
   const invocation = step.process;
   if (invocation?.executableDisplay !== "/usr/bin/podman") continue;
   const args = invocation.argv;
   const run = args.indexOf("run");
   if (run < 0) throw new Error("Expected Podman run for the M02 campaign");
   const disabled = args.indexOf("--cgroups=disabled");
   if (disabled >= 0) args.splice(disabled, 1);
   args.splice(run + 1, 0, "--cgroup-parent=m02campaign.slice");
  }
 }
 for(const step of steps)if(!step.process || !Number.isInteger(step.process.timeoutSeconds) || step.process.timeoutSeconds<=0 || step.process.timeoutSeconds>3600 || (step.id==="char-bridge" && step.process.timeoutSeconds<1800))throw new Error("Invalid bounded native timeout");
 return {schemaVersion:"eda.job-plan.v1",capabilityVersion:"acg.cellgen.native.v1",steps,sweep:null,warnings:["Research results are not foundry signoff."]};
}
