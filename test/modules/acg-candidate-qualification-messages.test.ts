import {expect,it} from 'vitest';
import {hasUnmeasuredLatchHighPulse} from '../../server/modules/acgCellgen/candidateCharacterizationRegistry.ts';
import {qualificationPublicCheck} from '../../server/modules/acgCellgen/candidateQualificationMessages.ts';
const check=(status:string,reason:string)=>qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',status,reason});
it('keeps private verifier details out of public actions',()=>{
 for(const status of ['missing','mismatch','unsupported']){
  const value=check(status,'invalid file: /private/owner/secret.json');
  expect(JSON.stringify(value)).not.toContain('/private/');expect(value.status).toBe(status);
 }
 expect(JSON.stringify(check('missing','selected Liberty measurements absent: /private/master'))).not.toContain('/private/');
});
it('distinguishes missing coverage from a failed two-path comparison without granting success',()=>{
 expect(check('missing','selected Liberty measurements absent: BUF').code).toBe('CHARACTERIZATION_COVERAGE_INCOMPLETE');
 const view=check('mismatch','Selected DFF event-power view differs');
 expect(view.code).toBe('CHARACTERIZATION_SELECTED_VIEW_MISMATCH');expect(view.status).toBe('mismatch');
 const failed=check('mismatch','actual two-path comparison exceeds fixed 5% or is incomplete');
 expect(failed.status).toBe('mismatch');expect(failed.action).toContain('5%');
 expect(check('missing','platform characterization registry absent').code).toBe('CHARACTERIZATION_REGISTRY_MISSING');
});
it('does not diagnose a missing parser when only the requested scope is unsupported',()=>{
 const value=check('unsupported','MX not supported');
 expect(value.action).toContain('scope');expect(value.action).not.toContain('no reviewed parser');
});

it('names only missing masters bound to the treatment selection',()=>{
 const masters=new Set(['DFF_RESET','DFF_SET','LATCH_N']);
 const action=(names:string,branch='treatment')=>qualificationPublicCheck({branch,capability:'measuredCharacterization',status:'missing',reason:'selected Liberty measurements absent: '+names},masters).action;
 expect(action('DFF_RESET,LATCH_N')).toContain('DFF_RESET, LATCH_N');
 expect(action('DFF_RESET,LATCH_N')).not.toContain('DFF_SET');
 expect(action('DFF_RESET,/private/work')).not.toContain('DFF_RESET');
 expect(action('DFF_RESET','reference')).not.toContain('DFF_RESET');
});

it('identifies the missing gate pulse only for the selected latch with verified paired measurements',()=>{
 const masters=new Set(['DFF_SET','LATCH_N']);
 const latches=new Set(['LATCH_N']);
 const action=(names:string)=>qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',status:'missing',reason:'selected Liberty measurements absent: '+names},masters,latches).action;
 expect(action('DFF_SET,LATCH_N')).toContain('minimum high gate pulse width for LATCH_N');
 expect(action('DFF_SET')).not.toContain('gate pulse');
 expect(action('LATCH_N,/private/unbound')).not.toContain('LATCH_N');
});

it('reports verified DFF event coverage only for selected cells with a paired power publication',()=>{
 const masters=new Set(['RESET','SET','LATCH']);
 const show=(names:string)=>qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',status:'missing',
  reason:'selected Liberty measurements absent: '+names},masters,new Set(['LATCH']),new Set(['RESET']));
 const mixed=show('RESET,SET,LATCH');
 expect(mixed.status).toBe('missing');
 expect(mixed.cellActions?.map(row=>row.master)).toEqual(['RESET','SET','LATCH']);
 expect(mixed.cellActions?.find(row=>row.master==='LATCH')?.action).not.toContain('36 power events');
 expect(show('RESET,/private/unbound').cellActions).toBeUndefined();
 expect(mixed.action).toContain('36 power events for RESET.');
 expect(mixed.action).toContain('minimum high gate pulse width for LATCH.');
 expect(show('SET').action).not.toContain('36 power');
 expect(show('RESET,/private/unbound').action).not.toContain('RESET');
});

it('distinguishes published leakage from a DFF awaiting paired publication',()=>{
 const masters=new Set(['RESET','SET']);
 const message=(names:string)=>qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',
  status:'missing',reason:'selected Liberty measurements absent: '+names},masters,new Set(),new Set(['RESET']),
  {quiet:new Set(['RESET']),unpaired:new Set(['SET'])});
 const mixed=message('RESET,SET');
 expect(mixed.action).toContain('12 static leakage states for RESET.');
 expect(mixed.action).toContain('Publish both event-power measurement paths for SET');
 expect(mixed.status).toBe('missing');
 expect(message('SET').action).not.toContain('RESET');
 expect(message('RESET,/private').action).not.toContain('RESET');
});

