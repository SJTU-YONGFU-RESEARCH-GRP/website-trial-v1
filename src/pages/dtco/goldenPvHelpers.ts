import type { AcgGoldenPvView } from '../../../shared/contracts/acgGoldenPv';
/** A partial or malformed view cannot become a green regression. */
export function normalizeGoldenPv(evidence: AcgGoldenPvView): AcgGoldenPvView {
  const hash = (value: unknown) => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
  if (!evidence.available) return { ...evidence, cells: [] };
  if (evidence.scope !== 'checker-regression-official-controls' || evidence.eligibleForCandidateQualification !== false || !hash(evidence.receiptSha256) || !hash(evidence.driverSha256) || !/^sha256:[a-f0-9]{64}$/.test(evidence.imageDigest ?? '') || evidence.cells.length !== 3 || new Set(evidence.cells.map(cell => cell.cellName)).size !== 3 || evidence.cells.some(cell => cell.status !== 'PASS' || !cell.namedPortsVerified || !cell.pinBindingsVerified || !['pv-summary','lvs-database','sky130A_mr','sky130A_feol'].every(role => cell.reports.some(report => report.role === role && hash(report.sha256))))) {
    return { available: false, reason: 'Complete verified three-control regression evidence is unavailable.', scope: 'checker-regression-official-controls', eligibleForCandidateQualification: false, cells: [] };
  }
  return evidence;
}
