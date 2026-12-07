/** OpenSTA finish report, in the pinned ORFS ns/MHz units. This is an STA estimate, not measured silicon frequency. */
export function parsePairedTimingReport(report:string){
 const headers=[...report.matchAll(/^finish report_clock_min_period\s*$/gm)];
 if(headers.length!==1)throw new Error('One clock minimum-period report required');
 const tail=report.slice(headers[0].index!+headers[0][0].length);
 const section=tail.split(/^={3,}\s*$/m)[0];
 const lines=section.split(/\r?\n/).map(x=>x.trim()).filter(x=>x&&!/^-+$/.test(x));
 if(lines.length!==1)throw new Error('Paired Ibex requires one reported clock');
 const match=/^(\S+) period_min = ([0-9]+(?:\.[0-9]+)?) fmax = ([0-9]+(?:\.[0-9]+)?)$/.exec(lines[0]);
 if(!match||match[1]!=='core_clk')throw new Error('Unexpected paired timing clock or format');
 const minimumClockPeriodNs=Number(match[2]),maxFrequencyMHz=Number(match[3]);
 if(!Number.isFinite(minimumClockPeriodNs)||minimumClockPeriodNs<=0||!Number.isFinite(maxFrequencyMHz)||maxFrequencyMHz<=0)throw new Error('Invalid paired timing estimate');
 const halfUnit=(token:string)=>0.5*10**(-(token.split('.')[1]?.length??0));
 const dp=halfUnit(match[2]),df=halfUnit(match[3]);
 if(minimumClockPeriodNs<=dp||1000/(minimumClockPeriodNs+dp)>maxFrequencyMHz+df||1000/(minimumClockPeriodNs-dp)<maxFrequencyMHz-df)throw new Error('Inconsistent timing period/frequency units');
 return {clockName:match[1],minimumClockPeriodNs,maxFrequencyMHz,method:'static-timing-clock-minimum-period' as const,periodUnit:'ns' as const,frequencyUnit:'MHz' as const};
}
