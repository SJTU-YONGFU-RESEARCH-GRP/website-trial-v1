import type { AcgComparisonDiagnosis, AcgComparisonLock, AcgComparisonRequest, AcgCompletedRunEvidence, AcgReproducibilityRun } from "../../../shared/contracts/acgLibraryComparison.ts";

const sha = /^[a-f0-9]{64}$/;
const commonFields = ["rtl", "sdc", "model", "pdkRcx", "tools", "seed", "pvt", "activity", "floorplanPolicy"] as const;
const libraryFields = ["liberty", "lef", "gds", "site", "rails", "libertyModel"] as const;
const artifactFields = ["gds", "def", "spef", "sta", "pv"] as const;
const packageFields = ["gds", "site", "rails"] as const;
const record = (x: unknown): x is Record<string, unknown> => x !== null && typeof x === "object" && !Array.isArray(x);

function compare(a: unknown, b: unknown, path: string, issues: string[], allow: Set<string>): void {
  if (allow.has(path)) return;
  if (Array.isArray(a) && Array.isArray(b)) {
    if (a.length !== b.length) issues.push(`${path}: array length differs`);
    for (let i = 0; i < Math.min(a.length, b.length); i++) compare(a[i], b[i], `${path}[${i}]`, issues, allow);
  } else if (record(a) && record(b)) {
    for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
      if (!(key in a) || !(key in b)) issues.push(`${path}.${key}: missing`);
      else compare(a[key], b[key], `${path}.${key}`, issues, allow);
    }
  } else if (typeof a === "number" && !Number.isFinite(a) || typeof b === "number" && !Number.isFinite(b)) {
    issues.push(`${path}: nonfinite`);
  } else if (a !== b) issues.push(`${path}: differs`);
}
function validateLock(lock: AcgComparisonLock, label: string, issues: string[]): void {
  if (!record(lock) || !record(lock.common) || !record(lock.library) || !record(lock.variables)) {
    issues.push(`${label}: missing lock sections`); return;
  }
  for (const key of commonFields) if (typeof lock.common[key] !== "string" || !sha.test(lock.common[key] as string)) issues.push(`${label}.common.${key}: missing or invalid sha256`);
  for (const key of libraryFields) if (typeof lock.library[key] !== "string" || !sha.test(lock.library[key] as string)) issues.push(`${label}.library.${key}: missing or invalid sha256`);
  if (lock.common.model !== lock.library.libertyModel) issues.push(`${label}.library.libertyModel: does not bind common model`);
  const v = lock.variables;
  if ((v.cell_height_tracks !== 7 && v.cell_height_tracks !== 9) || (v.pin_access_count !== 1 && v.pin_access_count !== 2) || (v.pin_offset_phase !== 0 && v.pin_offset_phase !== 1) || (v.tx_arrangement !== "fold" && v.tx_arrangement !== "interdigit") || !Number.isFinite(v.vth0Scale) || v.vth0Scale < 0.95 || v.vth0Scale > 1.05) issues.push(`${label}.variables: invalid vector`);
  // Detect nonfinite values even if identical or in unknown nested fields.
  compare(lock, lock, label, issues, new Set());
}
function validateEvidence(e: AcgCompletedRunEvidence, label: string, issues: string[]): void {
  if (!record(e) || e.status !== "succeeded" || !record(e.artifacts)) { issues.push(`${label}: missing successful physical run evidence`); return; }
  for (const key of artifactFields) if (typeof e.artifacts[key] !== "string" || !sha.test(e.artifacts[key] as string)) issues.push(`${label}.artifacts.${key}: missing or invalid sha256`);
}
/** Pure declaration validator. This does not authenticate artifact bytes or attest a job. */
export function validateAcgLibraryComparison(request: AcgComparisonRequest): AcgComparisonDiagnosis {
  const issues: string[] = [];
  if (!record(request) || !record(request.reference) || !record(request.treatment)) return { valid: false, issues: ["missing comparison branches"] };
  const mode = request.mode ?? "strict-liberty-lef";
  if (mode !== "strict-liberty-lef" && mode !== "library-package") issues.push("mode: invalid");
  const deltas = request.allowedPackageDeltas;
  if (mode === "strict-liberty-lef" && deltas !== undefined && (!Array.isArray(deltas) || deltas.length)) issues.push("allowedPackageDeltas: forbidden in strict mode");
  if (mode === "library-package" && (!Array.isArray(deltas) || deltas.some(x => !packageFields.includes(x)) || new Set(deltas).size !== deltas.length)) issues.push("allowedPackageDeltas: explicit unique allowed package fields required");
  const allowed = new Set(["lock.library.liberty", "lock.library.lef"]);
  if (mode === "library-package" && Array.isArray(deltas)) for (const key of deltas) if (packageFields.includes(key)) allowed.add(`lock.library.${key}`);
  for (const [label, branch] of [["reference", request.reference], ["treatment", request.treatment]] as const) {
    validateLock(branch.lock, label, issues); validateEvidence(branch.evidence, label, issues);
  }
  compare(request.reference.lock, request.treatment.lock, "lock", issues, allowed);
  if (mode === "library-package" && Array.isArray(deltas) && record(request.reference.lock?.library) && record(request.treatment.lock?.library)) {
    for (const key of deltas) if (packageFields.includes(key) && request.reference.lock.library[key] === request.treatment.lock.library[key]) issues.push(`allowedPackageDeltas.${key}: listed but unchanged`);
  }
  return { valid: issues.length === 0, issues };
}
/** Compare two declarations exactly; metrics and artifact hashes still require independent verification. */
export function validateAcgReproducibility(first: AcgReproducibilityRun, second: AcgReproducibilityRun): AcgComparisonDiagnosis {
  const issues: string[] = [];
  for (const [label, run] of [["first", first], ["second", second]] as const) {
    if (!record(run)) { issues.push(`${label}: missing run`); continue; }
    validateLock(run.lock, label, issues); validateEvidence(run.evidence, label, issues);
    if (!record(run.kpis) || !Object.keys(run.kpis).length) issues.push(`${label}.kpis: missing`);
    else for (const [key, value] of Object.entries(run.kpis)) if (typeof value !== "number" || !Number.isFinite(value)) issues.push(`${label}.kpis.${key}: missing or nonfinite`);
  }
  compare(first?.lock, second?.lock, "lock", issues, new Set());
  compare(first?.kpis, second?.kpis, "kpis", issues, new Set());
  return { valid: issues.length === 0, issues };
}
