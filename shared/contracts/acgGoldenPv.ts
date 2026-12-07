/** Checker regression on official controls; this never qualifies generated candidates. */
export interface AcgGoldenPvCell {
  cellName: string;
  status: 'PASS' | 'FAIL';
  namedPortsVerified: boolean;
  pinBindingsVerified: boolean;
  reports: { role: string; sha256: string }[];
  sourceHashes: Record<string, string>;
}
export interface AcgGoldenPvView {
  available: boolean;
  reason: string | null;
  scope: 'checker-regression-official-controls';
  eligibleForCandidateQualification: false;
  receiptSha256?: string;
  driverSha256?: string;
  imageDigest?: string;
  cells: AcgGoldenPvCell[];
}
