import type { AcgCellgenVariables, AcgCellgenVariableName } from "../../../shared/contracts/acgCellgen";

/** M02 web compliance statement. Non-dismissible by design; rendered by ResearchTemplateComplianceBanner. */
export const cellArchitectureComplianceTitle = "ACG-SKY130 research template — not aligned with official sky130_fd_sc_hd";
export const cellArchitectureWarning = "ACG-SKY130 research template: custom row height of 900–2700 nm (whitepaper M3/M2 boundary power rails). This template is NOT aligned with the official sky130_fd_sc_hd standard-cell library (2.72 µm row, 9T, M1 power rails). It is a parallel research library for comparison only and must never be mixed into official-library flows. Whitepaper architecture assumptions do not establish artifact layers: the measured native 7T GDS has M1 rails; inspect each artifact's recorded layers.";
export type CellArchitectureCapabilities = Record<AcgCellgenVariableName, { available: boolean; reason?: string }>;
export const cellArchitectureMetricLabels = { powerW: "Power (W)", areaUm2: "Area (µm²)", delayNs: "Delay (ns)", fmaxMHz: "Fmax (MHz)" } as const;
export type CellArchitectureMetric = keyof typeof cellArchitectureMetricLabels;
export interface CellArchitectureMetrics {
  authoritative: boolean;
  consistent: boolean;
  powerW?: number | null;
  areaUm2?: number | null;
  delayNs?: number | null;
  fmaxMHz?: number | null;
}
export interface CellArchitectureRepetition {
  variables: AcgCellgenVariables;
  commonLockDigest: string;
  measured: CellArchitectureMetrics;
}
export interface CellArchitectureResult {
  id: string;
  label: string;
  status: string;
  variables: AcgCellgenVariables;
  commonLockDigest?: string;
  measured?: CellArchitectureMetrics | null;
  failure?: string;
  origin?: "workflow" | "registry";
  appliedNativeParameters?: import("../../../shared/contracts/acgCellgen").AcgAppliedNativeParameters;
  characterization?: import("../../../shared/contracts/acgCellgen").AcgCharacterizationSummary;
  stages?: readonly { kind: string; status: string; errorCode: string | null; artifacts: readonly { id: string; role: string; sizeBytes: number; sha256: string; downloadUrl: string }[] }[];
  gdsDownloadUrl?: string;
  gdsArtifactId?: string;
  measuredRailLayer?: string;
  goldenPv?: readonly { cellName: string; status: string; reason?: string }[];
  reproducibility?: { first: CellArchitectureRepetition; second: CellArchitectureRepetition };
}
export const finiteCellMetric = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value) && value >= 0;
export const displayCellMetric = (value: unknown): string => finiteCellMetric(value) ? String(value) : "Unavailable";
const metricKeys = Object.keys(cellArchitectureMetricLabels) as CellArchitectureMetric[];
export const cellVectorKey = (v: AcgCellgenVariables): string => JSON.stringify([v.cell_height_tracks, v.pin_access_count, v.pin_offset_phase, v.tx_arrangement, v.vth0Scale]);
export function cellArchitecturePair(a: CellArchitectureResult, b: CellArchitectureResult) {
  if (a.id === b.id || a.status !== "succeeded" || b.status !== "succeeded") return { metrics: [], reason: "Select two distinct successful native runs." };
  if (!a.commonLockDigest || a.commonLockDigest !== b.commonLockDigest) return { metrics: [], reason: "The runs do not share a recorded common lock." };
  if (![a.measured, b.measured].every(m => m?.authoritative && m.consistent)) return { metrics: [], reason: "Authoritative, internally consistent measurements are required for both runs." };
  const metrics = metricKeys.filter(key => finiteCellMetric(a.measured?.[key]) && finiteCellMetric(b.measured?.[key]));
  const completePpa = metrics.includes("powerW") && metrics.includes("areaUm2") && (metrics.includes("delayNs") || metrics.includes("fmaxMHz"));
  return { metrics, reason: completePpa ? undefined : "All three PPA categories are required: shared power, area, and delay or Fmax measurements." };
}
export function cellReproducibility(row: CellArchitectureResult): string {
  const repeats = row.reproducibility;
  if (!repeats) return "Unavailable: two measured repetitions are required.";
  const { first: a, second: b } = repeats;
  if (!row.commonLockDigest || a.commonLockDigest !== row.commonLockDigest || b.commonLockDigest !== row.commonLockDigest ||
      cellVectorKey(a.variables) !== cellVectorKey(row.variables) || cellVectorKey(a.variables) !== cellVectorKey(b.variables)) return "Fail: repetition vector or common lock differs.";
  if (![a.measured, b.measured].every(m => m?.authoritative && m.consistent)) return "Unavailable: repetition measurements are not authoritative and consistent.";
  const keys = metricKeys.filter(key => a.measured[key] != null || b.measured[key] != null);
  if (!keys.includes("powerW") || !keys.includes("areaUm2") || (!keys.includes("delayNs") && !keys.includes("fmaxMHz")) || keys.some(key => !finiteCellMetric(a.measured[key]) || !finiteCellMetric(b.measured[key]))) return "Unavailable: complete repeated power, area, and delay or Fmax measurements are required.";
  return keys.every(key => a.measured[key] === b.measured[key]) ? "Pass: identical vector, common lock and exact measured KPIs in both repetitions." : "Fail: measured KPIs differ between repetitions.";
}
/** Descriptive crossed contrast only: no inferential significance is asserted. */
export function cellHeightInteraction(rows: readonly CellArchitectureResult[]) {
  const valid = rows.filter(row => row.status === "succeeded" && row.commonLockDigest && [7, 9].includes(row.variables.cell_height_tracks) && Number.isFinite(row.variables.vth0Scale) && row.variables.vth0Scale >= .95 && row.variables.vth0Scale <= 1.05 && row.measured?.authoritative && row.measured.consistent && finiteCellMetric(row.measured.powerW));
  if (!valid.length) return { reason: "Unavailable: replicated crossed vth0Scale × height measurements are required." };
  const locks = new Set(valid.map(r => r.commonLockDigest));
  const controls = new Set(valid.map(r => JSON.stringify([r.variables.pin_access_count, r.variables.pin_offset_phase, r.variables.tx_arrangement])));
  if (locks.size !== 1 || controls.size !== 1 || new Set(valid.map(r => r.id)).size !== valid.length) return { reason: "Unavailable: interaction observations must share a common lock and other controls, with unique run IDs." };
  const scales = [...new Set(valid.map(r => r.variables.vth0Scale))].sort((a, b) => a - b);
  if (scales.length < 2) return { reason: "Unavailable: at least two measured threshold scales at both heights are required." };
  const low = scales[0], high = scales[scales.length - 1];
  const groups = [7, 9].flatMap(height => [low, high].map(scale => valid.filter(r => r.variables.cell_height_tracks === height && r.variables.vth0Scale === scale)));
  if (groups.some(group => group.length < 2)) return { reason: "Unavailable: at least two recorded runs per crossed endpoint (eight total) are required." };
  const means = groups.map(group => group.reduce((sum, r) => sum + r.measured!.powerW!, 0) / group.length);
  return { contrastW: (means[3] - means[2]) - (means[1] - means[0]), low, high, count: groups.reduce((sum, group) => sum + group.length, 0) };
}

export const architectureFields = [
  { key: "cell_height_tracks", label: "Cell height (tracks)", values: [7, 9] },
  { key: "pin_access_count", label: "Pin access count", values: [1, 2] },
  { key: "pin_offset_phase", label: "Pin offset phase", values: [0, 1] },
  { key: "tx_arrangement", label: "Transistor arrangement", values: ["fold", "interdigit"] },
] as const;
