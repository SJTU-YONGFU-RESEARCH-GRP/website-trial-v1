import {verifyRoutedAccessForCount} from './experimentalCatalog.ts';
import { verifyDffPowerComparison, verifyDffQuietComparison } from './sequentialChar.ts';
import { latchPairedFiles, verifyLatchComparison } from './latchChar.ts';
import {verifyMeasuredRowGeometry} from './retainedLayoutConfig.ts';
import { createHash } from "node:crypto";
import type { AcgCellgenIdentity } from "../../../shared/contracts/acgCellgen.ts";
import type { AcgPairFile } from "../../../shared/contracts/acgPairedIbex.ts";
import type { DtcoPipelineArtifactRef } from "../../../shared/contracts/dtcoPipeline.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { verifiedPipelineArtifact } from "../dtco/preparedModuleJob.ts";
import { verifiedFile } from "./diagnosticConfig.ts";
import { loadAcgNativeProfile } from "./nativeProfile.ts";
import { validateIdentity, validateBridge } from "./contracts.ts";
import { parseNativeAccessProfile, deriveNativeAccessConfig, validateNativeAccessSidecar } from "./nativeAccess.ts";
import { AcgWorkflowRepository } from "./workflowRepository.ts";

const stages = [["generate","acg-cellgen","acg-cellgen"],["model-variant","acg-model-variant","acg-model-variant"],["lef","acg-lef-writer","acg-lef-writer"],["pv","acg-pv","acg-pv-sky130"],["char-bridge","acg-char-bridge","acg-char-bridge"]] as const;
const canonical=(v:unknown):string=>Array.isArray(v)?`[${v.map(canonical).join(",")}]`:v&&typeof v==="object"?`{${Object.keys(v).sort().map(k=>`${JSON.stringify(k)}:${canonical((v as Record<string,unknown>)[k])}`).join(",")}}`:JSON.stringify(v);
const hash=(v:Buffer|string)=>createHash("sha256").update(v).digest("hex");
// This restricted canonical form agrees with Python json.dumps(sort_keys=True, separators=(",", ":")):
// reject non-ASCII and non-integer numbers rather than guessing cross-language representations.
export function nativeAccessNormalizedSha256(value:unknown, raw:string):string {
 for(const token of raw.matchAll(/"(?:\\.|[^"\\])*"|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/g)){const t=token[0];if(!t.startsWith('"') && !/^-?(?:0|[1-9][0-9]*)$/.test(t))throw Error("Unsupported native access JSON number syntax");}
 const check=(v:unknown):void=>{if(typeof v==="string"){if(!/^[\x20-\x7e]*$/.test(v))throw Error("Unsupported native access JSON string");}else if(typeof v==="number"){if(!Number.isSafeInteger(v))throw Error("Unsupported native access JSON number");}else if(Array.isArray(v))v.forEach(check);else if(v && typeof v==="object")for(const [k,x] of Object.entries(v)){check(k);check(x);}else if(v!==null && typeof v!=="boolean")throw Error("Unsupported native access JSON value");};
 check(value);return hash(canonical(value));
}
const sha=(v:unknown):v is string=>typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
const object=(v:unknown):v is Record<string,unknown>=>!!v && typeof v==="object" && !Array.isArray(v);
export interface CandidateWorkflowCellInput {
 pairedEventPower?:true;
 workflowId:string; snapshotSha256:string; configSha256:string; catalogSha256?:string;
 identity:AcgCellgenIdentity; masterName:string; gds:AcgPairFile; lef:AcgPairFile; liberty:AcgPairFile;
 nativeAccess?: {sidecar:AcgPairFile; normalizedSha256:string; count:1|2; phase:0|1; profile:AcgPairFile; generationConfig:AcgPairFile; source:AcgPairFile};
 evidence:{generation:AcgPairFile;generationVerification?:AcgPairFile;lefEvidence:AcgPairFile;pv:AcgPairFile;characterization:AcgPairFile;modelVariant:AcgPairFile;modelFiles?:AcgPairFile[];directLiberty?:AcgPairFile;independentLiberty?:AcgPairFile;pathComparison?:AcgPairFile;charManifest?:AcgPairFile;extractedNetlist?:AcgPairFile;extractionEvidence?:AcgPairFile;extractionGeometry?:AcgPairFile;drcReports:AcgPairFile[]};
 stages:Array<{kind:string;moduleId:string;jobId:string;resultId:string;parserId:string;artifacts:DtcoPipelineArtifactRef[]}>;
}
export interface CandidateWorkflowInputs {
 schemaVersion:"acg.candidate-workflow-inputs.v1";ownerId:string;
 profile:AcgCellgenIdentity["profile"];variables:AcgCellgenIdentity["variables"];
 imageDigest:string;nativeProfileSha256:string|null;cells:CandidateWorkflowCellInput[];
 diagnostic:true;qualified:false;unappliedControls?:string[];
}
/** Conservative single-cell text inventory, parsed only from verified bytes. Assembly replays its own grammar. */
function masterName(liberty:Buffer,lef:Buffer):string {
 const clean=(s:string)=>s.replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g," ");
 const tokens=clean(liberty.toString("utf8")).match(/"(?:\\.|[^"\\])*"|[A-Za-z_][A-Za-z0-9_$]*|[^\s]/g)??[];
 const names:string[]=[];let depth=0,libraries=0;
 for(let i=0;i<tokens.length;i++){
  const token=tokens[i];if(depth===0 && token==="library" && tokens[i+1]==="(")libraries++;
  if(depth===1 && token==="cell" && tokens[i+1]==="(" && tokens[i+3]===")" && tokens[i+4]==="{"){
   const raw=tokens[i+2]!,name=raw.startsWith('"')?JSON.parse(raw) as string:raw;
   if(!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(name))throw new Error("Unsupported candidate master name");names.push(name);
  }
  if(token==="{")depth++;else if(token==="}")depth--;if(depth<0)throw new Error("Invalid Liberty nesting");
 }
 if(depth!==0 || libraries!==1)throw new Error("One complete candidate Liberty library required");
 const macros=[...clean(lef.toString("utf8")).replace(/#[^\n]*/g," ").matchAll(/^\s*MACRO\s+([A-Za-z_][A-Za-z0-9_$]*)\s*$/gm)].map(m=>m[1]);
 if(names.length!==1 || macros.length!==1 || names[0]!==macros[0])throw new Error("Candidate Liberty cell and LEF MACRO must identify one matching master");
 return names[0]!;
}
/** Read-only diagnostic assembly inputs. This never registers cells or confers qualification. */
export type ResearchWorkflowInputs=Omit<CandidateWorkflowInputs,'imageDigest'> & {imageDigest:string|null};
type ProfileRefs=Readonly<Record<string,AcgPairFile>>;
export function resolveCandidateWorkflowInputs(repos:Repositories,storage:StorageService,ownerId:string,workflowIds:string[],nativeProfiles?:ProfileRefs):Promise<CandidateWorkflowInputs>;
export function resolveCandidateWorkflowInputs(repos:Repositories,storage:StorageService,ownerId:string,workflowIds:string[],nativeProfiles:ProfileRefs|undefined,mode:'research-library'):Promise<ResearchWorkflowInputs>;
export async function resolveCandidateWorkflowInputs(repos:Repositories,storage:StorageService,ownerId:string,workflowIds:string[],nativeProfiles:ProfileRefs={},mode?:'research-library'):Promise<ResearchWorkflowInputs> {
 const authorize=()=>{const u=repos.users.get(ownerId);if(!u?.enabled || u.deletedAt || !u.allowedModules.includes("acg") || !u.allowedModules.includes("dtco"))throw new Error("ACG and DTCO authorization required");};
 authorize();
 if(!Array.isArray(workflowIds) || !workflowIds.length || workflowIds.length>64 || workflowIds.some(id=>typeof id!=="string" || !id || id.length>128) || new Set(workflowIds).size!==workflowIds.length)throw new Error("Unique workflow IDs required");
 const inputFiles:Array<{path:string;sha256:string;relativePath:string}>=[];
 const repo=new AcgWorkflowRepository(repos),fences:Array<()=>void>=[],files:Array<{ref:DtcoPipelineArtifactRef;file:AcgPairFile}>=[],cells:CandidateWorkflowCellInput[]=[];
 const unappliedControls=new Set<string>();
 const seenCells=new Set<string>(),seenMasters=new Set<string>(),seenArtifacts=new Set<string>();
 let common:string|undefined, sharedTechnology:string|undefined;
 let mixed=false;
 for(const workflowId of workflowIds){
  const workflow=repo.get(ownerId,workflowId),rows=repo.stages(ownerId,workflowId);
  if(!workflow || workflow.status!=="awaiting-qualification" || workflow.cancel_requested || rows.length!==5)throw new Error("Complete owner workflow awaiting qualification required");
  const snapshotText=String(workflow.identity_json),snapshot:unknown=JSON.parse(snapshotText);
  if(hash(snapshotText)!==workflow.snapshot_sha256 || !object(snapshot) || !sha(snapshot.configSha256) || (snapshot.catalogSha256!==undefined && !sha(snapshot.catalogSha256)) || Object.keys(snapshot).some(k=>!["identity","configSha256","catalogSha256"].includes(k)))throw new Error("Invalid workflow snapshot");
  validateIdentity(snapshot.identity);const identity=snapshot.identity as AcgCellgenIdentity;
  for(const key of ["pdkInventory","pvDriver","pvTopCheck","pvFeolDeck","lefWriter","lefLayerMap","lefProfile","modelSourceInventory","modelVariantWriter","generationRules"])if(!sha(identity.sourceHashes[key]))throw new Error("Missing common technology/tool source: "+key);
  // Per-cell generation details are not library-global context: the netlist and generation config differ per cell, the
  // `lefProfile` describes the cell's own LEF geometry, and the derivative provenance keys only exist for
  // source-derivative cells. A library that mixes native-mr and native-derivative cells still shares profile,
  // variables, image, controls and the tool/technology sources checked below.
  const perCellSourceKeys=["netlist","generationConfig","generationRules","lefProfile","lefLayerMap","lefCompositeBoundary","gds","lef","lefEvidence","pv","pex","extractionEvidence","liberty","retainedLayoutProducer","retainedLayoutRequest","derivativeProducer","derivativeRequest","parentGds","parentNetlist","parentLef","layerMapSource"];
  const signature=canonical({profile:identity.profile,variables:identity.variables,imageDigest:identity.imageDigest,controls:identity.controls,sourceHashes:Object.fromEntries(Object.entries(identity.sourceHashes).filter(([k])=>!perCellSourceKeys.includes(k)))});
  if(common!==undefined && common!==signature){
   if(!mode)throw new Error("Mixed technology, variables or native profile configuration");
   mixed=true;
  }
  common=signature;
  if(mode){
   const local=new Set([...perCellSourceKeys,'nativeAccessSource','nativeAccessProfile','lefWriter']);
   const {pin_access_count:countControl,pin_offset_phase:phaseControl,...sharedControls}=identity.controls;
   const shared=canonical({profile:identity.profile,variables:identity.variables,sharedControls,catalog:snapshot.catalogSha256,
    sourceHashes:Object.fromEntries(Object.entries(identity.sourceHashes).filter(([key])=>!local.has(key)))});
   if(sharedTechnology!==undefined && sharedTechnology!==shared)throw Error('Research library technology or catalog differs');
   sharedTechnology=shared;
  }
  if(seenCells.has(identity.cellName))throw new Error("Duplicate candidate cell");seenCells.add(identity.cellName);
  const initial=canonical({workflow,rows});fences.push(()=>{if(canonical({workflow:repo.get(ownerId,workflowId),rows:repo.stages(ownerId,workflowId)})!==initial)throw new Error("Workflow changed during input verification");});
  const byRole=new Map<string,Array<{file:AcgPairFile;bytes:Buffer}>>(),provenance:CandidateWorkflowCellInput["stages"]=[];
  for(let i=0;i<stages.length;i++){
   const [kind,moduleId,defaultParser]=stages[i]!,row=rows[i]!;
   if(row.ordinal!==i || row.kind!==kind || row.module_id!==moduleId || row.status!=="succeeded" || typeof row.job_id!=="string")throw new Error("All five workflow stages must have succeeded");
   const job=repos.jobs.get(row.job_id),parserId=kind==="pv" && identity.profile==="gf180-strict"?"acg-pv":defaultParser;
   if(!job || job.ownerId!==ownerId || job.moduleId!==moduleId || job.status!=="succeeded" || !job.resultId || repos.jobs.isCancelRequested(job.id))throw new Error("Invalid stage job");
   const result=repos.results.get(moduleId,job.resultId,ownerId,false);
   if(!result || result.id!==job.resultId || result.ownerId!==ownerId || result.moduleId!==moduleId || result.lifecycle!=="private" || result.provenance.origin!=="computed" || result.provenance.ownerId!==ownerId || result.provenance.jobId!==job.id || result.provenance.parserId!==parserId)throw new Error("Unexpected stage result or parser");
   if(kind==='generate'){const data=result.data as Record<string,unknown>;if(Array.isArray(data?.unappliedControls))for(const control of data.unappliedControls){if(typeof control!=='string'||!['cell_height_tracks','pin_access_count','pin_offset_phase','tx_arrangement','vth0Scale'].includes(control))throw Error('Invalid unapplied control inventory');unappliedControls.add(control);}}
   const state=canonical({job,result});fences.push(()=>{if(repos.jobs.isCancelRequested(job.id) || canonical({job:repos.jobs.get(job.id),result:repos.results.get(moduleId,job.resultId!,ownerId,false)})!==state)throw new Error("Stage producer changed during verification");});
   const refs:unknown=JSON.parse(String(row.artifacts_json));if(!Array.isArray(refs) || !refs.length || refs.length>32)throw new Error("Missing stage artifacts");
   const roles:string[]=[];
   for(const raw of refs){
    if(!object(raw) || typeof raw.artifactId!=="string" || raw.sourceJobId!==job.id || raw.resultId!==job.resultId || typeof raw.relativePath!=="string" || !sha(raw.sha256) || !Number.isSafeInteger(raw.sizeBytes) || Number(raw.sizeBytes)<=0)throw new Error("Invalid stage artifact reference");
    const ref=raw as unknown as DtcoPipelineArtifactRef,artifact=repos.artifacts.get(ref.artifactId);
    if(seenArtifacts.has(ref.artifactId) || !artifact || artifact.ownerId!==ownerId || artifact.moduleId!==moduleId || artifact.visibility!=="private")throw new Error("Artifact ownership or module differs");seenArtifacts.add(ref.artifactId);
    const artifactState=canonical(artifact);fences.push(()=>{if(canonical(repos.artifacts.get(ref.artifactId))!==artifactState)throw new Error("Artifact metadata changed during verification");});
    const bytes=await verifiedPipelineArtifact(repos,storage,ownerId,ref),file={path:await storage.resolveExisting(ref.relativePath),sha256:ref.sha256};
    files.push({ref,file});roles.push(artifact.role);const values=byRole.get(artifact.role)??[];values.push({file,bytes});byRole.set(artifact.role,values);
   }
   const access=identity.controls.pin_access_count==="supported" || identity.controls.pin_offset_phase==="supported";
   if(access && (identity.controls.pin_access_count!=="supported" || identity.controls.pin_offset_phase!=="supported"))throw Error("Incomplete native access controls");
   const required=kind==="generate"?["generation","gds",...(access?["native-access"]:[]),...(identity.controls.tx_arrangement==="supported"?["arrangement-placement"]:[])]:kind==="model-variant"?["modelVariant"]:kind==="lef"?["lef","lefEvidence"]:kind==="pv"?(identity.profile==="gf180-strict"?["pv","drc-report"]:["pv","drc-report","drc-report"]):["characterization","liberty"];
   for(const role of required){const n=roles.indexOf(role);if(n<0)throw new Error("Missing required stage artifact: "+role);roles.splice(n,1);}
   if(kind==='generate'&&roles.includes('generation-verification'))roles.splice(roles.indexOf('generation-verification'),1);
   if(kind==='char-bridge')for(const role of ['independentLiberty','pathComparison','extractionGeometry','directLiberty','charManifest','extractedNetlist','extractionEvidence']){const n=roles.indexOf(role);if(n>=0)roles.splice(n,1);}
   if(kind==='model-variant')while(roles.includes('modelFile'))roles.splice(roles.indexOf('modelFile'),1);
   if(roles.length)throw new Error("Unexpected stage artifact role");
   provenance.push({kind,moduleId,jobId:job.id,resultId:job.resultId,parserId,artifacts:refs as DtcoPipelineArtifactRef[]});
  }
  const one=(role:string)=>{const a=byRole.get(role);if(a?.length!==1)throw new Error("Ambiguous candidate artifact: "+role);return a[0]!;};
  const generation=JSON.parse(one("generation").bytes.toString("utf8")),lefEvidence=JSON.parse(one("lefEvidence").bytes.toString("utf8")),characterization=JSON.parse(one("characterization").bytes.toString("utf8"));
  const master=masterName(one("liberty").bytes,one("lef").bytes);
  let nativeAccess:CandidateWorkflowCellInput["nativeAccess"];
  if(identity.controls.pin_access_count==="supported"){
   const job=repos.jobs.get(provenance[0]!.jobId)!;
   if(job.workspaceRelativePath!==`jobs/${job.id}`)throw Error("Unexpected generation workspace");
   const readInput=async(name:string,expected?:string)=>{const entries=job.inputManifest.files.filter(f=>f.relativePath===name);if(entries.length!==1 || (expected && entries[0]!.sha256!==expected))throw Error("Missing or unbound native access input: "+name);const relativePath=`${job.workspaceRelativePath}/input/${name}`,resolved=await storage.resolveExisting(relativePath),ref={path:resolved,sha256:entries[0]!.sha256};const bytes=await verifiedFile(ref,16*1024*1024);inputFiles.push({...ref,relativePath});return {ref,bytes};};
   const profile=await readInput("native-access-profile.json",identity.sourceHashes.nativeAccessProfile),source=await readInput("native-access-source",identity.sourceHashes.nativeAccessSource),config=await readInput("generation-access-config.json"),base=await readInput("generation-config.json",identity.sourceHashes.generationConfig);
   const parsed=parseNativeAccessProfile(profile.bytes,identity);if(!config.bytes.equals(deriveNativeAccessConfig(base.bytes,parsed)))throw Error("Native access configuration differs");
   const sidecar=one("native-access");validateNativeAccessSidecar(sidecar.bytes,master,parsed);
   nativeAccess={sidecar:sidecar.file,normalizedSha256:nativeAccessNormalizedSha256(JSON.parse(sidecar.bytes.toString("utf8")),sidecar.bytes.toString("utf8")),count:parsed.count,phase:parsed.phase,profile:profile.ref,generationConfig:config.ref,source:source.ref};
  }
  let verificationReport:Record<string,unknown>|null=null;
  const verification=byRole.get('generation-verification');
  if(verification){if(verification.length!==1)throw Error('Ambiguous generation verification');const report=JSON.parse(verification[0]!.bytes.toString('utf8')) as Record<string,unknown>;if(report.hard_gate_pass!==true)throw Error('Generation verification hard gate failed');verificationReport=report;}
  if(generation.schemaVersion==="acg.cellgen.evidence.v1"){
   if(canonical(generation.identity)!==canonical(identity)||generation.gdsSha256!==one("gds").file.sha256)throw Error("Generation identity or GDS differs");
  }else{
   if(generation.schema_version!==1||generation.mode!=='routed'||generation.topcell!==master||!verification)throw Error('Routed generation manifest or verification differs');
   const job=repos.jobs.get(provenance[0]!.jobId)!;
   if(canonical(job.parameters.acgCellgenIdentity)!==canonical(identity))throw Error('Generation producer identity differs');
   // Source-derivative generation is routed geometry plus a declared, non-native provenance/verification record.
   if(identity.sourceHashes.derivativeProducer){
    const generationProvenance=generation.provenance as Record<string,unknown>|undefined;
    if(!generationProvenance || generationProvenance.nativeGeneration!==false || generationProvenance.producerSchema!=='acg.source-derivative.v1' || generationProvenance.parentGdsSha256!==identity.sourceHashes.parentGds)throw Error('Derivative generation manifest provenance differs');
    const report=verificationReport;
    if(!report || report.schemaVersion!=='acg.source-derivative-verification.v1' || report.mode!=='source-derivative' || report.master!==identity.cellName || report.nativeGeneration!==false || report.nativePvRun!==false || report.nativeSimulationRun!==false)throw Error('Derivative generation verification differs');
    const audits=report.audits as Record<string,unknown>|undefined;
    if(!audits || audits.exactParentPlusBridge!==true || audits.intendedAAndSupplyM1Joined!==true || audits.outputAndOppositeSupplyDisjoint!==true || audits.serializedRecordParity!==true)throw Error('Derivative generation verification audits differ');
    }else if(identity.sourceHashes.retainedLayoutProducer){
     checkRetainedLayoutGeneration(generation,verificationReport,identity,one("gds").file.sha256);
    }
  }
  let expectedSubckt=identity.cellName;
  if(identity.sourceHashes.retainedLayoutProducer && lefEvidence.subckt!==identity.cellName){
   const ref=nativeProfiles[identity.nativeProfileSha256];
   if(!ref || ref.sha256!==identity.nativeProfileSha256)throw Error('Retained layout subcircuit profile required');
   const profile=JSON.parse((await verifiedFile(ref,1024*1024)).toString('utf8'));
   if(profile.schemaVersion!=='acg.retained-layout-profile.v1' || profile.cell?.master!==master || identity.cellName!==master ||
      typeof profile.cell.subckt!=='string' || profile.sourceHashes?.netlist!==identity.sourceHashes.netlist ||
      verificationReport?.subckt!==profile.cell.subckt)throw Error('Retained layout subcircuit binding differs');
   expectedSubckt=profile.cell.subckt;
  }
  if(lefEvidence.schemaVersion!=="acg.lef.evidence.v1" || lefEvidence.topcell!==master || lefEvidence.subckt!==expectedSubckt || lefEvidence.lefSha256!==one("lef").file.sha256 || lefEvidence.manifestSha256!==one("generation").file.sha256 || lefEvidence.netlistSha256!==identity.sourceHashes.netlist)throw new Error("LEF source evidence differs");
  // Declared retained layouts may publish a normalized GDS whose exact flat translation is the GDS the LEF evidence
  // was produced from, so the declared-layout branch does not require the LEF-evidence GDS hash to equal the artifact.
  if(!identity.sourceHashes.retainedLayoutProducer && lefEvidence.gdsSha256!==one("gds").file.sha256)throw new Error("LEF source evidence differs");
  if(characterization.schemaVersion==='acg.dff-char-result.v1'){
   checkDffDeclaredCharacterization(characterization,one("liberty").file.sha256,identity.cellName,master);
  }else if(characterization.schemaVersion==='acg.latch-char-result.v1'){
   checkLatchDeclaredCharacterization(characterization,one("liberty").file.sha256);
  }else if(characterization.schemaVersion==='acg.declared-static-char.v1'){
   // Explicit declared static-tie document: declared/accepted/PASS, constant function + PG pins, real leakage/PEX/PV-LVS
   // evidence references (bytes re-verified) and declared/qualification disclosures.
   const declared=checkDeclaredStaticCharacterization(characterization,one("liberty").file.sha256,master,undefined,identity.cellName);
   await verifyDeclaredStaticCharacterizationEvidence(characterization,one("liberty").file.sha256,master,undefined,{
    gdsSha256:one("gds").file.sha256,
    ...(byRole.has("extractedNetlist")?{extractedNetlistSha256:one("extractedNetlist").file.sha256}:{}),
    ...(byRole.has("extractionEvidence")?{extractionEvidenceSha256:one("extractionEvidence").file.sha256}:{}),
   });
   checkDeclaredStaticPvEvidence(JSON.parse(one("pv").bytes.toString("utf8")),[master,identity.cellName],[declared.ports.output,declared.ports.power,declared.ports.ground]);
  }else if(identity.sourceHashes.retainedLayoutProducer && characterization.schemaVersion==='acg.char-bridge-result.v1'){
   // The verified retained-layout profile selects combinational or static characterization checks.
   validateBridge(characterization);
   const profileRef=nativeProfiles[identity.nativeProfileSha256];
   const profile=profileRef && profileRef.sha256===identity.nativeProfileSha256
    ? JSON.parse((await verifiedFile(profileRef,1024*1024)).toString('utf8')) : null;
   const combinational=profile?.schemaVersion==='acg.retained-layout-profile.v1' && profile.cell?.charCategory==='combinational';
   if(combinational){
    const artifacts=characterization.artifacts as Record<string,{sha256?:unknown}|undefined>;
    if(profile.profile!==identity.profile || profile.cell.master!==master || profile.cell.subckt!==expectedSubckt || profile.cell.height!==identity.variables.cell_height_tracks
      || characterization.accepted!==true || characterization.code!=='PASS' || artifacts.gds?.sha256!==one("gds").file.sha256
      || artifacts.scanLibcharLiberty?.sha256!==one("liberty").file.sha256)throw Error('Retained combinational characterization binding differs');
    for(const role of ['directLiberty','charManifest','extractedNetlist','extractionEvidence'])one(role);
   }else{
    const declared=checkStaticDeclaredBridge(characterization,one("liberty").file.sha256,master);
    const artifacts=characterization.artifacts as Record<string,unknown>;
    if((artifacts.gds as {sha256?:unknown}|undefined)?.sha256!==one("gds").file.sha256)throw new Error("Declared static bridge GDS binding differs");
    checkDeclaredStaticPvEvidence(JSON.parse(one("pv").bytes.toString("utf8")),[master,identity.cellName],[declared.ports.output,declared.ports.power,declared.ports.ground]);
   }
  }else if(characterization.schemaVersion!=="acg.char-bridge-result.v1" || characterization.artifacts?.gds?.sha256!==one("gds").file.sha256 || characterization.artifacts?.scanLibcharLiberty?.sha256!==one("liberty").file.sha256)throw new Error("Characterization source evidence differs");
  const charRoles=['directLiberty','charManifest','extractedNetlist','extractionEvidence'] as const;
  const declaredSequential = characterization.schemaVersion==='acg.dff-char-result.v1' || characterization.schemaVersion==='acg.latch-char-result.v1';
  if(byRole.has('extractionGeometry') && (!declaredSequential || !byRole.has('extractionEvidence')))throw Error('Unexpected extraction geometry evidence');
  if (byRole.has('pathComparison') || byRole.has('independentLiberty') || characterization.pairedViews) {
   if(!declaredSequential || characterization.pairedViews!==true)throw Error('Unexpected paired sequential views');
   const hashes=Object.fromEntries(latchPairedFiles.map(([role])=>[role,one(role).file.sha256]));
   const manifest=JSON.parse(one('charManifest').bytes.toString('utf8')), comparison=JSON.parse(one('pathComparison').bytes.toString('utf8'));
   if(characterization.schemaVersion==='acg.dff-char-result.v1') {
    verifyDffQuietComparison(manifest,comparison,characterization.measurement,manifest.measurementSources?.selectedQuiet,characterization.function);
    verifyDffPowerComparison(manifest,comparison,hashes,characterization.request.sha256,master,characterization.function,
      characterization.measurement?.pairedEventPower?.source,one('liberty').file.sha256);
   } else verifyLatchComparison(manifest,comparison,hashes,characterization.request.sha256);
  }
  if(declaredSequential && charRoles.some(role=>byRole.has(role))){
   if(!identity.sourceHashes.retainedLayoutProducer || (byRole.has('directLiberty') && !characterization.pairedViews))throw Error('Unexpected declared sequential qualification attachments');
   if(byRole.has('charManifest')){
    const published=one('charManifest'),document=JSON.parse(published.bytes.toString('utf8'));
    const schema=characterization.schemaVersion==='acg.dff-char-result.v1'?'acg.dff-producer-manifest.v1':'acg.latch-producer-manifest.v1';
    if(document.schemaVersion!==schema || characterization.manifest?.sha256!==published.file.sha256
      || document.inputRequest?.sha256!==characterization.request?.sha256 || document.producer?.sha256!==characterization.producer?.sha256
      || document.outputs?.liberty?.sha256!==one('liberty').file.sha256)throw Error('Published sequential measurement manifest differs');
   }
   const netlist=one('extractedNetlist'),extraction=one('extractionEvidence');
   const proof=JSON.parse(extraction.bytes.toString('utf8'));
   if(netlist.file.sha256!==identity.sourceHashes.pex || extraction.file.sha256!==identity.sourceHashes.extractionEvidence
    || proof.schemaVersion!=='acg.extracted-spice.v1' || proof.status!=='PASS' || proof.extractionScope!=='parasitic-rc' || proof.parasiticsIncluded!==true
    || proof.extractedNetlistSha256!==netlist.file.sha256)throw Error('Declared sequential extraction binding differs');
   if(proof.gdsSha256!==identity.sourceHashes.gds || byRole.has('extractionGeometry'))
    verifyMeasuredRowGeometry(JSON.parse(one('extractionGeometry').bytes.toString('utf8')),proof.gdsSha256,identity.sourceHashes.gds!);
  }else if(charRoles.some(role=>byRole.has(role))){for(const role of charRoles)one(role);for(const [role,key] of [['directLiberty','directPathLiberty'],['charManifest','scanLibcharManifest'],['extractedNetlist','extractedNetlist'],['extractionEvidence','extractionEvidence']] as const)if(characterization.artifacts?.[key]?.sha256!==one(role).file.sha256)throw Error('Published characterization artifact differs');}
  const modelFiles=byRole.get('modelFile')??[],variant=JSON.parse(one('modelVariant').bytes.toString('utf8'));
  if(modelFiles.length||Array.isArray(variant.files)){if(!Array.isArray(variant.files)||!variant.files.length||variant.files.length!==modelFiles.length||variant.sourceInventorySha256!==identity.sourceHashes.modelSourceInventory||variant.writerSha256!==identity.sourceHashes.modelVariantWriter||Number(variant.scale)!==identity.variables.vth0Scale)throw Error('Model variant artifact inventory differs');const records=variant.files.map((f:Record<string,unknown>)=>{if(typeof f.path!=='string'||f.path.startsWith('/')||f.path.split('/').some(x=>!x||x==='.'||x==='..')||!sha(f.sha256)||!sha(f.sourceSha256))throw Error('Invalid model file provenance');return {path:f.path,sha256:f.sha256,sourceSha256:f.sourceSha256};});if(new Set(records.map((f:{path:string})=>f.path)).size!==records.length||hash(JSON.stringify(records))!==variant.closureSha256||records.map((f:{sha256:string})=>f.sha256).sort().join(',')!==modelFiles.map(f=>f.file.sha256).sort().join(','))throw Error('Model file closure differs');}
  if(seenMasters.has(master))throw new Error("Duplicate candidate master");seenMasters.add(master);
  cells.push({workflowId,...(characterization.schemaVersion==='acg.dff-char-result.v1' && characterization.pairedViews?{pairedEventPower:true as const}:{}),snapshotSha256:String(workflow.snapshot_sha256),configSha256:snapshot.configSha256,...(snapshot.catalogSha256?{catalogSha256:snapshot.catalogSha256 as string}:{}),identity,masterName:master,...(nativeAccess?{nativeAccess}:{}),gds:one("gds").file,lef:one("lef").file,liberty:one("liberty").file,evidence:{generation:one("generation").file,...(verification?{generationVerification:verification[0]!.file}:{}),lefEvidence:one("lefEvidence").file,pv:one("pv").file,characterization:one("characterization").file,modelVariant:one("modelVariant").file,...(modelFiles.length?{modelFiles:modelFiles.map(x=>x.file)}:{}),...Object.fromEntries([...charRoles,'independentLiberty','pathComparison','extractionGeometry'].filter(role=>byRole.has(role)).map(role=>[role,one(role).file])),drcReports:byRole.get("drc-report")!.map(x=>x.file)},stages:provenance});
 }
 // Different per-cell profile documents require administrator-owned proof of equivalent common metadata.
 const profileFiles:Array<{ref:AcgPairFile;bytes:Buffer}>=[];
 if(new Set(cells.map(c=>c.identity.nativeProfileSha256)).size>1){
  let profileSignature:string|undefined;
  const normalize=(value:unknown):unknown=>Array.isArray(value)?value.map(normalize):object(value)?Object.fromEntries(Object.entries(value).filter(([k])=>!(sha(value.sha256) && typeof value.path==="string" && ["path","resolved"].includes(k))).map(([k,v])=>[k,normalize(v)])):value;
  for(const cell of cells){
   const identity=cell.identity,ref=nativeProfiles[identity.nativeProfileSha256];
   if(!ref || ref.sha256!==identity.nativeProfileSha256)throw new Error("Server-owned native profile proof required");
   const bytes=await verifiedFile(ref,1024*1024);
   if(identity.sourceHashes.retainedLayoutProducer){
    // The declared retained-layout physical profile proves its own cell sources; it is not an acg.native-profile.v1
    // document and does not participate in the native-profile physical-convention comparison.
    const declared=JSON.parse(bytes.toString("utf8"));
    if(!object(declared) || declared.schemaVersion!=='acg.retained-layout-profile.v1' || declared.profile!==identity.profile || !object(declared.cell) || declared.cell.master!==identity.cellName || declared.cell.height!==identity.variables.cell_height_tracks || !object(declared.sourceHashes))throw new Error('Retained layout profile proof differs');
    for(const key of ['netlist','gds','lef','lefEvidence','pv','pex','extractionEvidence'] as const)if((declared.sourceHashes as Record<string,unknown>)[key]!==identity.sourceHashes[key])throw new Error('Retained layout profile source differs: '+key);
    profileFiles.push({ref,bytes});continue;
   }
   await loadAcgNativeProfile(ref.path,identity);
   const value=JSON.parse(bytes.toString("utf8"));
   if(!object(value.generation) || !object(value.generation.netlist) || !object(value.generation.config) || !object(value.generation.rules) || value.generation.netlist.sha256!==identity.sourceHashes.netlist || value.generation.config.sha256!==identity.sourceHashes.generationConfig || value.generation.rules.sha256!==identity.sourceHashes.generationRules)throw new Error("Native profile generation sources differ");
   const comparable={...value,generation:{...value.generation}};delete comparable.generation.netlist;delete comparable.generation.config;
   // A profile's free-text description documents the source; it is not a physical convention.
   delete comparable.description;
   const signature=canonical(normalize(comparable));if(profileSignature!==undefined && signature!==profileSignature)throw new Error("Mixed native profile physical conventions");profileSignature=signature;profileFiles.push({ref,bytes});
  }
 }
 for(const {ref,bytes} of profileFiles)if(!(await verifiedFile(ref,1024*1024)).equals(bytes))throw new Error("Native profile changed during verification");
 for(const ref of inputFiles){if(await storage.resolveExisting(ref.relativePath)!==ref.path)throw Error("Native access input path changed");await verifiedFile(ref,16*1024*1024);}
 if(mixed){
  // Phase-zero dual-contact libraries can use routed layouts for every master.
  // Each profile still has to prove both signal windows against the published geometry below.
  const allRoutedDual=cells.every(({identity,nativeAccess})=>!nativeAccess && identity.sourceHashes.retainedLayoutProducer
   && identity.variables.pin_access_count===2 && identity.variables.pin_offset_phase===0);
  if(!allRoutedDual && (!cells.some(c=>c.nativeAccess) || !cells.some(c=>c.identity.sourceHashes.retainedLayoutProducer)))
   throw Error('Mixed library requires native and routed layout sources');
  const producers=new Map<string,string>();
  for(const cell of cells){
   const id=cell.identity, v=id.variables;
   const kind=cell.nativeAccess?'native':'retained';
   const producer=canonical({imageDigest:id.imageDigest,controls:id.controls,nativeAccessProfile:id.sourceHashes.nativeAccessProfile,
    nativeAccessSource:id.sourceHashes.nativeAccessSource});
   if(producers.has(kind) && producers.get(kind)!==producer)throw Error('Mixed configuration within a library producer');
   producers.set(kind,producer);
   if(!cell.catalogSha256 || id.profile!=='sky130-legacy' || v.cell_height_tracks!==9 || v.tx_arrangement!=='fold' ||
      ![1,2].includes(v.pin_access_count) || (v.pin_offset_phase!==1 && !(v.pin_access_count===2 && v.pin_offset_phase===0)))throw Error('Unsupported mixed library architecture');
   const ev=JSON.parse((await verifiedFile(cell.evidence.lefEvidence)).toString());
   if(ev.gdsSha256!==cell.gds.sha256 || ev.lefSha256!==cell.lef.sha256 || ev.writerSha256!==id.sourceHashes.lefWriter ||
      ev.site!=='acg_sky130_research_w30_h2700' || ev.siteWidthNm!==30 || ev.siteHeightNm!==2700 || ev.rowCount!==1)
    throw Error('Mixed library LEF geometry or writer differs');
   const signals=Object.keys(ev.pinLabelCounts).filter(pin=>pin!=='VDD' && pin!=='VSS').sort();
   if(cell.nativeAccess){
    const proof=JSON.parse((await verifiedFile(cell.nativeAccess.sidecar)).toString());
    const expected=signals.flatMap(pin=>Array<string>(v.pin_access_count).fill(pin));
    if(cell.nativeAccess.count!==v.pin_access_count || cell.nativeAccess.phase!==v.pin_offset_phase ||
       canonical(proof.windows.map((w:{net:string})=>w.net).sort())!==canonical(expected))throw Error('Native signal access coverage differs');
   }else{
    const ref=nativeProfiles[id.nativeProfileSha256];
    if(!id.sourceHashes.retainedLayoutProducer || !ref || ref.sha256!==id.nativeProfileSha256)throw Error('Missing retained access profile');
    const profile=JSON.parse((await verifiedFile(ref)).toString());
    await verifyRoutedAccessForCount(v.pin_access_count,profile.routedAccess,cell.masterName,cell.gds.sha256,cell.lef.sha256,signals,v.pin_offset_phase);
   }
  }
 }
 // Streaming final byte checks precede the synchronous authority fence: later awaits cannot hide producer changes.
 for(const {ref,file} of files){const digest=await storage.digest(ref.relativePath);if(digest.sha256!==file.sha256 || digest.sizeBytes!==ref.sizeBytes || await storage.resolveExisting(ref.relativePath)!==file.path)throw new Error("Artifact bytes changed during verification");}
 authorize();for(const fence of fences)fence();
 const first=cells[0]!.identity;
 return {schemaVersion:"acg.candidate-workflow-inputs.v1",ownerId,profile:first.profile,variables:first.variables,imageDigest:new Set(cells.map(c=>c.identity.imageDigest)).size===1?first.imageDigest:null,nativeProfileSha256:new Set(cells.map(c=>c.identity.nativeProfileSha256)).size===1?first.nativeProfileSha256:null,cells,diagnostic:true,qualified:false,unappliedControls:[...unappliedControls].sort()};
}

/** Declared retained-layout generation evidence: non-native provenance plus the declared-verification hard gate. */
export function checkRetainedLayoutGeneration(generation:Record<string,unknown>,report:Record<string,unknown>|null,identity:AcgCellgenIdentity,publishedGdsSha256?:string):void{
 const provenance=generation.provenance as Record<string,unknown>|undefined;
 if(!provenance || provenance.nativeGeneration!==false || provenance.producerSchema!=='acg.retained-layout.v1')throw new Error('Declared layout manifest provenance differs');
 if(!report || report.schemaVersion!=='acg.retained-layout-verification.v1' || report.hard_gate_pass!==true || report.nativeGeneration!==false || report.master!==identity.cellName)throw new Error('Declared layout verification differs');
 const audits=report.audits as Record<string,unknown>|undefined;
 const sources=provenance.sources;
 const exactCopy=typeof publishedGdsSha256==='string' && /^[a-f0-9]{64}$/.test(publishedGdsSha256)
  && publishedGdsSha256===identity.sourceHashes.gds && object(sources) && object(sources.gds)
  && sources.gds.sha256===publishedGdsSha256 && audits?.gdsConvertedFromDeclaredSource===undefined;
 if(!audits || audits.gdsHeaderValid!==true || (!exactCopy && audits.gdsConvertedFromDeclaredSource!==true) || audits.netlistDeclaresSubckt!==true || audits.pvPass!==true || audits.lefEvidenceSubcktMatches!==true || audits.extractionScopeParasiticRcPass!==true)throw new Error('Declared layout verification audits differ');
 if(!Array.isArray(report.limitations) || !report.limitations.length)throw new Error('Declared layout limitations missing');
}
/** Declared sequential characterization: explicit declared marker, accepted PASS, measured records and the exact Liberty binding. */
export function checkDffDeclaredCharacterization(result:Record<string,unknown>,libertySha256:string,cellName:string,master:string):void{
 if(result.declared!==true || result.accepted!==true || result.code!=='PASS' || result.kind!=='declared-sequential-characterization')throw new Error('Declared sequential characterization differs');
 if(result.cellName!==cellName || result.master!==master || result.charCategory!=='sequential' || (result.function!=='DFF_RESET' && result.function!=='DFF_SET'))throw new Error('Declared sequential characterization identity differs');
 const liberty=result.liberty as Record<string,unknown>|undefined;
 if(!liberty || liberty.sha256!==libertySha256)throw new Error('Declared sequential characterization Liberty differs');
 if(typeof result.records!=='number' || !Number.isSafeInteger(result.records) || result.records<=0)throw new Error('Declared sequential characterization records differ');
 const measurement=result.measurement as Record<string,unknown>|undefined;
 if(!measurement || measurement.schemaVersion!=='acg.dff-measurement-records.v1')throw new Error('Declared sequential characterization measurement differs');
 const timing=measurement.timing as Record<string,unknown>|undefined;const setupHold=timing?.setupHold as Record<string,unknown>|undefined;
 if(!timing || !setupHold || Object.keys(setupHold).sort().join(',')!=='hold_fall,hold_rise,setup_fall,setup_rise')throw new Error('Declared sequential characterization setup/hold records differ');
 const leakage=measurement.leakage as Record<string,unknown>|undefined;
 if(!leakage || !Array.isArray(leakage.states) || leakage.states.length<4)throw new Error('Declared sequential characterization leakage records differ');
 if(!Array.isArray(result.limitations) || !result.limitations.some((item)=>typeof item==='string' && /declared/i.test(item)) || !result.limitations.some((item)=>typeof item==='string' && /qualification/i.test(item)))throw new Error('Declared sequential characterization limitations differ');
}
/** Declared latch characterization: explicit declared marker, accepted PASS and the exact Liberty binding. */
export function checkLatchDeclaredCharacterization(result:Record<string,unknown>,libertySha256:string):void{
 if(result.declared!==true || result.accepted!==true || result.code!=='PASS' || result.kind!=='declared-latch-characterization')throw new Error('Declared latch characterization differs');
 const liberty=result.liberty as Record<string,unknown>|undefined;
 if(!liberty || liberty.sha256!==libertySha256 || typeof result.records!=='number' || !Number.isSafeInteger(result.records) || result.records<=0)throw new Error('Declared latch characterization Liberty differs');
 if(!Array.isArray(result.limitations) || !result.limitations.some((item)=>typeof item==='string' && /censored/i.test(item)))throw new Error('Declared latch characterization limitations differ');
}
// --- Declared retained static-tie (7T TIEHI/TIELO) ------------------------------------------------------------
// A declared retained static-tie has no native-MR source. Its admission rests on (a) the declared retained layout
// generation evidence verified earlier in this module and (b) the real static characterization producer evidence:
// a zero-input constant Liberty, the scan-vs-direct leakage bridge comparison, the exact Liberty/GDS bindings and the
// named DRC/LVS evidence of the declared GDS. Two evidence shapes are accepted:
//   * `acg.char-bridge-result.v1` static-tie result (what the platform static producer actually publishes for a
//     retained-layout static-tie workflow; schema kept consistent with the char bridge contract), and
//   * `acg.declared-static-char.v1` explicit declared document that embeds that bridge result plus extraction/PV
//     evidence references (future declared producers).
// Neither path requires an official anchor comparison; both keep the declared/constant semantics and disclosures.
const identifier=(value:unknown):value is string=>typeof value==='string' && /^[A-Za-z_][A-Za-z0-9_$]*$/.test(value);
const pairRef=(value:unknown):{path:string;sha256:string}|null=>object(value) && typeof value.path==='string' && value.path.startsWith('/') && sha(value.sha256)?{path:value.path,sha256:value.sha256}:null;
const EMPTY_NAMED_PORT_KEYS=["missing","extra","disconnected"] as const;
/** True when the value is a static-tie characterization result from the real static producer. */
export function isStaticTieCharacterization(value:Record<string,unknown>):boolean{
 if(value.schemaVersion!=='acg.char-bridge-result.v1' || !object(value.artifacts))return false;
 const text=value.artifacts.characterizationConditionsCanonicalJson;
 if(typeof text!=='string')return false;
 try{const canonical:unknown=JSON.parse(text);return object(canonical) && canonical.characterizationKind==='static-tie';}catch{return false;}
}
/** The published static bridge result is a declared static-tie only when it carries the real zero-input constant semantics. */
export function checkStaticDeclaredBridge(value:unknown,libertySha256:string,master:string,functionName?:string):{constant:0|1;ports:{output:string;power:string;ground:string}}{
 if(!object(value) || value.schemaVersion!=='acg.char-bridge-result.v1' || value.accepted!==true || value.code!=='PASS')throw new Error('Declared static bridge result differs');
 const result=value;
 const artifacts=result.artifacts;
 if(!object(artifacts))throw new Error('Declared static bridge artifacts differ');
 const refs:Record<string,{path:string;sha256:string}>={};
 for(const key of ['gds','extractedNetlist','extractionEvidence','scanLibcharLiberty','scanLibcharManifest','directPathLiberty'] as const){const ref=pairRef(artifacts[key]);if(!ref)throw new Error('Declared static bridge evidence differs: '+key);refs[key]=ref;}
 if(artifacts.extractionScope!=='parasitic-rc' || artifacts.parasiticsIncluded!==true)throw new Error('Declared static bridge extraction evidence differs');
 if(refs.scanLibcharLiberty!.sha256!==libertySha256)throw new Error('Declared static bridge Liberty differs');
 const conditionsText=artifacts.characterizationConditionsCanonicalJson;
 if(typeof conditionsText!=='string' || !sha(artifacts.conditionsSha256) || hash(conditionsText)!==artifacts.conditionsSha256)throw new Error('Declared static bridge conditions differ');
 let canonical:unknown;
 try{canonical=JSON.parse(conditionsText);}catch{throw new Error('Declared static bridge conditions differ');}
 if(!object(canonical) || canonical.characterizationKind!=='static-tie' || !Array.isArray(canonical.cells) || canonical.cells.length!==1)throw new Error('Declared static bridge constant semantics differ');
 const cell=canonical.cells[0];
 if(!object(cell))throw new Error('Declared static bridge constant semantics differ');
 const constant=canonical.constant;
 if(constant!==0 && constant!==1)throw new Error('Declared static bridge constant differs');
 const derived=constant===1?'TIEHI':'TIELO';
 if(functionName!==undefined && functionName!==derived)throw new Error('Declared static bridge function differs');
 if(canonical.timingArcCount!==0 || canonical.staticReplicaCount!==1)throw new Error('Declared static bridge timing or replica semantics differ');
 if(!Array.isArray(cell.inputs) || cell.inputs.length!==0)throw new Error('Declared static bridge must not have input pins');
 if(cell.function!==String(constant))throw new Error('Declared static bridge constant function differs');
 const truth=cell.truthTable;
 if(!object(truth) || Object.keys(truth).length!==1 || truth['']!==constant)throw new Error('Declared static bridge truth table differs');
 if(!identifier(cell.output) || !identifier(cell.power) || !identifier(cell.ground) || new Set([cell.output,cell.power,cell.ground]).size!==3)throw new Error('Declared static bridge pins differ');
 if(cell.name!==master)throw new Error('Declared static bridge identity differs');
 const conditions=result.conditions;
 if(!object(conditions) || conditions.constant!==constant || conditions.timingArcCount!==0)throw new Error('Declared static bridge conditions differ');
 const disclosure=[typeof result.scope==='string'?result.scope:'',...(Array.isArray(result.limitations)?result.limitations.filter((item):item is string=>typeof item==='string'):[])].join(' ');
 if(!/qualification/i.test(disclosure))throw new Error('Declared static bridge limitations differ');
 return {constant,ports:{output:cell.output,power:cell.power,ground:cell.ground}};
}
/** Explicit declared static-tie document (declared marker + constant semantics + real evidence references + disclosures). */
export function checkDeclaredStaticCharacterization(result:Record<string,unknown>,libertySha256:string,master:string,functionName?:string,cellName?:string):{constant:0|1;ports:{output:string;power:string;ground:string}}{
 if(result.schemaVersion!=='acg.declared-static-char.v1' || result.declared!==true || result.accepted!==true || result.code!=='PASS' || result.kind!=='declared-static-characterization')throw new Error('Declared static characterization differs');
 const constant=result.constant;
 if(constant!==0 && constant!==1)throw new Error('Declared static characterization constant differs');
 const derived=constant===1?'TIEHI':'TIELO';
 if(result.function!==derived || (functionName!==undefined && functionName!==derived))throw new Error('Declared static characterization function differs');
 if(result.master!==master || result.charCategory!=='static-tie')throw new Error('Declared static characterization identity differs');
 if(cellName!==undefined && result.cellName!==cellName)throw new Error('Declared static characterization identity differs');
 if(cellName===undefined && !identifier(result.cellName))throw new Error('Declared static characterization identity differs');
 const liberty=result.liberty;
 if(!object(liberty) || liberty.sha256!==libertySha256)throw new Error('Declared static characterization Liberty differs');
 const pins=result.pins;
 if(!object(pins) || !identifier(pins.output) || !identifier(pins.power) || !identifier(pins.ground) || new Set([pins.output,pins.power,pins.ground]).size!==3)throw new Error('Declared static characterization pins differ');
 const evidence=result.evidence;
 if(!object(evidence))throw new Error('Declared static characterization evidence differs');
 for(const key of ['staticResult','extractionEvidence','pv'] as const)if(!pairRef(evidence[key]))throw new Error('Declared static characterization evidence differs: '+key);
 const limitations=result.limitations;
 if(!Array.isArray(limitations) || !limitations.length || !limitations.every((item):item is string=>typeof item==='string' && !!item.trim()) || !limitations.some((item)=>typeof item==='string' && /declared/i.test(item)) || !limitations.some((item)=>typeof item==='string' && /qualification/i.test(item)))throw new Error('Declared static characterization limitations differ');
 return {constant,ports:{output:pins.output,power:pins.power,ground:pins.ground}};
}
/**
 * Re-read and hash-check every declared static evidence reference, re-validate the embedded bridge result and its
 * bindings to the published stage artifacts, and re-check the embedded PV/LVS evidence. Used by the workflow input
 * resolver; the requirement matcher applies the same declared semantics during assembly.
 */
export async function verifyDeclaredStaticCharacterizationEvidence(result:Record<string,unknown>,libertySha256:string,master:string,functionName?:string,expected:{gdsSha256?:string;extractedNetlistSha256?:string;extractionEvidenceSha256?:string}={}):Promise<void>{
 const evidence=result.evidence;
 if(!object(evidence))throw new Error('Declared static characterization evidence differs');
 const staticRef=pairRef(evidence.staticResult),extractionRef=pairRef(evidence.extractionEvidence),pvRef=pairRef(evidence.pv);
 if(!staticRef || !extractionRef || !pvRef)throw new Error('Declared static characterization evidence differs');
 const staticBytes=await verifiedFile(staticRef,16*1024*1024);
 await verifiedFile(extractionRef,16*1024*1024);
 const pvBytes=await verifiedFile(pvRef,16*1024*1024);
 let bridge:unknown;
 try{bridge=JSON.parse(staticBytes.toString('utf8'));}catch{throw new Error('Declared static characterization static result differs');}
 if(!object(bridge))throw new Error('Declared static characterization static result differs');
 validateBridge(bridge);
 const declared=checkStaticDeclaredBridge(bridge,libertySha256,master,functionName);
 const artifacts=bridge.artifacts as Record<string,unknown>;
 if(expected.gdsSha256!==undefined && (artifacts.gds as {sha256?:unknown}|undefined)?.sha256!==expected.gdsSha256)throw new Error('Declared static characterization GDS binding differs');
 if(expected.extractedNetlistSha256!==undefined && (artifacts.extractedNetlist as {sha256?:unknown}|undefined)?.sha256!==expected.extractedNetlistSha256)throw new Error('Declared static characterization netlist binding differs');
 if(expected.extractionEvidenceSha256!==undefined && (artifacts.extractionEvidence as {sha256?:unknown}|undefined)?.sha256!==expected.extractionEvidenceSha256)throw new Error('Declared static characterization extraction evidence binding differs');
 if((artifacts.extractionEvidence as {sha256?:unknown}|undefined)?.sha256!==extractionRef.sha256)throw new Error('Declared static characterization extraction evidence differs');
 const pv:unknown=JSON.parse(pvBytes.toString("utf8"));
 if(!object(pv))throw new Error('Declared static characterization PV evidence differs');
 checkDeclaredStaticPvEvidence(pv,[master,typeof result.cellName==='string'?result.cellName:master],[declared.ports.output,declared.ports.power,declared.ports.ground]);
}
/** Real DRC/LVS evidence of the declared GDS: PASS/exit 0, exact named top ports and fail-closed pin binding. */
export function checkDeclaredStaticPvEvidence(pv:Record<string,unknown>,masters:readonly string[],ports:readonly string[]):void{
 if(pv.schema_version!==2 || pv.pass!==true || pv.overall_status!=='PASS')throw new Error('Declared static PV evidence differs');
 if(typeof pv.topcell!=='string' || !masters.includes(pv.topcell))throw new Error('Declared static PV topcell differs');
 const drc=pv.drc as Record<string,unknown>|undefined,lvs=pv.lvs as Record<string,unknown>|undefined;
 if(!object(drc) || drc.pass!==true || drc.status!=='PASS' || drc.marker_count!==0)throw new Error('Declared static DRC evidence differs');
 if(!object(lvs) || lvs.pass!==true || lvs.status!=='PASS' || lvs.exit_code!==0)throw new Error('Declared static LVS evidence differs');
 const named=lvs.named_ports as Record<string,unknown>|undefined,binding=lvs.pin_bindings as Record<string,unknown>|undefined;
 if(!object(named) || named.pass!==true || !Array.isArray(named.expected) || !EMPTY_NAMED_PORT_KEYS.every((key)=>Array.isArray(named[key]) && (named[key] as unknown[]).length===0))throw new Error('Declared static LVS named ports differ');
 const normalize=(value:unknown)=>typeof value==='string'?value.toLowerCase():'';
 const expected=ports.map(normalize);
 if(new Set(expected).size!==expected.length || named.expected.length!==expected.length || expected.some((port)=>!(named.expected as unknown[]).map(normalize).includes(port)))throw new Error('Declared static LVS named ports differ');
 if(!object(binding) || binding.pass!==true || binding.policy!=='exact top port correspondence; symmetric alternate mappings fail closed' || !Array.isArray(binding.mismatches) || binding.mismatches.length!==0)throw new Error('Declared static LVS pin binding differs');
}