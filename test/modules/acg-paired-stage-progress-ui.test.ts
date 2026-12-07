import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {afterEach,describe,expect,it,vi} from 'vitest';
import type {AcgPairedReadRun} from '../../shared/contracts/acgPairedIbex';
import {DtcoPairedStageProgress,pairedStageSummary} from '../../src/pages/dtco/DtcoPairedStageProgress';
import {DtcoPairedIbexInput} from '../../src/pages/dtco/DtcoPairedIbexInput';
import {DtcoResults} from '../../src/pages/dtco/DtcoResults';
import {readPairedIbexRuns} from '../../src/api/cellArchitecture';
import {CellArchitectureOwnerFence,pollCellWorkflows} from '../../src/pages/dtco/cellArchitectureRequests';
vi.mock('../../src/hooks/usePlotlyChart',()=>({usePlotlyChart:()=>({current:null})}));
// Synthetic owner-read DTO fixtures, not evidence of native execution or qualification.
function fixture(state='attempted',status='attempted'):AcgPairedReadRun{return {id:'fixture-pair',planSha256:'a'.repeat(64),status:'running',createdAt:'2026-11-18T00:00:00Z',finishedAt:null,branches:[{kind:'reference',status:'running',errorCode:null,result:null},{kind:'treatment',status:'queued',errorCode:null,result:null}],stagedProgress:{state,currentStage:'cts',stages:[{stage:'rtl-map',status:'verified'},{stage:'cts',status}]}};}
const progress=(run:AcgPairedReadRun)=>renderToStaticMarkup(createElement(DtcoPairedStageProgress,{run}));
const input=(run:AcgPairedReadRun,authenticated=true)=>renderToStaticMarkup(createElement(DtcoPairedIbexInput,{options:null,loading:false,busy:false,error:null,authenticated,readOnly:false,onSubmit(){},onRefresh(){},runs:[run],onViewRun(){},onCancelRun(){}}));
afterEach(()=>{vi.useRealTimers();vi.unstubAllGlobals();});
describe('paired staged progress in existing DTCO views',()=>{
 it('names the missing scientific inputs in the visible final status',()=>{
  const run=fixture('finalizing','verified');
  run.stagedProgress!.events=[{stage:'ppa',at:run.createdAt,outcome:'final-evidence-unavailable',missingInputs:['constraints','latch']}];
  expect(progress(run)).toContain('Waiting for verification inputs · Timing constraints, Latch behavior');
 });
 it.each([['ready','attempted','Pending'],['attempted','attempted','Running'],['cancel_pending','attempted','Cancellation requested'],['cancelled_clean','cancelled_clean','Cancelled'],['blocked','failed_clean','Failed']])('renders %s honestly outside details',(state,status,label)=>{
  const html=progress(fixture(state,status));expect(html).toContain(label+' · Clock tree');expect(html).toContain('1 stages verified');expect(html).toContain('PPA and GDS require final result verification');expect(html).not.toContain('<details');expect(html).not.toContain('href=');
 });
 it('shows a preparation failure while the current stage awaits its next attempt',()=>{
  const run=fixture('ready');
  run.stagedProgress!.events=[{stage:'cts',at:run.createdAt,outcome:'prepare-failed'}];
  expect(progress(run)).toContain('Waiting to retry preparation · Clock tree');
  expect(renderToStaticMarkup(createElement(DtcoPairedStageProgress,{run,showLog:true}))).toContain('Stage preparation failed before dispatch');
  run.stagedProgress!.currentStage='repair';
  expect(progress(run)).toContain('Pending · Design repair');
 });
 it('shows the enrolled log in Results and names the last verified checkpoint after failure',()=>{
  const run=fixture('blocked','failed_clean');run.stagedProgress!.events=[{stage:'cts',at:run.createdAt,outcome:'dispatch-failed'}];
  expect(renderToStaticMarkup(createElement(DtcoPairedStageProgress,{run,showLog:true}))).toContain('Dispatch failed and stage output could not be verified');
  expect(progress(run)).not.toContain('Stage log');
  expect(progress(run)).toContain('Last verified checkpoint: RTL mapping');
  expect(progress(run)).toContain('Failed · Clock tree');
 });
 it('shows the pending final verification retry in Results',()=>{
  const run=fixture('finalizing','verified');
  run.stagedProgress!.currentStage='ppa';
  run.stagedProgress!.events=[{stage:'ppa',at:run.createdAt,outcome:'final-evidence-unavailable'}];
  const html=renderToStaticMarkup(createElement(DtcoPairedStageProgress,{run,showLog:true}));
  expect(html).toContain('Waiting for verified paired final results · Automatic retry pending');
  expect(html).toContain('Paired final results unavailable at verification');
  run.stagedProgress!.events!.push({stage:'ppa',at:run.createdAt,outcome:'final-registry-unavailable'});
  expect(progress(run)).toContain('Waiting for server configuration · Final verification registry unavailable');
 });
 it('labels final verification separately from completed published artifacts',()=>{expect(progress(fixture('finalizing'))).toContain('Verifying final results');const done=fixture('completed','verified');expect(progress(done)).toContain('Completed');expect(progress(done)).toContain('reproducibility and interaction are reported separately');});
 it('keeps legacy results unchanged and hides private history from anonymous views',()=>{
  const legacy=fixture();delete legacy.stagedProgress;expect(progress(legacy)).toBe('');expect(pairedStageSummary(legacy)).toBeNull();expect(input(fixture(),false)).not.toContain('fixture-pair');
  const html=input(fixture());expect(html).toContain('Paired run history');expect(html).toContain('View in Results');expect(html).toContain('Cancel paired run');expect(html).toContain('Cell diagnostics do not qualify an Ibex flow');
  const pending=input(fixture('cancel_pending'));expect(pending).toContain('Cancellation requested');expect(pending).not.toContain('Cancel paired run');
 });
 it('shows selected stage progress in the existing comparison without inventing PPA or GDS',()=>{
  const run=fixture();run.stagedProgress!.stages.push({stage:'final-gds',status:'verified'});
  const html=renderToStaticMarkup(createElement(DtcoResults,{rows:[],pairedRuns:[run],selectedIds:['paired:fixture-pair:reference'],onSelect(){},active:true}));
  expect(html).toContain('Running · Clock tree');expect(html).toContain('Unavailable');expect(html).not.toContain('/preview');expect(html).not.toContain('/download');expect(html).not.toContain('Same-plan paired Ibex PPA radar');expect(html).not.toContain('<details open');
 });
 it('uses the authenticated API and existing poll lifecycle to update stage views and discard a switched owner',async()=>{
  vi.useFakeTimers();const fence=new CellArchitectureOwnerFence('owner-a'),generation=fence.select('owner-a');let rows:AcgPairedReadRun[]=[];
  const fetcher=vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({data:[fixture()]}),{status:200})).mockResolvedValueOnce(new Response(JSON.stringify({data:[fixture('cancel_pending')]}),{status:200}));fetcher.mockResolvedValueOnce(new Response(JSON.stringify({data:[fixture('blocked','failed_clean')]}),{status:200}));vi.stubGlobal('fetch',fetcher);
  const stop=pollCellWorkflows({read:async signal=>(await readPairedIbexRuns(signal)).data,accept:value=>{rows=value;},reject:error=>{throw error;},active:()=>true,current:()=>fence.current(generation),delayMs:10});
  await vi.advanceTimersByTimeAsync(10);expect(progress(rows[0])).toContain('Running · Clock tree');expect(fetcher.mock.calls[0][0]).toBe('/api/acg-cellgen/paired-runs');expect(fetcher.mock.calls[0][1]).toMatchObject({credentials:'include',cache:'no-store'});
  await vi.advanceTimersByTimeAsync(10);expect(input(rows[0])).toContain('Cancellation requested');
  fence.select('owner-b');await vi.advanceTimersByTimeAsync(20);expect(fetcher).toHaveBeenCalledTimes(3);expect(input(rows[0])).toContain('Cancellation requested');expect(input(rows[0])).not.toContain('Failed · Clock tree');stop();
 });
});
