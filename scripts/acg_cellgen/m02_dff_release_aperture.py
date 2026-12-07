"""Measure an extracted DFF's asynchronous release relative to one rising clock edge."""
import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import subprocess

from dff_producer import crossings, netlist_ports, ref, require, verify


def deck(req, offset_ps, load_ff):
    pins = req['pins']
    control = req['asyncControl']
    ports = netlist_ports(req['extractedNetlist']['path'], req['cellName'])
    require(len(ports) == len(pins) == len(set(ports)) and set(ports) == set(pins.values()), 'PEX port mismatch')
    require(control['pin'] == pins['async'] and control['activeLevel'] == 'low'
            and control['kind'] in ('set','reset'), 'unsupported asynchronous input')
    require(req['conditions'] == {'corner':'tt','temperatureC':25,'vddV':1.8}
            and req['modelSection'] is None, 'unsupported model or PVT')
    t = 4000 + offset_ps
    data = 1.8 if control['kind'] == 'reset' else 0
    return f"""* PEX release aperture: async asserted at startup; data opposes forced Q
.include "{req['modelEntry']['path']}"
.include "{req['extractedNetlist']['path']}"
.temp 25
.options method=gear maxord=2
Vdd {pins['VDD']} 0 1.8
Vss {pins['VSS']} 0 0
Vd {pins['D']} 0 {data}
Va {pins['async']} 0 PWL(0 0 {t-10}p 0 {t+10}p 1.8)
Vc {pins['CLK']} 0 PWL(0 0 3990p 0 4010p 1.8)
Xdut {' '.join(ports)} {req['cellName']}
Cl {pins['Q']} 0 {load_ff}f
.control
set wr_singlescale
set numdgt=17
tran 5p 12n 0 5p
wrdata waveform.dat v({pins['Q']}) v({pins['CLK']}) v({pins['async']}) v({pins['D']})
quit
.endc
.end
"""


def libchar_deck(req,offset,load_ff):
    from libcharx.config import CellConfig, PinConfig, PinDirection, SequentialCellConfig
    from libcharx.sequential_characterization import build_constraint_testbench, _TransitionScenario
    pins=req['pins']
    ports=netlist_ports(req['extractedNetlist']['path'],req['cellName'])
    directions={pins['VDD']:PinDirection.POWER,pins['VSS']:PinDirection.GROUND,pins['Q']:PinDirection.OUTPUT}
    cell=CellConfig(name=req['cellName'],netlist_path=req['extractedNetlist']['path'],clock_pin=pins['CLK'],
                    pins=[PinConfig(name=p,direction=directions.get(p,PinDirection.INPUT)) for p in ports],
                    is_sequential=True,sequential=SequentialCellConfig(data_pin=pins['D'],output_pin=pins['Q'],
                                                                      next_state=pins['D']))
    forced=int(req['asyncControl']['kind']=='set')
    control=pins['async']
    before={pins['D']:1-forced,control:0}
    scenario=_TransitionScenario(pin=control,direction='rise',before=before,after=dict(before,**{control:1}),
                                 before_q=forced,after_q=1-forced)
    text,edge,_=build_constraint_testbench(cell=cell,ports=ports,includes=[req['modelEntry']['path']],
        vdd=1.8,temp_c=25,load_f=load_ff*1e-15,clock_slew_s=12e-12,constrained_slew_s=12e-12,
        scenario=scenario,constraint_kind='setup',offset_s=-offset*1e-12,cycle_time_s=5e-9,settle_time_s=3e-9)
    require(abs(edge-8e-9)<1e-18 and text.endswith('.end\n'),'unexpected LibCharX clock')
    vectors=' '.join('v('+pins[k]+')' for k in ('Q','CLK','async','D'))
    return text[:-5]+f'.save v({pins["D"]})\n.options method=gear maxord=2\n.control\nset wr_singlescale\nset numdgt=17\ntran 5p 16n 0 5p\nwrdata waveform.dat {vectors}\nquit\n.endc\n.end\n'


