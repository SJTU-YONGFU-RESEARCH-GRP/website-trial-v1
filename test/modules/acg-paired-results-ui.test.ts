import {createElement} from 'react';
import {describe,it,expect,vi} from 'vitest';
vi.mock('../../src/hooks/usePlotlyChart', () => ({usePlotlyChart: () => ({current:null})}));
import {renderToStaticMarkup} from 'react-dom/server';
import {DtcoResults} from '../../src/pages/dtco/DtcoResults';
import type {AcgPairedReadRun,AcgPairedReadBranch} from '../../shared/contracts/acgPairedIbex';

import { OFFICIAL_HD_TT_LIBERTY_SHA256 } from '../../src/pages/dtco/DtcoPairedIbexResults';

const plan='b'.repeat(64);
function branch(kind:'reference'|'treatment',freq:number):AcgPairedReadBranch{return {kind,status:'succeeded',errorCode:null,result:{metrics:{wnsNs:0,tnsNs:0,powerW:.1,areaUm2:12,irDropV:.01,minimumClockPeriodNs:11.52,fmaxMHz:freq},timing:{clockName:'core_clk',method:'static-timing-clock-minimum-period',periodUnit:'ns',frequencyUnit:'MHz',artifactSha256:'a'.repeat(64)},provenance:{planSha256:plan,libertySha256:kind === 'reference' ? OFFICIAL_HD_TT_LIBERTY_SHA256 : 'c'.repeat(64),lefSha256:'d',commonGdsSha256:'e',sdcSha256:'f'},artifacts:[{id:`gds-${kind}`,role:'gds',sha256:'abc',sizeBytes:10,downloadUrl:`/api/artifacts/gds-${kind}/download`}]}};}
const pair:AcgPairedReadRun={id:'pair',planSha256:plan,status:'succeeded',createdAt:'today',finishedAt:null,branches:[branch('reference',86.81),branch('treatment',91.72)]};
const render=(runs:AcgPairedReadRun[],selectedIds:string[],active=true)=>renderToStaticMarkup(createElement(DtcoResults,{rows:[],selectedIds,onSelect:()=>{},active,pairedRuns:runs}));
describe('paired branches in unified selection',()=>{
 it('keeps each repeat tied to its own reference when four branches are selected',()=>{
  const first=structuredClone(pair), second=structuredClone(pair);
  second.id='repeat-two';
  second.branches[0].result!.metrics.areaUm2=20;
  second.branches[1].result!.metrics.areaUm2=10;
  const ids=[first,second].flatMap(run=>run.branches.map(b=>`paired:${run.id}:${b.kind}`));
  const html=render([first,second],ids);
  expect(html.match(/Same-plan paired Ibex PPA radar/g)).toHaveLength(4);
  expect(html).toContain('-50% vs reference');
  second.branches[1].result!.provenance.sdcSha256='another-sdc';
  const partial=render([first,second],ids);
  expect(partial.match(/Same-plan paired Ibex PPA radar/g)).toHaveLength(2);
  expect(partial).not.toContain('-50% vs reference');
 });
 it('compares treatment against its verified reference and links the exact timing source',()=>{
  const run=structuredClone(pair);
  const [base,trial]=run.branches;
  base.result!.metrics.powerW=0;
  trial.result!.metrics.areaUm2=9;
  trial.result!.artifacts.push({id:'sta',role:'sta',sha256:trial.result!.timing.artifactSha256,
    sizeBytes:100,downloadUrl:'/api/artifacts/sta/download'});
  const ids=['paired:pair:treatment','paired:pair:reference'];
  const html=render([run],ids);
  expect(html).toContain('-25% vs reference');
  expect(html).toContain('+5.66% vs reference');
  expect(html).toContain('Relative change unavailable (zero reference)');
  expect(html).toContain('href="/api/artifacts/sta/download">Download source timing report');
  trial.result!.artifacts.at(-1)!.sha256='0'.repeat(64);
  trial.result!.provenance.sdcSha256='different';
  const mismatched=render([run],ids);
  expect(mismatched).not.toContain('Download source timing report');
  expect(mismatched).not.toContain('% vs reference');
 });

 it('keeps a retained GDS downloadable when previews are inactive',()=>{
  const html=render([pair],['paired:pair:reference'],false);
  expect(html).toContain('/api/artifacts/gds-reference/download');
  expect(html).not.toContain('GDS unavailable');
  expect(html).not.toContain('/api/dtco/artifacts/gds-reference/preview');
 });
 it('renders only actual report download artifacts in the common comparison, with no legacy invented link',()=>{
  const actual=structuredClone(pair);actual.branches[0].result!.artifacts.push({id:'lock',role:'shared-lock',sha256:'a'.repeat(64),sizeBytes:10,downloadUrl:'/api/artifacts/lock/download'});actual.branches[1].result!.artifacts.push({id:'comparison',role:'comparative-ppa',sha256:'b'.repeat(64),sizeBytes:20,downloadUrl:'/api/artifacts/comparison/download'});
  const html=render([actual],['paired:pair:reference','paired:pair:treatment']);expect(html).toContain('/api/artifacts/lock/download');expect(html).toContain('/api/artifacts/comparison/download');expect(html).toContain('Paired comparison reports');
  expect(render([pair],['paired:pair:reference','paired:pair:treatment'])).not.toContain('/api/artifacts/comparison/download');
 });

 it('shows the retained scoped notice beside metrics before collapsed details, without inventing normal assumptions',()=>{
  // Synthetic read-model fixture only; this does not represent a completed native run.
  const notice='Normal operation: reset/set inactive; startup excluded';
  const scoped=structuredClone(pair);
  scoped.branches[0].result!.operatingMode={notice,activityModel:'input-default-and-consumer-propagation',activityPolicySha256:'9'.repeat(64),fullAsyncModeAvailable:false};
  const html=render([scoped],['paired:pair:reference']);
  const visible=html.split('<details class="dtco-combined-details">')[0];
  expect(visible).toContain('WNS (ns): 0');
  expect(visible).toContain(`<small>${notice}</small>`);
  expect(html).toContain('<details class="dtco-combined-details">');
  expect(html.split('<details class="dtco-combined-details">')[1]).toContain(notice);
  const normal=render([pair],['paired:pair:reference']).split('<details class="dtco-combined-details">')[0];
  expect(normal).not.toContain(notice);
  expect(normal).not.toContain('Historical declared activity');
  const unavailable=structuredClone(scoped);unavailable.branches[0].result=null;
  expect(render([unavailable],['paired:pair:reference'])).not.toContain(notice);
 });
 it('shows first-pair verification status beside metrics, with real artifact links and collapsed technical details',()=>{const first=structuredClone(pair);first.branches[0].result!.stagedFinal={finalSealSha256:'a'.repeat(64),commonLockSha256:'b'.repeat(64),reproducibility:'pending',interaction:'pending',m2Acceptance:'pending'};const html=render([first],['paired:pair:reference']);const visible=html.split('<details class="dtco-combined-details">')[0];expect(visible).toContain('Reproducibility: pending');expect(visible).toContain('Interaction: pending');expect(visible).toContain('M2 acceptance: pending');expect(html).toContain('/api/artifacts/gds-reference/download');expect(html).not.toContain('<details open');expect(render([pair],['paired:pair:reference'])).not.toContain('M2 acceptance:');});
 it('shows scoped assumptions only for selected verified records',()=>{
  const scoped=structuredClone(pair);scoped.branches[0].result!.operatingMode={notice:'Normal operation: reset/set inactive; startup excluded',activityModel:'input-default-and-consumer-propagation',activityPolicySha256:'9'.repeat(64),fullAsyncModeAvailable:false};
  expect(render([scoped],[])).not.toContain('Normal operation: reset/set inactive; startup excluded');
  const shown=render([scoped],['paired:pair:reference']);expect(shown).toContain('Normal operation: reset/set inactive; startup excluded');expect(shown).toContain('input-default-and-consumer-propagation');expect(shown).toContain('9'.repeat(64));
  expect(render([pair],['paired:pair:reference'])).toContain('Historical declared activity; see retained artifacts');
 });
 it('retains each measured branch but suppresses the shared radar when comparison inputs differ',()=>{
  for(const change of ['clock','constraints','physical','lock']){
   const run=structuredClone(pair);
   const result=run.branches[1].result!;
   if(change==='clock')result.timing.clockName='peripheral_clk';
   if(change==='constraints')result.provenance.sdcSha256='0'.repeat(64);
   if(change==='physical')result.provenance.commonGdsSha256='1'.repeat(64);
   if(change==='lock')result.sharedLock={commonSha256:'2'.repeat(64)};
   const html=render([run],['paired:pair:reference','paired:pair:treatment']);
   expect(html).toContain('/api/artifacts/gds-reference/download');
   expect(html).toContain('/api/artifacts/gds-treatment/download');
   expect(html).not.toContain('Same-plan paired Ibex PPA radar');
  }
 });
 it('hides unselected data, compares only selected siblings and gates radar on verified common plan',()=>{
  const empty=render([pair],[]);expect(empty).not.toContain('86.81');expect(empty).not.toContain('Selected paired Ibex evidence');expect(empty).not.toContain('Same-plan paired Ibex PPA radar');
  const one=render([pair],['paired:pair:reference']);expect(one).toContain('86.81');expect(one).not.toContain('91.72');expect(one).toContain('/api/dtco/artifacts/gds-reference/preview');expect(one).not.toContain('Same-plan paired Ibex PPA radar');
  const both=render([pair],['paired:pair:reference','paired:pair:treatment']);expect(both).toContain('86.81');expect(both).toContain('91.72');expect(both).toContain('Same-plan paired Ibex PPA radar');expect(both.match(/Same-plan paired Ibex PPA radar:/g)).toHaveLength(2);expect(both).toContain('Both charts use the same scale');expect(both).toContain('Reference (official)');expect(both).toContain('Same-plan paired Ibex PPA radar: Treatment"');expect(both).toContain('The selected branches use different timing libraries.');expect(both).toContain('<line');expect(both).toContain('Download gds');expect(both).toContain('static-timing-clock-minimum-period');expect(both).toContain('dtco-combined-details');
  const partial={...pair,branches:[pair.branches[0],{...pair.branches[1],status:'failed',errorCode:'TOOL_CRASH',result:null}]};const fail=render([partial],['paired:pair:reference','paired:pair:treatment']);expect(fail).toContain('TOOL_CRASH');expect(fail).toContain('Unavailable');expect(fail).not.toContain('Same-plan paired Ibex PPA radar');
  const untrusted=structuredClone(pair);untrusted.branches[1].result!.provenance.planSha256='different';expect(render([untrusted],['paired:pair:reference','paired:pair:treatment'])).not.toContain('Same-plan paired Ibex PPA radar');
 });
});
