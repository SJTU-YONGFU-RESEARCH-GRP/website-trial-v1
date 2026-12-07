"""Independently exercise the published DFF data constraint brackets on the same PEX circuit."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import subprocess

from dff_producer import crossings,netlist_ports
from m02_7t_dff_catalog import load,read,ref
from m02_ibex_finish_from_floorplan import checked,save
from m02_release_data_constraints import ARCS,replay


def direct_deck(request,kind,rising,offset):
    pins=request['pins']
    conditions = load(request['timingEvidence'])['conditions']
    expected = dict(vddV=1.8, temperatureC=25, thresholdV=.9, fullRampSeconds=20e-12,
                    maxClockToQDegradation=.1)
    if (any(conditions.get(key) != value for key, value in expected.items())
            or any(request['conditions'].get(key) != expected[key] for key in ('vddV','temperatureC'))
            or request['asyncControl']['activeLevel'] != 'low'):
        raise ValueError('Operating conditions differ from the independent DFF stimulus')
    load_f=conditions['loadFarads']
    ports=netlist_ports(str(checked(request['extractedNetlist'])),request['cellName'])
    if set(ports)!=set(pins.values()) or len(ports)!=6:
        raise ValueError('Invalid extracted DFF pins')
    target=int(rising if kind=='setup' else not rising)
    def edge(t,after):
        return f'{t-10}p {(1-after)*1.8} {t+10}p {after*1.8}'
    event=10000-offset if kind=='setup' else 10000+offset
    # A hold challenge first places the value to capture on D, then withdraws it.
    pre='' if kind=='setup' else ' '+edge(7700,target)
    data=f'0 {(1-target)*1.8}'+pre+' '+edge(event,int(rising))
    return f"""* Direct data constraint, independently timed initialization and capture
