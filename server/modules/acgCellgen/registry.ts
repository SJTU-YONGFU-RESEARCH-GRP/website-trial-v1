import { createHash, randomUUID } from "node:crypto";
import type { EdaDatabase } from "../../app/db/database.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { verifiedPipelineArtifact } from "../dtco/preparedModuleJob.ts";
import type { AcgCellgenEvidence, AcgCellgenIdentity, AcgCellgenProfile, AcgCellRegistryRecord, AcgCharBridgeResult } from "../../../shared/contracts/acgCellgen.ts";
import { unavailableControls, validateBridge, validateIdentity } from "./contracts.ts";

/** Internal server-only registry. Immutable attempts retain failure diagnoses. */
export class AcgCellRegistry {
 constructor(readonly db: EdaDatabase, readonly repositories: Repositories, readonly storage: StorageService) {}
 private insert(ownerId:string, identity:AcgCellgenIdentity, bridge:AcgCharBridgeResult, evidence:AcgCellgenEvidence|null):AcgCellRegistryRecord {
  const status=bridge.accepted ? "eligible" : "rejected";
  const record:AcgCellRegistryRecord={id:randomUUID(),ownerId,identity:structuredClone(identity),status,kpi_snapshot:structuredClone(bridge.kpi_snapshot),code:bridge.code,evidence:evidence && structuredClone(evidence),createdAt:new Date().toISOString()};
  this.db.sqlite.prepare("INSERT INTO acg_cell_registry VALUES(?,?,?,?,?,?,?,?,?)").run(record.id,ownerId,identity.profile,status,bridge.code,JSON.stringify(record.identity),JSON.stringify(record.kpi_snapshot),evidence?JSON.stringify(evidence):null,record.createdAt);
  return record;
 }
 /** Called by the trusted coordinator even if the bridge job ends TOOL_CRASH. */
 reject(ownerId:string, identity:AcgCellgenIdentity, bridge:AcgCharBridgeResult):AcgCellRegistryRecord {
  validateIdentity(identity); validateBridge(bridge);
  if (bridge.accepted || bridge.code!=="TOOL_CRASH") throw new Error("Rejection requires TOOL_CRASH diagnosis");
  return this.insert(ownerId,identity,bridge,null);
 }
 /** Verify computed artifacts, bytes, profile and cross-hashes; never accept caller-supplied metrics. */
 async approve(ownerId:string, identity:AcgCellgenIdentity, evidence:AcgCellgenEvidence):Promise<AcgCellRegistryRecord> {
  validateIdentity(identity);
  const unavailable=unavailableControls(identity);
  if(unavailable.length) throw new Error("Requested native controls unavailable: " + unavailable.join(", "));
  const roles=["generation","lefEvidence","gds","lef","liberty","pv","characterization","modelVariant"] as const;
  if(!evidence || !roles.every(role=>!!evidence[role])) throw new Error("Complete native evidence is required");
  const bytes=Object.fromEntries(await Promise.all(roles.map(async role=>[role,await verifiedPipelineArtifact(this.repositories,this.storage,ownerId,evidence[role])] as const))) as Record<typeof roles[number],Buffer>;
  const provenance=(role:typeof roles[number], parserId:string)=>{
   const ref=evidence[role], job=this.repositories.jobs.get(ref.sourceJobId);
   const result=job && this.repositories.results.get(job.moduleId,ref.resultId,ownerId,false);
   if(!result || result.provenance.parserId!==parserId) throw new Error("Unexpected evidence producer: " + role);
   if(result.data?.diagnostic===true || result.data?.eligible===false) throw new Error("Diagnostic evidence cannot establish eligibility: " + role);
  };
  provenance("characterization","acg-char-bridge");
  provenance("generation","acg-cellgen");
  provenance("modelVariant","acg-model-variant");
  provenance("lefEvidence","acg-lef-writer");
  provenance("pv",identity.profile === "sky130-legacy" ? "acg-pv-sky130" : "acg-pv");
  const generation=JSON.parse(bytes.generation.toString("utf8"));
  // Canonicalize objects so ordering has no bearing on immutable identity.
  const canonical=(value:unknown):string => Array.isArray(value) ? `[${value.map(canonical).join(",")}]` : value && typeof value === "object" ? `{${Object.keys(value).sort().map(k=>`${JSON.stringify(k)}:${canonical((value as Record<string,unknown>)[k])}`).join(",")}}` : JSON.stringify(value);
  if(generation.schemaVersion!=="acg.cellgen.evidence.v1" || canonical(generation.identity)!==canonical(identity) || generation.gdsSha256!==evidence.gds.sha256) throw new Error("Generated GDS does not bind candidate identity");
  const lefProof=JSON.parse(bytes.lefEvidence.toString("utf8"));
  if(lefProof.schemaVersion!=="acg.lef.evidence.v1" || lefProof.topcell!==identity.cellName || lefProof.gdsSha256!==evidence.gds.sha256 || lefProof.lefSha256!==evidence.lef.sha256) throw new Error("LEF evidence does not bind generated GDS");
  const bridge:unknown=JSON.parse(bytes.characterization.toString("utf8")); validateBridge(bridge);
  if(!bridge.accepted) throw new Error("Failed characterization cannot be eligible");
  const binding=bridge.artifacts as Record<string,any>;
  if(binding.extractionScope!=="parasitic-rc" || binding.parasiticsIncluded!==true) throw new Error("M2 eligibility requires parasitic RC extraction");
  if(binding.gds?.sha256!==evidence.gds.sha256 || binding.scanLibcharLiberty?.sha256!==evidence.liberty.sha256) throw new Error("Characterization artifacts do not bind GDS and Liberty");
  // The measured model set must be the output of the verified variant producer,
  // and the PVT/arc preimage must match the frozen candidate identity.
  const variant=JSON.parse(bytes.modelVariant.toString("utf8"));
  const canonicalConditions=binding.characterizationConditionsCanonicalJson;
  const sha=(value:string)=>createHash("sha256").update(value).digest("hex");
  if(identity.profile!=="sky130-legacy") throw new Error("Verified model-variant producer unavailable for this profile");
  if(evidence.modelVariant.sha256!==identity.sourceHashes.modelVariantManifest || variant.schemaVersion!=="acg.sky130.nfet-vth0-variant.v1" || variant.sourceInventorySha256!==identity.sourceHashes.modelSourceInventory || variant.writerSha256!==identity.sourceHashes.modelVariantWriter || typeof variant.scale!=="string" || !/^(?:0\.\d+|1(?:\.\d+)?)$/.test(variant.scale) || Number(variant.scale)!==identity.variables.vth0Scale || !Array.isArray(variant.files) || !variant.files.length) throw new Error("Model variant does not bind frozen candidate identity");
  const files=variant.files as Array<{path:string;sourceSha256:string;sha256:string}>;
  if(files.some(f=>!f || typeof f.path!=="string" || !f.path || !/^[a-f0-9]{64}$/.test(f.sha256) || !/^[a-f0-9]{64}$/.test(f.sourceSha256)) || new Set(files.map(f=>f.path)).size!==files.length) throw new Error("Invalid model variant file inventory");
  const ordered=[...files].sort((a,b)=>a.path<b.path?-1:a.path>b.path?1:0);
  const manifestCanonical=JSON.stringify(ordered.map(f=>({path:f.path,sha256:f.sha256,sourceSha256:f.sourceSha256})));
  if(sha(manifestCanonical)!==variant.closureSha256 || variant.closureSha256!==identity.sourceHashes.modelClosure) throw new Error("Model variant closure mismatch");
  if(typeof canonicalConditions!=="string" || sha(canonicalConditions)!==binding.conditionsSha256 || binding.conditionsSha256!==identity.sourceHashes.characterizationConditions) throw new Error("Characterization conditions are not bound to candidate");
  const conditions=JSON.parse(canonicalConditions);
  const actualModels=Array.isArray(conditions.models)?[...conditions.models].sort():[];
  const expectedModels=files.map(f=>f.sha256).sort();
  if(JSON.stringify(actualModels)!==JSON.stringify(expectedModels) || !actualModels.includes(conditions.modelEntrySha256)) throw new Error("Characterization used a different model closure");
  const pv=JSON.parse(bytes.pv.toString("utf8"));
  const common = pv && pv.schema_version===2 && pv.topcell===identity.cellName && pv.pass===true && pv.overall_status==="PASS" && pv.drc?.status==="PASS" && pv.lvs?.status==="PASS" && Array.isArray(pv.checks) && pv.checks.includes("drc") && pv.checks.includes("lvs");
  const nativeMatches = identity.profile==="sky130-legacy" ? pv.pdk==="sky130" && ((pv.input_sha256?.[pv.gds]===evidence.gds.sha256 && pv.input_sha256?.[pv.lvs_netlist]===identity.sourceHashes.netlist) || (pv.gds_hash==="sha256:"+evidence.gds.sha256 && pv.source_netlist_hash==="sha256:"+identity.sourceHashes.netlist && pv.lvs?.gds_sha256===evidence.gds.sha256)) && pv.drc?.marker_count===0 : pv.pdk==="gf180" && pv.gds_hash===evidence.gds.sha256 && pv.source_netlist_hash===identity.sourceHashes.netlist;
  if(!common || !identity.sourceHashes.netlist || !nativeMatches) throw new Error("Physical verification evidence does not bind candidate and profile");
  if(identity.profile==="sky130-legacy") {
   // Single-cell LVS must attest the exact LEF ports, not just an overall PASS.
   const names=lefProof.pinDirections && typeof lefProof.pinDirections==="object" && !Array.isArray(lefProof.pinDirections) ? Object.keys(lefProof.pinDirections) : [];
   const normalize=(value:unknown)=>typeof value==="string" ? value.toLowerCase() : "";
   const expected=names.map(normalize), named=pv.lvs?.named_ports, binding=pv.lvs?.pin_bindings;
   if(!expected.length || expected.some((name:string)=>!name) || new Set(expected).size!==expected.length || named?.pass!==true || !Array.isArray(named.expected) || named.expected.length!==expected.length || new Set(named.expected.map(normalize)).size!==expected.length || expected.some((name:string)=>!named.expected.map(normalize).includes(name)) || !["missing","extra","disconnected"].every(key=>Array.isArray(named[key]) && named[key].length===0) || binding?.pass!==true || binding.policy!=="exact top port correspondence; symmetric alternate mappings fail closed" || !Array.isArray(binding.mismatches) || binding.mismatches.length!==0 || !Array.isArray(binding.pairs) || binding.pairs.length!==expected.length || expected.some((name:string)=>binding.pairs.filter((pair:unknown)=>Array.isArray(pair) && pair.length===3 && normalize(pair[0])===name && normalize(pair[1])===name && pair[2]==="Match").length!==1)) throw new Error("Exact candidate LVS pin binding is required");
   const drc=pv.drc, decks=drc?.decks;
   const ids=["sky130A_mr","sky130A_feol"] as const;
   if(drc?.coverage_schema!=="sky130.open-pdk-drc.v2" || drc.gds_sha256!==evidence.gds.sha256 || !Array.isArray(decks) || decks.length!==2) throw new Error("Incomplete SKY130 DRC deck coverage");
   if(!Array.isArray(evidence.drcReports) || evidence.drcReports.length!==2 || new Set(evidence.drcReports.map(ref=>ref.artifactId)).size!==2) throw new Error("Both DRC reports require verified artifacts");
   for(const [id,key] of [[ids[0],"drcMrDeck"],[ids[1],"drcFeolDeck"]] as const) {
    const matches=decks.filter((deck:Record<string,unknown>)=>deck.id===id), deck=matches[0];
    if(matches.length!==1 || !identity.sourceHashes[key] || deck.deck_sha256!==identity.sourceHashes[key] || deck.status!=="PASS" || deck.marker_count!==0 || !Array.isArray(deck.groups) || deck.groups.length!==3 || new Set(deck.groups).size!==3 || !["FEOL","BEOL","OFFGRID"].every(group=>deck.groups.includes(group)) || typeof deck.report!=="string" || !/^[a-f0-9]{64}$/.test(deck.report_sha256)) throw new Error("SKY130 DRC deck evidence is missing or inconsistent: "+id);
    const refs=evidence.drcReports.filter(ref=>ref.sha256===deck.report_sha256 && ref.sourceJobId===evidence.pv.sourceJobId && ref.resultId===evidence.pv.resultId);
    if(refs.length!==1) throw new Error("Missing producer-bound DRC report: "+id);
    await verifiedPipelineArtifact(this.repositories,this.storage,ownerId,refs[0]);
   }
  }
  return this.insert(ownerId,identity,bridge,evidence);
 }
 get(ownerId:string,id:string):AcgCellRegistryRecord|null {
  const row=this.db.sqlite.prepare("SELECT * FROM acg_cell_registry WHERE id=? AND owner_id=?").get(id,ownerId) as Record<string,unknown>|undefined;
  if(!row)return null;
  return {id:String(row.id),ownerId:String(row.owner_id),identity:JSON.parse(String(row.identity_json)),status:row.status as AcgCellRegistryRecord["status"],code:row.code as AcgCellRegistryRecord["code"],kpi_snapshot:JSON.parse(String(row.kpi_snapshot)),evidence:row.evidence_json===null?null:JSON.parse(String(row.evidence_json)),createdAt:String(row.created_at)};
 }
 eligible(ownerId:string,profile:AcgCellgenProfile):AcgCellRegistryRecord[] {
  if(profile!=="gf180-strict" && profile!=="sky130-legacy") throw new Error("Unknown process profile");
  const rows=this.db.sqlite.prepare("SELECT id FROM acg_cell_registry WHERE owner_id=? AND profile=? AND status='eligible' ORDER BY created_at,id").all(ownerId,profile) as {id:string}[];
  return rows.map(row=>this.get(ownerId,row.id)!);
 }
}
