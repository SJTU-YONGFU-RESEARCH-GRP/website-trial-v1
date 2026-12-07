import type {AcgPairedReadRun} from '../../../shared/contracts/acgPairedIbex';

const names:Record<string,string>={'rtl-map':'RTL mapping','initial-placement':'Initial placement',repair:'Design repair',floorplan:'Floorplan',placement:'Placement',cts:'Clock tree','domain-pg':'Power grid','global-route':'Global routing','detail-route':'Detailed routing','fill-export':'Cell fill and export','final-gds':'Final GDS',ppa:'Timing and power analysis'};
const states:Record<string,string>={ready:'Pending',attempted:'Running',cancel_pending:'Cancellation requested',cancelled_clean:'Cancelled',blocked:'Stopped',finalizing:'Verifying final results',completed:'Completed'};
const statuses:Record<string,string>={attempted:'Running',verified:'Verified',failed_clean:'Failed',cancelled_clean:'Cancelled'};
/** Journal observations describe work, never result or artifact qualification. */
export function pairedStageSummary(run:AcgPairedReadRun):string|null{
 const progress=run.stagedProgress;if(!progress)return null;
 const current=progress.stages.find(item=>item.stage===progress.currentStage);
 const lastEvent=progress.events?.at(-1);
 if(progress.state==='ready'&&lastEvent?.stage===progress.currentStage&&lastEvent.outcome==='prepare-failed')
  return `Waiting to retry preparation · ${names[progress.currentStage]??progress.currentStage}`;
 if(progress.state==='finalizing'&&lastEvent?.outcome==='final-registry-unavailable')
  return 'Waiting for server configuration · Final verification registry unavailable';
 if(progress.state==='finalizing'&&lastEvent?.outcome==='final-evidence-unavailable')
  return lastEvent.missingInputs?.length
   ? 'Waiting for verification inputs · '+lastEvent.missingInputs.map(role=>({domain:'Operating range',constraints:'Timing constraints',power:'Power',latch:'Latch behavior'})[role]).join(', ')
   : 'Waiting for verified paired final results · Automatic retry pending';
 const state=current?.status==='failed_clean'?'Failed':states[progress.state]??'Status unavailable';
 return `${state}${progress.currentStage?` · ${names[progress.currentStage]??progress.currentStage}`:''}`;
}
export function DtcoPairedStageProgress({run,showLog=false}:{run:AcgPairedReadRun;showLog?:boolean}):JSX.Element|null{
 const progress=run.stagedProgress;if(!progress)return null;
 const verified=progress.stages.filter(item=>item.status==='verified');
 const verifiedStages=new Set(verified.map(item=>item.stage));
 const last=Object.keys(names).reverse().find(stage=>verifiedStages.has(stage));
 return <div aria-label="Paired stage progress"><strong>{pairedStageSummary(run)}</strong>
  <small>{verified.length} stages verified · {progress.state==='completed'?'Final result artifacts verified; reproducibility and interaction are reported separately.':'PPA and GDS require final result verification.'}</small>
  {last&&progress.state!=='completed'?<small>Last verified checkpoint: {names[last]}</small>:null}
  {showLog&&progress.events?.length?<details><summary>Stage log</summary><ol>{progress.events.map((event,index)=><li key={index}><time dateTime={event.at}>{event.at}</time> · {names[event.stage]??event.stage} · {{'final-registry-unavailable':'Server has no available final verification registry','final-evidence-unavailable':'Paired final results unavailable at verification', 'prepare-failed':'Stage preparation failed before dispatch',started:'Started',verified:'Checkpoint verified',cancelled:'Cancelled after cleanup','dispatch-failed':'Dispatch failed and stage output could not be verified','verification-failed':'Stage output could not be verified'}[event.outcome]}</li>)}</ol></details>:null}
  {progress.stages.filter(item=>item.status==='failed_clean'||item.status==='cancelled_clean').map(item=><small key={item.stage}>{names[item.stage]??item.stage}: {statuses[item.status]}</small>)}
 </div>;
}