.include "{checked(request['modelEntry'])}"
.include "{checked(request['extractedNetlist'])}"
.temp 25
.options method=gear maxord=2
Vdd {pins['VDD']} 0 1.8
Vss {pins['VSS']} 0 0
Vcontrol {pins['async']} 0 1.8
Vclock {pins['CLK']} 0 PWL(0 0 {edge(4000,1)} {edge(7000,0)} {edge(10000,1)})
Vdata {pins['D']} 0 PWL({data})
Xdut {' '.join(ports)} {request['cellName']}
Cl {pins['Q']} 0 {load_f}
.control
set wr_singlescale
set numdgt=17
tran 4p 17n 0 4p
wrdata waveform.dat v({pins['Q']}) v({pins['CLK']}) v({pins['D']}) v({pins['async']})
quit
.endc
.end
"""


def classify(wave,kind,rising,offset):
    rows=[list(map(float,line.split())) for line in wave.read_text().splitlines()]
    if (not rows or rows[0][0]>4e-12 or rows[-1][0]<16.999e-9 or
            any(len(r)!=5 or not all(math.isfinite(v) for v in r) or abs(r[4]-1.8)>.01 for r in rows)
            or any(not 0<b[0]-a[0]<=4.01e-12 for a,b in zip(rows,rows[1:]))):
        raise ValueError('Incomplete direct transient')
    def exact_edges(col,up,expected):
        events=crossings(rows,col,.9,up)
        if len(events)!=len(expected) or any(abs(t*1e12-e)>.05 for t,e in zip(events,expected)):
            raise ValueError('Direct fixture input edges differ')
        return events
    _,clock=exact_edges(2,True,[4000,10000])
    exact_edges(2,False,[7000])
    exact_edges(3,rising,[10000+offset*(1 if kind=='hold' else -1)])
    exact_edges(3,not rising,[7700] if kind=='hold' else [])
    target=rising if kind=='setup' else not rising
    def settled(v,bit): return v>=1.44 if bit else v<=.36
    if not all(settled(r[1],not target) for r in rows if 9.5e-9<=r[0]<=9.99e-9):
        raise ValueError('Direct DFF failed initial capture')
    after=[r for r in rows if r[0]>=9.5e-9]
    hits=crossings(after,1,.9,target)
    captured=(len(hits)==1 and hits[0]>=clock and not crossings(after,1,.9,not target)
              and all(settled(r[1],target) for r in rows if r[0]>=15e-9))
    return (hits[0]-clock)*1e12 if captured else None


def crosscheck(index,name,out,*,verify_only=False):
    snapshot=read(index)
    cell = name.split('-')[0]
    return check_acquisition(snapshot['cells'][cell]['request'], snapshot['arcs'][name], name, out,
                             verify_only=verify_only)


def check_acquisition(req, arc, name, out, *, verify_only):
    cell,kind,edge=name.split('-')
    request=load(req)
    if request['asyncControl']['kind'] != cell:
        raise ValueError('Selected data arc uses another asynchronous control')
    if replay(checked(arc['result']).parent,req,kind,edge)!=arc or arc['status']!='bracketed':
        raise ValueError('Expected a bracketed LibCharX acquisition')
    for binding in [request['ngspice'],request['spinit'],*request['models']]:
        checked(binding)
    lo,hi=arc['failPassBracketPs']
    baselines=arc.get('relaxedOffsetsPs',[1500,1000])
    identity=dict(request=req,libcharx=arc['result'],arc=name)
    if verify_only and not (out/'crosscheck.json').exists():
        raise ValueError('Missing independent crosscheck receipt')
    out.mkdir(parents=True,exist_ok=True)
    with (out/'crosscheck.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        binding=out/'inputs.json'
        if binding.exists() and read(binding)!=identity: raise ValueError('Different data arc in this folder')
        if verify_only and not binding.exists(): raise ValueError('Missing crosscheck identity')
        if not binding.exists(): save(binding,identity)
        trials={}
        for offset in [*baselines,lo,hi]:
            trial=out/str(offset)
            body=direct_deck(request,kind,edge=='rise',offset)
            completed=trial/'capture.json'
            if completed.exists():
                observed=read(completed)
                if checked(observed['deck']).read_text()!=body: raise ValueError('Direct deck changed')
                wave=checked(observed['waveform'])
                if (checked(observed['deck'])!=trial/'direct.cir' or wave!=trial/'waveform.dat' or
                        checked(observed['log'])!=trial/'ngspice.log'):
                    raise ValueError('Direct trial uses an artifact from another acquisition')
            else:
                if verify_only: raise ValueError('Missing direct sample')
                trial.mkdir(exist_ok=True)
                deck=trial/'direct.cir'
                deck.write_text(body)
                log=trial/'ngspice.log'
                wave=trial/'waveform.dat'
                with log.open('w') as stream:
                    subprocess.run([request['ngspice']['path'],'-b',deck.name],cwd=trial,check=True,timeout=210,
                                   env=dict(os.environ,HOME=str(trial),SPICE_SCRIPTS=str(Path(request['spinit']['path']).parent),
                                            OMP_NUM_THREADS='1'),stdout=stream,stderr=subprocess.STDOUT)
                observed=dict(deck=ref(deck),waveform=ref(wave),log=ref(log))
            value=classify(wave,kind,edge=='rise',offset)
            row=dict(observed,clockToQPs=value)
            if completed.exists() and row!=observed: raise ValueError('Direct measurement changed')
            if not completed.exists(): save(completed,row)
            trials[str(offset)]=row
        delays=[trials[str(k)]['clockToQPs'] for k in (*baselines,lo,hi)]
        first,second,failed,passed=delays
        if first is None or second is None or abs(first-second)>5:
            raise ValueError('Direct relaxed delays do not settle')
        limit=first*1.1
        same=(failed is None or failed>limit) and passed is not None and passed<=limit
        relative=abs(first-arc['baselineSeconds']*1e12)/abs(arc['baselineSeconds']*1e12)
        result=dict(**identity,trials=trials,bracketPs=[lo,hi],directLimitPs=limit,
                    baselineRelativeDifference=relative,matchingBracket=same,verified=same and relative<=.05,
                    simulator=request['ngspice'],scope='Two independent stimulus generators, shared physical model and simulator')
        receipt=out/'crosscheck.json'
        if receipt.exists():
            if read(receipt)!=result: raise ValueError('Independent DFF evidence changed')
        else:
            save(receipt,result)
        return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('index',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--arc',choices=ARCS,action='append')
    p.add_argument('--check-only',action='store_true')
    args=p.parse_args()
    results=[]
    for arc in args.arc or ARCS:
        result=crosscheck(args.index.resolve(),arc,args.output.resolve()/arc,verify_only=args.check_only)
        print(arc,result['bracketPs'],result['verified'],flush=True)
        results.append(result['verified'])
    raise SystemExit(0 if all(results) else 2)