it('reads the high-pulse gap from the measured comparison',()=>{
 expect(hasUnmeasuredLatchHighPulse({eligibleForFlow:false,unmeasuredLimits:['pulse_G_high']})).toBe(true);
 expect(hasUnmeasuredLatchHighPulse({eligibleForFlow:false,unmeasuredLimits:['setup_D']})).toBe(false);
 expect(hasUnmeasuredLatchHighPulse({eligibleForFlow:true,unmeasuredLimits:[]})).toBe(false);
});

it('shows the selected and measured Liberty power group counts for the affected master only',()=>{
 const masters=new Set(['RESET','SET']);
 const details={quiet:new Set<string>(),unpaired:new Set<string>(),powerGroups:new Map([
  ['RESET',{selected:0,direct:25}],['SET',{selected:9,direct:25}]
 ])};
 const check=qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',status:'missing',
  reason:'selected Liberty measurements absent: RESET'},masters,new Set(),masters,details);
 expect(check.action).toContain('RESET (0 of 25 internal power groups)');
 expect(check.action).not.toContain('SET (9');
 expect(check.status).toBe('missing');
});

it.each([
 ['Selected DFF clock-to-Q timing differs','clock-to-Q'],
 ['Selected DFF asynchronous pulse width differs','pulse width'],
 ['Selected DFF assertion delay or slew differs','control-to-Q'],
 ['Selected DFF input capacitance differs','charge and voltage']
])('identifies the failed waveform check for %s',(reason,detail)=>{
 const value=check('mismatch',reason);
 expect(value.status).toBe('mismatch');
 expect(value.code).toBe('CHARACTERIZATION_SELECTED_VIEW_MISMATCH');
 expect(value.action).toContain(detail);
});

it.each([{tooShort:['failPs'],pass:1021},{tooShort:['failPs','passPs'],pass:713}])('shows only the short endpoints for the affected pulse and master',({tooShort,pass})=>{
 const file={path:'private',sha256:'0'.repeat(64)};
 const clock={failPassPs:[706,pass] as [number,number],source:file,repeats:2};
 const view=qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',status:'missing',
  reason:'selected Liberty measurements absent: RESET,LATCH',verifiedDffEventTables:[{master:'RESET',events:36,
   maxRelativeDifference:0,selectedLiberty:file,clockPulseWidths:{high:{...clock,observationWindow:{
    minimumWindowPs:1000,minimumObservableWidthPs:1021,tooShort}},low:clock}}]},new Set(['RESET','LATCH']));
 expect(view.status).toBe('missing');
 const reset=view.cellActions?.find(row=>row.master==='RESET')?.action;
 expect(reset).toContain('high clock capture test passed at '+pass+' ps');
 expect(reset).toContain(tooShort.length===2?'At 706 ps and 713 ps,':'At 706 ps,');
 expect(reset).toContain('observation is 1021 ps');
 expect(reset).toContain('minimum high clock pulse width remains unverified');
 expect(reset).not.toContain('minimum low clock pulse width remains unverified');
 expect(view.cellActions?.find(row=>row.master==='LATCH')?.action).not.toContain('clock pulse');
});

it.each([
 {stateRuns:undefined, expected:[]},
 {stateRuns:{recovery:8}, expected:['recovery (8 endpoint runs)']},
 {stateRuns:{recovery:8,removal:8}, expected:['recovery (8 endpoint runs)','removal (8 endpoint runs)']}
])('reports only the repeated release measurements bound to the selected cell',({stateRuns,expected})=>{
 const selectedLiberty={path:'verified.lib',sha256:'0'.repeat(64)};
 const view=qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',status:'missing',
  reason:'selected Liberty measurements absent: RESET,SET',verifiedDffEventTables:[{master:'RESET',events:36,
   maxRelativeDifference:0,selectedLiberty,asyncRelease:{passingPs:{recovery:-367,removal:375},stateRuns}}]},
  new Set(['RESET','SET']));
 const reset=view.cellActions?.find(row=>row.master==='RESET')?.action??'';
 expect(reset).toContain('recovery -367 ps, removal 375 ps');
 expect(reset.match(/(?:recovery|removal) \(\d+ endpoint runs\)/g)??[]).toEqual(expected);
 expect(view.cellActions?.find(row=>row.master==='SET')?.action).not.toContain('endpoint runs');
 expect(view.status).toBe('missing');
});
