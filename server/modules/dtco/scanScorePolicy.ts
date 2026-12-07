import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import type { LoadedScanLock } from "./scanLock.ts";

export interface ScanScorePolicy {
  schemaVersion: "dtco.scan.score-policy.v1";
  l1Formula: "idrive-a-per-cgg-f-v1";
  l1Unit: "A/F";
  l3Formula: "wns-ns-v1";
  l3Unit: "ns";
  direction: "higher-is-better";
}
export interface CalibratedScanScorePolicy {
  schemaVersion: "dtco.scan.score-policy.v2";
  l1Formula: "calibrated-cell-delay-wns-v1";
  l1Unit: "ns";
  l3Formula: "wns-ns-v1";
  l3Unit: "ns";
  direction: "higher-is-better";
  baselineAssetSha256: string;
  referenceAssetSha256: string;
  characterizationIdentitySha256: string;
  baselineWorstPathNs: number;
  referenceWorstCellDelayNs: number;
  clockPeriodNs: number;
}
export type ScanScorePolicyMetadata = (ScanScorePolicy | CalibratedScanScorePolicy) & { sha256: string };
const expected: ScanScorePolicy = { schemaVersion: "dtco.scan.score-policy.v1", l1Formula: "idrive-a-per-cgg-f-v1", l1Unit: "A/F", l3Formula: "wns-ns-v1", l3Unit: "ns", direction: "higher-is-better" };
const canonical = (v: unknown): string => Array.isArray(v) ? `[${v.map(canonical).join(",")}]` : v && typeof v === "object" ? `{${Object.keys(v).sort().map(k => `${JSON.stringify(k)}:${canonical((v as Record<string, unknown>)[k])}`).join(",")}}` : JSON.stringify(v);
const hash = (v: Uint8Array | string) => createHash("sha256").update(v).digest("hex");
const isHash = (v: unknown): v is string => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
const positive = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v > 0;
export function isScanScorePolicyMetadata(value: unknown): value is ScanScorePolicyMetadata {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const v = value as Record<string, unknown>, sha256=v.sha256;
  if (!isHash(sha256)) return false;
  if (v.schemaVersion === "dtco.scan.score-policy.v1") return canonical(value) === canonical({...expected,sha256});
  const keys=["schemaVersion","l1Formula","l1Unit","l3Formula","l3Unit","direction","baselineAssetSha256","referenceAssetSha256","characterizationIdentitySha256","baselineWorstPathNs","referenceWorstCellDelayNs","clockPeriodNs","sha256"];
  return Object.keys(v).length === keys.length && keys.every(k=>k in v) && v.schemaVersion === "dtco.scan.score-policy.v2" && v.l1Formula === "calibrated-cell-delay-wns-v1" && v.l1Unit === "ns" && v.l3Formula === "wns-ns-v1" && v.l3Unit === "ns" && v.direction === "higher-is-better" && [v.baselineAssetSha256,v.referenceAssetSha256,v.characterizationIdentitySha256].every(isHash) && [v.baselineWorstPathNs,v.referenceWorstCellDelayNs,v.clockPeriodNs].every(positive);
}
export const sameScanScorePolicy = (a: unknown, b: ScanScorePolicyMetadata): boolean => canonical(a) === canonical(b);
export function calibratedWns(policy: CalibratedScanScorePolicy, worstCellDelayNs: number): number {
  if (!positive(worstCellDelayNs)) throw new Error("invalid measured cell delay");
  const value=Math.min(0,policy.clockPeriodNs-policy.baselineWorstPathNs*(worstCellDelayNs/policy.referenceWorstCellDelayNs));
  if (!Number.isFinite(value)) throw new Error("invalid calibrated WNS");
  return value;
}
/** Every policy and calibration input must be a distinct, hash-verified locked asset. */
export async function loadScanScorePolicy(loaded: LoadedScanLock): Promise<ScanScorePolicyMetadata | null> {
  const items: {sha256:string; value:unknown}[]=[];
  for (const asset of loaded.assets.filter(a => a.role === "other")) {
    const bytes = await readFile(asset.absolutePath);
    if (hash(bytes) !== asset.sha256 || !loaded.manifest.assets.some(a => a.path === asset.path && a.role === "other" && a.sha256 === asset.sha256)) throw new Error("score policy asset differs from lock");
    let value: unknown; try { value=JSON.parse(bytes.toString("utf8")); } catch { continue; }
    items.push({sha256:asset.sha256,value});
  }
  const candidates=items.filter(x=>x.value && typeof x.value === "object" && !Array.isArray(x.value) && ["dtco.scan.score-policy.v1","dtco.scan.score-policy.v2"].includes(String((x.value as Record<string,unknown>).schemaVersion)));
  if (candidates.length > 1) throw new Error("ambiguous score policy");
  if (!candidates.length) return null;
  const metadata={...(candidates[0]!.value as object),sha256:candidates[0]!.sha256};
  if (!isScanScorePolicyMetadata(metadata)) throw new Error("unsupported score policy");
  if (metadata.l1Formula === "calibrated-cell-delay-wns-v1") {
    const one=(sha:string)=>{const found=items.filter(i=>i.sha256===sha); if(found.length!==1 || !found[0]!.value || typeof found[0]!.value!=="object" || Array.isArray(found[0]!.value)) throw new Error("missing calibration evidence"); return found[0]!.value as Record<string,unknown>;};
    if (new Set([metadata.sha256,metadata.baselineAssetSha256,metadata.referenceAssetSha256]).size !== 3) throw new Error("calibration evidence must be distinct");
    const baseline=one(metadata.baselineAssetSha256), reference=one(metadata.referenceAssetSha256);
    if (Math.abs(metadata.clockPeriodNs - 1.1 * metadata.baselineWorstPathNs) > 1e-9 * Math.max(1,metadata.clockPeriodNs)) throw new Error("clock period does not match measured baseline margin");
    if (baseline.schemaVersion!=="dtco.scan.baseline-worst-path.v1" || baseline.worstPathNs!==metadata.baselineWorstPathNs || baseline.clockPeriodNs!==metadata.clockPeriodNs || metadata.clockPeriodNs!==loaded.manifest.lock.normalizedClockPeriodNs || !isHash(baseline.staReportSha256) || !loaded.assets.some(a=>a.sha256===baseline.staReportSha256)) throw new Error("baseline path evidence mismatch");
    if (reference.schemaVersion!=="dtco.libchar.v1" || reference.worstCellDelayNs!==metadata.referenceWorstCellDelayNs || reference.characterizationIdentitySha256!==metadata.characterizationIdentitySha256 || typeof reference.characterizationIdentityCanonicalJson!=="string" || hash(reference.characterizationIdentityCanonicalJson)!==metadata.characterizationIdentitySha256 || !isHash(reference.libertySha256) || !loaded.assets.some(a=>a.sha256===reference.libertySha256)) throw new Error("reference characterization evidence mismatch");
  }
  return metadata;
}
