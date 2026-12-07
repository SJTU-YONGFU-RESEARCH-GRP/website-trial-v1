import type {AcgCandidateQualification, AcgLatchPulsePath} from '../../../shared/contracts/acgCandidates';
import {candidateCheckProgress,candidateQualificationCapabilities,candidateQualificationSummary} from './candidateQualification';
function DffMeasurement({item}:{item:NonNullable<AcgCandidateQualification['eventProgress']>[number]}) {
  return <><small>Independently verified event energies: {item.measured} / {item.expected}</small>
    {item.releaseTimingPs && <small>Asynchronous recovery {Number(item.releaseTimingPs.recovery.toFixed(3))} ps · removal {Number(item.releaseTimingPs.removal.toFixed(3))} ps</small>}
    {item.dataTimingPs && (['setup','hold'] as const).map(kind=><small key={kind}>
      Data {kind} (rise / fall): {item.dataTimingPs?.[`${kind}-rise`] ?? 'pending'} / {item.dataTimingPs?.[`${kind}-fall`] ?? 'pending'} ps
    </small>)}</>;
}
function LatchWindows({progress}:{progress:NonNullable<AcgCandidateQualification['latchPulseProgress']>}) {
  const describe = (path:AcgLatchPulsePath) => `${path.endpoint} (${Number(path.availablePs.toFixed(2))} ps observed)`;
  return <details><summary>Measured gate pulse widths</summary>
    <table className="jobs-table dtco-detail-table"><thead><tr>
      <th>Gate pulse</th><th>Data delay after closing</th><th>Data transition time</th><th>Required observation</th><th>Direct simulation</th><th>Independent simulation</th>
    </tr></thead><tbody>{progress.windows.map(sample=><tr key={sample.widthPs}>
      <td>{sample.widthPs} ps</td>
      <td>{sample.challengeDelayPs === undefined ? 'Unrecorded' : sample.challengeDelayPs+' ps'}</td>
      <td>{sample.challengeSlewPs === undefined ? 'Unrecorded' : sample.challengeSlewPs+' ps'}</td>
      <td>{sample.requiredPs} ps</td><td>{describe(sample.direct)}</td><td>{describe(sample.independent)}</td>
    </tr>)}</tbody></table></details>;
}
export function DtcoCandidateQualification({row,error,busy,readOnly,onCheck,onCancel}:{row?:AcgCandidateQualification;error?:string;busy:boolean;readOnly:boolean;onCheck():void;onCancel():void}):JSX.Element {
  const running=!!row&&['queued','checking'].includes(row.status);
  const progress = candidateCheckProgress(row);
  return <div><small role="status">{candidateQualificationSummary(row)}</small>
    {progress && <small>{progress}</small>}
    {error?<small role="alert">{error}</small>:null}
    {!readOnly?<button type="button" className="jobs-secondary-button" disabled={busy||running} onClick={onCheck}>{busy?'Requesting check…':row?'Recheck qualification':'Check qualification'}</button>:null}
    {!readOnly&&running?<button type="button" className="jobs-secondary-button" disabled={busy} onClick={onCancel}>Cancel check</button>:null}
    <details><summary>Qualification evidence · eight checks</summary><p>These checks do not grant production qualification or final paired-run acceptance.</p>
      {row && <p>Check <code>{row.id}</code> · <a download={`qualification-${row.id}.json`} href={`data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(row, null, 2))}`}>Download displayed check record</a></p>}
      <div className="jobs-table-scroll"><table className="jobs-table dtco-detail-table"><thead><tr><th>Branch</th><th>Check</th><th>Status / next step</th></tr></thead><tbody>{(['reference','treatment'] as const).flatMap(branch=>Object.entries(candidateQualificationCapabilities).map(([capability,label])=>{
        const check=row?.checks.find(value=>value.branch===branch&&value.capability===capability);
        const labels={pass:'Passed',missing:'Missing evidence',unsupported:'Unsupported',mismatch:'Evidence mismatch'};
        return <tr key={`${branch}:${capability}`}><td>{branch==='reference'?'Reference':'Treatment'}</td><td>{label}</td><td>{check?labels[check.status]:running?'Checking…':'Not recorded'}{
          check?.cellActions?.length ? <ul>{check.cellActions.map(cell=><li key={cell.master}><strong>{cell.master}</strong>
            {branch==='treatment' && capability==='measuredCharacterization' && row?.dffClockObservationGaps?.filter(gap=>gap.master===cell.master).map(gap=>
              <small key={gap.level}><b>Minimum {gap.level} clock pulse width unverified.</b> Capture failed at {gap.failedPs} ps and passed at {gap.passedPs} ps. The test requires {Number(gap.requiredPs.toPrecision(12))} ps of state observation.</small>)}
            <small>{cell.action}</small>
            {branch==='treatment' && capability==='measuredCharacterization' && row?.eventProgress?.filter(item=>item.master===cell.master).map(item=>
              <DffMeasurement key={item.master} item={item}/>)}
            {branch==='treatment' && capability==='measuredCharacterization' && row?.latchPulseProgress?.master===cell.master &&
              <LatchWindows progress={row.latchPulseProgress}/>}</li>)}</ul>
            : check?<small>{check.action}</small>:null}
          {branch==='treatment' && capability==='measuredCharacterization' && !check?.cellActions?.length && row?.eventProgress?.length
            ? <ul>{row.eventProgress.map(item=><li key={item.master}><strong>{item.master}</strong>
              <DffMeasurement item={item}/></li>)}</ul> : null}
          {capability==='sitePdn'&&row?.sitePdnJobs?.filter(job=>job.branch===branch).map(job=>
            <small key={job.jobId}>{job.kind==='fixture'?'OpenROAD placement':'KLayout measurement'} · {job.status} · <code>{job.jobId}</code></small>
          )}
        </td></tr>;
      }))}</tbody></table></div>
    </details>
  </div>;
}
