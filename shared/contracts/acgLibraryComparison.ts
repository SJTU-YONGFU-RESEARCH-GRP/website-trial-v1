import type { AcgCellgenVariables } from "./acgCellgen.ts";

export type AcgComparisonMode = "strict-liberty-lef" | "library-package";
export type AcgPackageDelta = "gds" | "site" | "rails";
/** All immutable common inputs are SHA-256 values. Additional nested fields are compared too. */
export interface AcgComparisonLock {
  variables: AcgCellgenVariables;
  common: {
    rtl: string; sdc: string; model: string; pdkRcx: string; tools: string;
    seed: string; pvt: string; activity: string; floorplanPolicy: string;
    [key: string]: unknown;
  };
  library: {
    liberty: string; lef: string; gds: string; site: string; rails: string;
    libertyModel: string;
    [key: string]: unknown;
  };
  [key: string]: unknown;
}
/** Hashes are declarations; the caller must independently retrieve and verify artifact bytes. */
export interface AcgCompletedRunEvidence {
  status: "succeeded";
  artifacts: { gds: string; def: string; spef: string; sta: string; pv: string; [key: string]: unknown };
}
export interface AcgComparisonBranch { lock: AcgComparisonLock; evidence: AcgCompletedRunEvidence }
export interface AcgComparisonRequest {
  mode?: AcgComparisonMode;
  /** Explicit, exact set of package-only differences, required in library-package mode. */
  allowedPackageDeltas?: AcgPackageDelta[];
  reference: AcgComparisonBranch;
  treatment: AcgComparisonBranch;
}
export interface AcgReproducibilityRun { lock: AcgComparisonLock; evidence: AcgCompletedRunEvidence; kpis: Record<string, number> }
export interface AcgComparisonDiagnosis { valid: boolean; issues: string[] }
