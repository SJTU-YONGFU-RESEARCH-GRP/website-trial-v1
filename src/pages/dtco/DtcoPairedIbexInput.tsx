import {DtcoPairedStageProgress} from './DtcoPairedStageProgress';
import {pairedAvailabilityReason} from './pairedAvailability';
import type {AcgPairedIbexOptions,AcgPairedReadRun} from '../../../shared/contracts/acgPairedIbex';
export function DtcoPairedIbexInput({options,loading,busy,error,authenticated,readOnly,onSubmit,onRefresh,runs=[],onViewRun,onCancelRun}:{options:AcgPairedIbexOptions|null;loading:boolean;busy:boolean;error:string|null;authenticated:boolean;readOnly:boolean;onSubmit():void;onRefresh():void;runs?:AcgPairedReadRun[];onViewRun?(id:string):void;onCancelRun?(id:string):void}):JSX.Element{
 return <section className="jobs-card digital-workflow-card" aria-labelledby="dtco-paired-input-title">
  <div className="jobs-card__heading"><div><h2 id="dtco-paired-input-title">Paired Ibex research</h2><p>Run the same Ibex design and constraints with both libraries. View and compare completed runs in Results.</p></div></div>
  <p className="jobs-notice jobs-notice--warning">{options?.scopeNotice??'A complete qualified research library, support cells, physical closure and verified native runtime are required. Cell diagnostics do not qualify an Ibex flow.'}</p>
  {!authenticated?<p className="jobs-notice">Sign in with ACG and DTCO access to inspect or submit paired runs.</p>:null}
  {loading?<p role="status">Loading paired availability…</p>:null}
  {error?<p role="alert" className="jobs-notice jobs-notice--error">{error}</p>:null}
  {options&&(options.planSha256||options.reasons.length)?<details><summary>Technical details</summary>{options.planSha256?<p>Frozen comparison plan SHA-256: <code>{options.planSha256}</code></p>:null}{options.reasons.length?<ul>{options.reasons.map((reason,index)=><li key={index}>{reason}</li>)}</ul>:null}</details>:null}
  {!loading&&!options?.available?<div className="jobs-notice jobs-notice--warning"><strong>Paired execution unavailable</strong><ul>{(options?.reasons??['No verified paired plan is available.']).map(reason=><li key={reason}>{pairedAvailabilityReason(reason)}</li>)}</ul></div>:null}

  <div className="jobs-action-row"><button type="button" className="jobs-primary-button" disabled={!authenticated||readOnly||loading||busy||!options?.available||!options.planSha256} onClick={onSubmit}>{busy?'Submitting paired request…':'Submit paired Ibex run'}</button><button type="button" className="jobs-secondary-button" disabled={!authenticated||loading||busy} onClick={onRefresh}>Refresh paired availability</button></div>
  {authenticated&&runs.length?<><h3>Paired run history</h3><div className="jobs-table-scroll"><table className="jobs-table"><thead><tr><th>Run</th><th>Status / stage</th><th>Actions</th></tr></thead><tbody>{runs.map(run=><tr key={run.id}><td>{run.id}<small>{new Date(run.createdAt).toLocaleString()}</small></td><td>{run.status}<DtcoPairedStageProgress run={run}/></td><td>{onViewRun?<button type="button" className="jobs-secondary-button" onClick={()=>onViewRun(run.id)}>View in Results</button>:null}{!readOnly&&onCancelRun&&['queued','running'].includes(run.status)&&run.stagedProgress?.state!=='cancel_pending'?<button type="button" className="jobs-secondary-button" disabled={busy} onClick={()=>onCancelRun(run.id)}>Cancel paired run</button>:null}</td></tr>)}</tbody></table></div></>:null}
 </section>;
}
