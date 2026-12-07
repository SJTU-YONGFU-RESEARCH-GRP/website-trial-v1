import type { AcgResearchDiagnostic } from '../../../shared/contracts/acgResearchDiagnostic';
export function DtcoResearchDiagnosticEvidence({evidence}:{evidence:AcgResearchDiagnostic}):JSX.Element {
  return <article className="chart-card">
    <h4>{evidence.title} · research diagnostic</h4>
    <p className="jobs-notice jobs-notice--warning">{evidence.scopeNotice}</p>
    <p>Six actual physical signal escapes. Both pinned DRC decks: zero markers. Strict source LVS: eight exact port mappings, no missing, extra or disconnected ports.</p>
    <p>Placement eligibility: false · flow eligibility: false · production X symmetry admission: false. PPA and timing were not computed.</p>
    <p>GDS SHA-256: <code>{evidence.gdsSha256}</code></p>
    <p>Source reference SHA-256: <code>{evidence.sourceReferenceSha256}</code></p>
    <table className="jobs-table"><thead><tr><th>Retained evidence</th><th>SHA-256</th><th>Bytes</th></tr></thead><tbody>
      {evidence.artifacts.map(artifact=><tr key={artifact.role}><td><a href={artifact.downloadUrl}>Download {artifact.role}</a></td><td><code>{artifact.sha256}</code></td><td>{artifact.sizeBytes}</td></tr>)}
    </tbody></table>
  </article>;
}