def observation(path, kind, offset, engine="direct"):
    libchar = engine=="libcharx"
    anchor = 8e-9 if libchar else 4e-9
    rows = [tuple(map(float,s.split())) for s in path.read_text().splitlines()]
    require(len(rows)>2000 and all(len(r)==5 and all(map(math.isfinite,r)) for r in rows)
            and rows[0][0]<0.01e-9 and rows[-1][0]>=anchor+7.999e-9
            and all(0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:])), 'incomplete trace')
    edges = [crossings(rows,col,0.9,True) for col in (2,3)]
    falls = crossings(rows,2,0.9,False)
    require(len(edges[0])==(2 if libchar else 1) and len(edges[1])==1 and
            not crossings(rows,3,0.9,False),'clock or async release missing or repeated')
    if libchar:
        require(len(falls)==1 and abs(falls[0]-5.5e-9)<1e-14 and abs(edges[0][0]-3e-9)<1e-14,
                'incorrect LibCharX initialization clock')
    else:
        require(not falls,'unexpected falling clock')
    clock, release = edges[0][-1], edges[1][0]
    require(abs(clock-anchor)<1e-14 and abs((release-clock)*1e12-offset)<0.01,'wrong stimulus timing')
    forced = int(kind=='set')
    def level(v,bit):
        return v>=1.44 if bit else v<=0.36
    require(all(level(r[4],1-forced) for r in rows), 'incorrect data')
    pre = [r for r in rows if anchor-2.4e-9<=r[0]<=anchor-2e-9]
    post = [r for r in rows if anchor+6e-9<=r[0]<=anchor+8e-9]
    require(all(level(r[1],forced) and level(r[2],0) and level(r[3],0) for r in pre)
            and all(level(r[2],1) and level(r[3],1) for r in post), 'incorrect initialization or release')
    history = [r for r in rows if r[0]>=anchor-2e-9]
    require(all(level(r[1],forced) for r in history if r[0]<clock-10e-12),
            'Q changed before the rising clock ramp')
    target_edges = crossings(history,1,0.9,not forced)
    reverse_edges = crossings(history,1,0.9,bool(forced))
    if all(level(r[1],1-forced) for r in post):
        if len(target_edges)==1 and not reverse_edges and target_edges[0]>=clock:
            return dict(state='captured',clockToQSeconds=target_edges[0]-clock)
    if all(level(r[1],forced) for r in post) and not target_edges and not reverse_edges:
        return dict(state='retained',clockToQSeconds=None)
    return dict(state='unsettled',clockToQSeconds=None)


def observed(path, kind, offset):
    return observation(path,kind,offset)['state']


def measure(req_path,out,load_ff,resolution,*,recovery=False,reuse=None,engine="direct"):
    require(math.isfinite(load_ff) and load_ff>0 and 1<=resolution<=100,'invalid load or resolution')
    req = json.loads(req_path.read_text())
    for key in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models'):
        verify(req[key])
    identity = ref(req_path)
    out.mkdir(exist_ok=True)
    with (out/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        run_trials(req,identity,out,load_ff,resolution,recovery,reuse,engine)


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,indent=2)+'\n')
    temp.replace(path)


