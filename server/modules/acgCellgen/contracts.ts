import { validNfetVth0Scale, ACG_CELLGEN_VARIABLES, type AcgCellgenIdentity, type AcgCharBridgeResult, type AcgCharDiagnosis } from "../../../shared/contracts/acgCellgen.ts";
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const hash = (v: unknown): v is string => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
const keys = (v: Record<string, unknown>, expected: readonly string[]) => Object.keys(v).length === expected.length && expected.every(k => Object.hasOwn(v,k));
export { validNfetVth0Scale };
export function validCellVariables(v:unknown): v is AcgCellgenIdentity["variables"] {
 return object(v) && keys(v,ACG_CELLGEN_VARIABLES)
   && (v.cell_height_tracks===7 || v.cell_height_tracks===9)
   && (v.pin_access_count===1 || v.pin_access_count===2)
   && (v.pin_offset_phase===0 || v.pin_offset_phase===1)
   && (v.tx_arrangement==="fold" || v.tx_arrangement==="interdigit")
   && validNfetVth0Scale(v.vth0Scale);
}
export function validateIdentity(value: unknown): asserts value is AcgCellgenIdentity {
 if (!object(value) || !keys(value,["profile","cellName","variables","controls","imageDigest","nativeProfileSha256","sourceHashes"]) || !["gf180-strict","sky130-legacy"].includes(String(value.profile)) || typeof value.cellName !== "string" || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(value.cellName)) throw new Error("Invalid cell identity or profile");
 const v=value.variables, c=value.controls, sources=value.sourceHashes;
 if (!validCellVariables(v)) throw new Error("Invalid cell variable vector");
 if (!object(c) || !keys(c,ACG_CELLGEN_VARIABLES) || !ACG_CELLGEN_VARIABLES.every(k=>["supported","unavailable"].includes(String(c[k])))) throw new Error("Every native control requires explicit availability");
 if (!hash(value.imageDigest) || !hash(value.nativeProfileSha256) || !object(sources) || !Object.keys(sources).length || !Object.entries(sources).every(([k,v])=>!!k.trim() && hash(v))) throw new Error("Missing image, profile, or source hashes");
}
export function unavailableControls(identity: AcgCellgenIdentity): string[] { return ACG_CELLGEN_VARIABLES.filter(k=>identity.controls[k]!=="supported"); }
export function validateBridge(value: unknown): asserts value is AcgCharBridgeResult {
 if (!object(value) || value.schemaVersion !== "acg.char-bridge-result.v1" || typeof value.accepted !== "boolean" || !["PASS","TOOL_CRASH"].includes(String(value.code)) || !object(value.kpi_snapshot) || !object(value.artifacts)) throw new Error("Invalid characterization bridge result");
 const k=value.kpi_snapshot, d=k.diagnosis;
 if (!object(d) || !Array.isArray(d.issues) || !Array.isArray(d.mismatches) || !Number.isSafeInteger(d.metricCount) || (d.metricCount as number)<0 || !Array.isArray(d.comparedMetrics) || !d.comparedMetrics.every(x=>typeof x === "string" && x.length>0) || new Set(d.comparedMetrics).size!==d.comparedMetrics.length || !object(k.directMetrics) || !object(k.libcharxMetrics)) throw new Error("Invalid characterization diagnosis");
 const finite=(x:unknown):x is number=>typeof x==="number" && Number.isFinite(x);
 for(const metric of d.comparedMetrics) { const a=k.directMetrics[metric], b=k.libcharxMetrics[metric]; if ((a!==undefined && !finite(a)) || (b!==undefined && !finite(b)) || (value.accepted && (!finite(a) || !finite(b)))) throw new Error("Invalid measured characterization metric"); }
 for(const mismatch of d.mismatches) if(!object(mismatch) || typeof mismatch.metric!=="string" || !d.comparedMetrics.includes(mismatch.metric) || !finite(mismatch.direct) || !finite(mismatch.libcharx) || !finite(mismatch.relativeDifference) || mismatch.relativeDifference<0 || mismatch.direct!==k.directMetrics[mismatch.metric] || mismatch.libcharx!==k.libcharxMetrics[mismatch.metric]) throw new Error("Invalid characterization mismatch");
 if (d.metricCount !== d.comparedMetrics.length || Object.keys(k.directMetrics).some(name=>!(d.comparedMetrics as string[]).includes(name)) || Object.keys(k.libcharxMetrics).some(name=>!(d.comparedMetrics as string[]).includes(name))) throw new Error("Inconsistent compared metric set");
 for (const raw of d.mismatches) { const mismatch=raw as {direct:number;libcharx:number;relativeDifference:number}; const scale=Math.max(Math.abs(mismatch.direct),Math.abs(mismatch.libcharx)); const actual=scale?Math.abs(mismatch.direct-mismatch.libcharx)/scale:0; if (actual<=.05 || Math.abs(actual-mismatch.relativeDifference)>1e-12) throw new Error("Inconsistent characterization mismatch"); }
 if (value.accepted) {
  const names=d.comparedMetrics as string[];
  if (d.metricCount !== names.length || Object.keys(k.directMetrics).length !== names.length || Object.keys(k.libcharxMetrics).length !== names.length) throw new Error("Incomplete compared metric set");
  for(const name of names) { const a=k.directMetrics[name] as number, b=k.libcharxMetrics[name] as number; const scale=Math.max(Math.abs(a),Math.abs(b)); if (scale && Math.abs(a-b)/scale>0.05) throw new Error("Characterization differs by more than 5%"); }
 }
 if (value.accepted !== (value.code === "PASS") || (value.accepted && (d.metricCount === 0 || d.issues.length || d.mismatches.length))) throw new Error("Inconsistent characterization decision");
}
export function snapshotDiagnosis(value: AcgCharBridgeResult): AcgCharDiagnosis { return value.kpi_snapshot.diagnosis; }
