import { describe, expect, it } from "vitest";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { createHash } from "node:crypto";
import { loadScanScorePolicy, type ScanScorePolicyMetadata } from "../../server/modules/dtco/scanScorePolicy.ts";
import type { LoadedScanLock } from "../../server/modules/dtco/scanLock.ts";
import { evaluateScanMeasurements } from "../../server/modules/dtco/scanAcceptance.ts";
import type { ScanReadModel } from "../../server/modules/dtco/scanReadModel.ts";

const definition = {schemaVersion:"dtco.scan.score-policy.v1",l1Formula:"idrive-a-per-cgg-f-v1",l1Unit:"A/F",l3Formula:"wns-ns-v1",l3Unit:"ns",direction:"higher-is-better"} as const;
const policy: ScanScorePolicyMetadata = {schemaVersion:"dtco.scan.score-policy.v2",l1Formula:"calibrated-cell-delay-wns-v1",l1Unit:"ns",l3Formula:"wns-ns-v1",l3Unit:"ns",direction:"higher-is-better",baselineAssetSha256:"b".repeat(64),referenceAssetSha256:"c".repeat(64),characterizationIdentitySha256:"d".repeat(64),baselineWorstPathNs:100,referenceWorstCellDelayNs:1,clockPeriodNs:10,sha256:"a".repeat(64)};
function model(): ScanReadModel {
 const runs=Array.from({length:165},(_,i)=>{
  const x=Math.floor(i/3)+1;
  return {id:String(i),widthUm:Math.floor((x-1)/5)+1,lengthUm:(x-1)%5+1,seed:i%3,status:"succeeded",wallClockSeconds:1,
   measured:{wns:10-100*(x+1),power:1,area:1},l1Score:10-100*(x+1),l3Score:10-100*(x+1),scoreEvidence:{worstCellDelayNs:x+1,characterizationIdentitySha256:policy.characterizationIdentitySha256,l1Policy:policy,l3Policy:policy},artifacts:[],stages:["S1","S2","benchmark-gate","S3","S4"].map(kind=>({kind,status:"succeeded"}))};
 });
 return {id:"batch",status:"succeeded",runs};
}
const rank=(m:ScanReadModel,p:ScanScorePolicyMetadata|null=policy)=>evaluateScanMeasurements(m,p).find(c=>c.name==="rank-correlation")!;
describe("locked scan score policy",()=>{
 it("only loads an unchanged uniquely declared policy asset",async()=>{
  const dir=await mkdtemp(path.join(tmpdir(),"scan-policy-"));
  try {
   const bytes=JSON.stringify(definition), sha256=createHash("sha256").update(bytes).digest("hex"), filename=path.join(dir,"policy.json");
   await writeFile(filename,bytes);
   const asset={role:"other",path:"policy.json",sha256,absolutePath:filename};
   const loaded={assets:[asset],manifest:{assets:[asset]}} as unknown as LoadedScanLock;
   expect(await loadScanScorePolicy(loaded)).toEqual({...definition,sha256});
   await writeFile(filename,bytes+" ");
   await expect(loadScanScorePolicy(loaded)).rejects.toThrow();
   expect(await loadScanScorePolicy({assets:[],manifest:{assets:[]}} as unknown as LoadedScanLock)).toBeNull();
  } finally {await rm(dir,{recursive:true,force:true});}
 });
 it("binds calibrated policy to measured reference manifest, report and 1.1 baseline period",async()=>{
  const dir=await mkdtemp(path.join(tmpdir(),"scan-calibration-"));
  try {
   const assets: {role:string;path:string;sha256:string;absolutePath:string}[]=[];
   const add=async(name:string,body:string)=>{const sha256=createHash("sha256").update(body).digest("hex"); const absolutePath=path.join(dir,name); await writeFile(absolutePath,body); assets.push({role:"other",path:name,sha256,absolutePath}); return sha256;};
   const report=await add("sta.rpt","actual path report"), liberty=await add("ref.lib","measured reference liberty");
   const identity='{"fixed":"grid"}', identityHash=createHash("sha256").update(identity).digest("hex");
   const baseline=await add("baseline.json",JSON.stringify({schemaVersion:"dtco.scan.baseline-worst-path.v1",worstPathNs:100,clockPeriodNs:110,staReportSha256:report}));
   const reference=await add("reference.json",JSON.stringify({schemaVersion:"dtco.libchar.v1",worstCellDelayNs:1,characterizationIdentitySha256:identityHash,characterizationIdentityCanonicalJson:identity,libertySha256:liberty}));
   const definition={schemaVersion:"dtco.scan.score-policy.v2",l1Formula:"calibrated-cell-delay-wns-v1",l1Unit:"ns",l3Formula:"wns-ns-v1",l3Unit:"ns",direction:"higher-is-better",baselineAssetSha256:baseline,referenceAssetSha256:reference,characterizationIdentitySha256:identityHash,baselineWorstPathNs:100,referenceWorstCellDelayNs:1,clockPeriodNs:110};
   await add("policy.json",JSON.stringify(definition));
   const loaded={assets,manifest:{assets,lock:{normalizedClockPeriodNs:110}}} as unknown as LoadedScanLock;
   expect((await loadScanScorePolicy(loaded))?.l1Formula).toBe("calibrated-cell-delay-wns-v1");
   loaded.manifest.lock.normalizedClockPeriodNs=111;
   await expect(loadScanScorePolicy(loaded)).rejects.toThrow("baseline path evidence mismatch");
   loaded.manifest.lock.normalizedClockPeriodNs=110;
   await writeFile(path.join(dir,"sta.rpt"),"tampered"); await expect(loadScanScorePolicy(loaded)).rejects.toThrow();
  } finally {await rm(dir,{recursive:true,force:true});}
 });
 it("requires matched metadata and computed scores, and rejects inverse and constant ranks",()=>{
  expect(rank(model()).passed).toBe(true);
  expect(rank(model(),null).passed).toBe(false);
  expect(rank(model(),{...definition,sha256:"a".repeat(64)}).passed).toBe(false);
  const tampered=model(); tampered.runs[0]!.scoreEvidence!.l1Policy={...policy,sha256:"b".repeat(64)};
  expect(rank(tampered).passed).toBe(false);
  const falsified=model(); falsified.runs[0]!.l1Score=42;
  expect(rank(falsified).passed).toBe(false);
  const inverse=model(); for (const r of inverse.runs) {r.l3Score=-r.l3Score!; r.measured!.wns=r.l3Score;}
  expect(rank(inverse).passed).toBe(false);
  const constant=model(); for (const r of constant.runs) {r.l3Score=1; r.measured!.wns=1;}
  expect(rank(constant).passed).toBe(false);
 });
});
