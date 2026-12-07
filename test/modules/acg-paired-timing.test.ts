import {describe,it,expect} from 'vitest';
import {parsePairedTimingReport} from '../../server/modules/acgCellgen/pairedTiming.ts';
const section=(line:string)=>`finish report_wns\n---\nwns max 0.00\n===\nfinish report_clock_min_period\n---\n${line}\n===\nfinish report_clock_skew\nClock core_clk\n`;
describe('paired STA performance evidence',()=>{
 it('uses the reported clock limit even when WNS is clamped at zero',()=>{
  expect(parsePairedTimingReport(section('core_clk period_min = 11.52 fmax = 86.81'))).toMatchObject({minimumClockPeriodNs:11.52,maxFrequencyMHz:86.81,method:'static-timing-clock-minimum-period'});
 });
 it('rejects missing, duplicate, ambiguous and invalid clock limits',()=>{
  for(const report of ['wns max 0.00',section('core_clk period_min = 11.52 fmax = 86.81').repeat(2),section('core_clk period_min = 0 fmax = 0'),section('core_clk period_min = 11.52 fmax = 86810'),section('other_clk period_min = 11.52 fmax = 86.81'),section('core_clk period_min = 11.52 fmax = 86.81\nother_clk period_min = 12.00 fmax = 83.33')])expect(()=>parsePairedTimingReport(report)).toThrow();
 });
});
