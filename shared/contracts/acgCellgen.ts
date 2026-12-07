import type { DtcoPipelineArtifactRef } from "./dtcoPipeline.ts";

/** Research-only process profiles; evidence from different profiles is never interchangeable. */
export type AcgCellgenProfile = "gf180-strict" | "sky130-legacy";
export interface AcgCellgenVariables {
  cell_height_tracks: 7 | 9;
  pin_access_count: 1 | 2;
  pin_offset_phase: 0 | 1;
  tx_arrangement: "fold" | "interdigit";
  vth0Scale: number;
}
export const ACG_CELLGEN_VARIABLES = ["cell_height_tracks", "pin_access_count", "pin_offset_phase", "tx_arrangement", "vth0Scale"] as const;
export type AcgCellgenVariableName = typeof ACG_CELLGEN_VARIABLES[number];
export type AcgControlAvailability = Record<AcgCellgenVariableName, "supported" | "unavailable">;
export interface AcgCharMismatch { metric: string; direct: number; libcharx: number; relativeDifference: number }
export interface AcgCharDiagnosis { issues: unknown[]; mismatches: AcgCharMismatch[]; metricCount: number; comparedMetrics: string[] }
export interface AcgCharKpiSnapshot { diagnosis: AcgCharDiagnosis; directMetrics: Record<string, number>; libcharxMetrics: Record<string, number> }
export interface AcgCharBridgeResult { schemaVersion: "acg.char-bridge-result.v1"; accepted: boolean; code: "PASS" | "TOOL_CRASH"; kpi_snapshot: AcgCharKpiSnapshot; artifacts: Record<string, unknown> }
export interface AcgCellgenIdentity { profile: AcgCellgenProfile; cellName: string; variables: AcgCellgenVariables; controls: AcgControlAvailability; imageDigest: string; nativeProfileSha256: string; sourceHashes: Record<string, string> }
export interface AcgCellgenEvidence { generation: DtcoPipelineArtifactRef; lefEvidence: DtcoPipelineArtifactRef; gds: DtcoPipelineArtifactRef; lef: DtcoPipelineArtifactRef; liberty: DtcoPipelineArtifactRef; pv: DtcoPipelineArtifactRef; characterization: DtcoPipelineArtifactRef; modelVariant: DtcoPipelineArtifactRef; drcReports: DtcoPipelineArtifactRef[] }
export interface AcgCellRegistryRecord { id: string; ownerId: string; identity: AcgCellgenIdentity; status: "rejected" | "eligible"; kpi_snapshot: AcgCharKpiSnapshot; code: "PASS" | "TOOL_CRASH"; evidence: AcgCellgenEvidence | null; createdAt: string }

/** Public inspection only; readiness requires an independently verified native runtime. */
export interface AcgCellgenOptions {
  available: false;
  reason: string;
  profiles: AcgCellgenProfile[];
  controls: AcgControlAvailability;
  researchNotice: string;
}
export interface AcgCellgenAttempt {
  id: string;
  profile: AcgCellgenProfile;
  cellName: string;
  variables: AcgCellgenVariables;
  status: "rejected" | "eligible";
  code: "PASS" | "TOOL_CRASH";
  createdAt: string;
  diagnosis: { metricCount: number; mismatches: AcgCharMismatch[]; issueCount: number };
}

export interface AcgCharacterizationMetric {
 key:string; cellName:string; metric:string; unit:'s'|'F'|'W'|'J'; direct:number; libcharx:number;
 input:string|null; fixed:Record<string,0|1>; state:string|null; slewSeconds:number|null; loadFarads:number|null;
}
export interface AcgCharacterizationConditions {
 conditionsSha256:string; modelEntrySha256:string; modelSha256:string[]; modelSection:string; spiceScale:string|null; supplyVolts:number; temperatureC:number;
 slewSeconds:number[]; loadFarads:number[]; powerPretransitionSeconds:number|null; powerWindowSeconds:number|null;
 powerTimeStepSeconds:number|null; powerPlateauTimeStepSeconds:number|null; powerReplicaBatchSize:number|null;
 ngspiceStartupSha256:string|null; ngspiceThreads:number|null; thresholds:{delayPercent:number;slewLowerPercent:number;slewUpperPercent:number}|null;
}
export interface AcgCharacterizationSummary { metricCount: number; maxRelativeDifference: number; relativeDifferenceLimit: 0.05; resistorCount: number; capacitorCount: number; metrics:AcgCharacterizationMetric[]; conditions:AcgCharacterizationConditions }

/** Verified generation observations only; route application requires separate route evidence. */
export interface AcgAppliedNativeParameters {
 generation: {
  pinAccess?: {count:1|2;phase:0|1;artifactId:string;sha256:string};
  arrangement?: {value:'fold'|'interdigit';order:'AABB'|'ABAB';artifactId:string;sha256:string};
 };
}

/** Owner-scoped execution history, distinct from qualified/rejected cell registry entries. */
export interface AcgWorkflowAttempt {
 characterization?: AcgCharacterizationSummary;
 appliedNativeParameters?: AcgAppliedNativeParameters;
 id:string;
 profile:AcgCellgenProfile;
 cellName:string;
 variables:AcgCellgenVariables;
 status:"queued"|"running"|"failed"|"cancelled"|"interrupted"|"awaiting-qualification";
 createdAt:string;
 stages:Array<{kind:"generate"|"model-variant"|"lef"|"pv"|"char-bridge"; status:string; errorCode:string|null; artifacts:Array<{id:string;role:string;sizeBytes:number;sha256:string}>}>;
}

/** Owner-scoped cancellation; terminal workflows retain their existing state. */
export interface AcgWorkflowCancellation {
  id: string;
  status: AcgWorkflowAttempt['status'];
  cancelRequested: boolean;
}

/** Explicitly configured, single-cell research execution; never a library qualification. */
export interface AcgExperimentalOptions {
  available: boolean;
  reason: string | null;
  profile: 'sky130-legacy';
  cellName: 'sky130_inverter';
  capabilities?: Array<{cellName: 'sky130_inverter' | 'sky130_fd_sc_hd__nand2_2'; heights:Array<7|9>; arrangements:Array<'fold'|'interdigit'>; accessCombinations?:Array<{height:7|9;values:Array<[1|2,0|1]>}>}>;
  heights: Array<7 | 9>;
  continuousNfetVth0?: boolean;
  catalogSha256?: string;
  nfetVth0Scales: Array<0.95 | 1 | 1.05>;
  researchNotice: string;
}
export interface AcgExperimentalSubmission {
  pinAccessCount?:1|2;
  pinOffsetPhase?:0|1;
  cellName?: 'sky130_inverter' | 'sky130_fd_sc_hd__nand2_2';
  txArrangement?: 'fold'|'interdigit';
  cellHeightTracks: 7 | 9;
  nfetVth0Scale: number;
  idempotencyKey: string;
}
export interface AcgExperimentalSubmissionResult {
  id: string;
  status: 'queued' | 'running' | 'failed' | 'cancelled' | 'interrupted' | 'awaiting-qualification';
}

export function validNfetVth0Scale(value: unknown): value is number {
 return typeof value === "number" && Number.isFinite(value) && value >= 0.95 && value <= 1.05;
}
