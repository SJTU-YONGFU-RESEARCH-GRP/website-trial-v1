import { normalizeGoldenPv } from './goldenPvHelpers';
import type { AcgGoldenPvView } from '../../../shared/contracts/acgGoldenPv';
export function DtcoGoldenPvEvidence({ evidence }: { evidence: AcgGoldenPvView }): JSX.Element {
  evidence = normalizeGoldenPv(evidence);
  return <section aria-label="Official-control PV checker regression"><h3>Checker regression / official controls</h3>
    <p>This regression exercises the physical-verification checker on three official controls. It does not qualify generated candidates or establish foundry signoff.</p>
    {!evidence.available ? <p className="jobs-notice jobs-notice--warning">Unavailable: {evidence.reason ?? 'The immutable evidence has not been verified.'}</p> : <>
      <p>Receipt SHA256: <code>{evidence.receiptSha256}</code></p><p>Verified driver SHA256: <code>{evidence.driverSha256}</code></p><p>Runtime image: <code>{evidence.imageDigest}</code></p>
      <div className="jobs-table-scroll"><table className="jobs-table"><thead><tr><th>Official control</th><th>Recorded PV</th><th>Exact named ports / independent pin cross-reference</th><th>Real report hashes</th></tr></thead><tbody>
        {evidence.cells.map(cell => <tr key={cell.cellName}><td>{cell.cellName}</td><td>{cell.status}</td><td>{cell.namedPortsVerified ? 'Verified' : 'Unverified'} / {cell.pinBindingsVerified ? 'Verified' : 'Unverified'}</td><td>{cell.reports.map(report => <p key={report.role}>{report.role}: <code>{report.sha256}</code></p>)}</td></tr>)}
      </tbody></table></div>
      <details><summary>Bound source identities</summary>{evidence.cells.map(cell => <section key={cell.cellName}><h4>{cell.cellName}</h4>{Object.entries(cell.sourceHashes).map(([key, hash]) => <p key={key}>{key}: <code>{hash}</code></p>)}</section>)}</details>
    </>}
  </section>;
}
