/** External research observations; never a computed server workflow or chip result. */
export interface AcgResearchDiagnosticArtifact { role: string; sha256: string; sizeBytes: number; downloadUrl: string }
export interface AcgResearchDiagnostic {
  id: string; title: string; scope: 'six-physical-signal-escapes'; status: 'SCOPED_PHYSICAL_PASS';
  receiptSha256: string; gdsSha256: string; sourceReferenceSha256: string;
  signals: 6;
  drc: { deck: string; markerCount: 0; reportSha256: string }[];
  lvs: { ports: string[]; exactPinBindings: true; missing: 0; extra: 0; disconnected: 0 };
  artifacts: AcgResearchDiagnosticArtifact[]; previewUrl: string;
  eligibleForPlacement: false; eligibleForFlow: false; admittedSymmetryX: false;
  scopeNotice: string;
}
export interface AcgResearchDiagnosticCatalogView { available: boolean; entries: AcgResearchDiagnostic[]; reason?: string }