def run_trials(req,identity,out,load_ff,resolution,recovery,reuse,engine):
    source = dict(request=identity,loadFf=load_ff,resolutionPs=resolution,
                  protocol=ref(Path(__file__).resolve()),recovery=recovery,engine=engine)
    if engine=='libcharx':
        import libcharx.sequential_characterization as builder
        source['benchGenerator']=ref(Path(builder.__file__))
    metadata = out/'inputs.json'
    if metadata.exists():
        require(json.loads(metadata.read_text())==source,'run directory belongs to different inputs')
    else:
        require(set(out.iterdir())=={out/'run.lock'},'unbound existing run directory')
        save(metadata,source)
    env = dict(os.environ,HOME=str(out),SPICE_SCRIPTS=str(Path(req['spinit']['path']).parent),OMP_NUM_THREADS='1')
    prior = {}
    if reuse:
        archive = json.loads(reuse.read_text())
        require(archive['request']['sha256']==identity['sha256'] and archive['loadFf']==load_ff and
                archive['extracted']==req['extractedNetlist'] and archive['model']==req['modelEntry'],
                'reused acquisition belongs to another cell or load')
        prior = archive['trials']
    trials = {}
    def trial(offset):
        base = out/f'offset-{offset}ps'
        record = out/f'trial-{offset}ps.json'
        expected = (libchar_deck if engine=='libcharx' else deck)(req,offset,load_ff)
        if record.exists() or str(offset) in prior:
            sample = json.loads(record.read_text()) if record.exists() else prior[str(offset)]
            verify(sample)
            require(Path(sample['deck']['path']).read_text()==expected,
                    'stored trial differs from current measurement')
            obs = observation(Path(sample['waveform']['path']),req['asyncControl']['kind'],offset,engine)
            if obs['state']!=sample['state']:
                require(not record.exists() and 'clockToQSeconds' not in sample and
                        obs['state']=='unsettled','archived state differs from waveform')
                sample = dict(sample,previousClassification=sample['state'],sourceArchive=ref(reuse))
            sample = dict(sample,**obs)
            trials[str(offset)] = sample
            save(record,sample)
            return sample['state']
        work = base
        attempt = 0
        while work.exists():
            attempt += 1
            work = out/f'{base.name}-attempt-{attempt}'
        work.mkdir()
        stimulus = work/'run.cir'
        stimulus.write_text(expected)
        with (work/'ngspice.log').open('w') as log:
            subprocess.run([req['ngspice']['path'],'-b',stimulus.name],cwd=work,
                           env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=120)
        trace = work/'waveform.dat'
        obs = observation(trace,req['asyncControl']['kind'],offset,engine)
        trials[str(offset)] = dict(**obs,deck=ref(stimulus),waveform=ref(trace),log=ref(work/'ngspice.log'))
        save(record,trials[str(offset)])
        return obs['state']
    early,late = -1000,1000
    first,last = trial(early),trial(late)
    status = 'ENDPOINTS_UNRESOLVED'
    if (first,last)==('captured','retained'):
        while late-early>resolution:
            mid = (late+early)//2
            state = trial(mid)
            if state=='unsettled':
                break
            if state=='captured':
                early=mid
            else:
                late=mid
        status = 'STATE_BOUNDARY_BRACKETED' if late-early<=resolution else 'UNSETTLED_INTERIOR'
    removal_result = None
    if first=='captured' and last=='retained':
        # A temporary output reversal fails removal even if the final value returns to reset/set.
        left,right=early,late
        while right-left>resolution:
            mid=(left+right)//2
            state=trials[str(mid)]['state'] if str(mid) in trials else trial(mid)
            if state=='retained':
                right=mid
            else:
                left=mid
    recovery_result = None
    if recovery:
        timing = req['timingEvidence']
        verify(timing)
        policy = json.loads(Path(timing['path']).read_text())['conditions']
        fraction = policy['maxClockToQDegradation']
        require(fraction==0.1 and math.isclose(policy['loadFarads'],load_ff*1e-15,rel_tol=1e-12)
                and math.isclose(policy['fullRampSeconds'],20e-12,rel_tol=1e-12),'unsupported timing policy')
        recovery_result = dict(status='BASELINE_UNRESOLVED',timingPolicy=timing,maxDegradation=fraction)
        if first=='captured' and trial(-1500)=='captured':
            baseline = trials['-1500']['clockToQSeconds']
            second = trials['-1000']['clockToQSeconds']
            limit = baseline*(1+fraction)
            recovery_result.update(baselineSeconds=baseline,baselineCrosscheckSeconds=second,limitSeconds=limit)
            # A second early release must reproduce baseline within one sampling step.
            if baseline>0 and abs(baseline-second)<=5e-12 and second<=limit and last=='retained':
                low,high = -1000,1000
                while high-low>resolution:
                    mid = (low+high)//2
                    if str(mid) not in trials:
                        trial(mid)
                    obs = trials[str(mid)]
                    if obs['state']=='captured' and obs['clockToQSeconds']<=limit:
                        low=mid
                    else:
                        high=mid
                passing = [int(k) for k,v in trials.items() if v['state']=='captured' and v['clockToQSeconds']<=limit]
                failing = [int(k) for k in trials if int(k) not in passing]
                if max(passing)<min(failing):
                    low,high=max(passing),min(failing)
                    recovery_result.update(status='DIRECT_RECOVERY_BRACKETED',releaseOffsetBracketPs=[low,high],
                                           recoveryTimeBracketPs=[-high,-low])
                else:
                    recovery_result.update(status='NONMONOTONIC_SAMPLES')
    # Recovery probes can further narrow or contradict the removal boundary.
    if first=='captured' and last=='retained':
        failed=[int(k) for k,v in trials.items() if v['state']!='retained']
        passed=[int(k) for k,v in trials.items() if v['state']=='retained']
        left,right=max(failed),min(passed)
        if 0<right-left<=resolution:
            removal_result=dict(status='REMOVAL_BRACKETED',removalTimeBracketPs=[left,right])
        else:
            removal_result=dict(status='NONMONOTONIC_SAMPLES')
    verify(identity)
    result = dict(status=status,request=identity,extracted=req['extractedNetlist'],model=req['modelEntry'],
                  removal=removal_result,recovery=recovery_result,engine=engine,inputs=ref(metadata),activePin=req['pins']['async'],master=req['master'],loadFf=load_ff,fullRampPs=20,
                  offsetConvention='async release minus rising clock at 50% VDD, ps',
                  trials=trials,bracketPs=[early,late] if (first,last)==('captured','retained') else None,
                  scope='Single stimulus generator and simulator path. Recovery, when requested, additionally requires bounded clock-to-Q degradation.')
    save(out/'result.json',result)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--load-ff',type=float,required=True)
    parser.add_argument('--resolution-ps',type=int,default=10)
    parser.add_argument('--recovery',action='store_true',help='Also measure the signed 10% clock-to-Q recovery boundary')
    parser.add_argument('--reuse',type=Path,help='Validated previous result for this request and load')
    parser.add_argument('--engine',choices=('direct','libcharx'),default='direct')
    a=parser.parse_args()
    measure(a.request.resolve(),a.out.resolve(),a.load_ff,a.resolution_ps,recovery=a.recovery,reuse=a.reuse,engine=a.engine)
