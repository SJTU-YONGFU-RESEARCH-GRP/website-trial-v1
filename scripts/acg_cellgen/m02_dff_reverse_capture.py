"""Measure clock pulse limits for capture back into the asynchronous control's forced state."""
import argparse
import fcntl
import math
import os
import subprocess
from pathlib import Path

from dff_producer import crossings, require, verify
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_measure_dff_clock_pulse import stimulus


def challenge(req, level, width, capacitance):
    idle = int(level=='low')
    forced = int(req['asyncControl']['kind']=='set')
    # First capture the opposite state with a wide edge. Change D back ahead of
    # the challenged clock and reverse D again before the final recapture.
    clock = [(0,idle)]
    if idle:
        clock += [(2390,1),(2410,0)]
    clock += [(5990,0),(6010,1)]
    if not idle:
        clock += [(9490,1),(9510,0)]
    if width:
        clock += [(13990,idle),(14010,1-idle),(13990+width,1-idle),(14010+width,idle)]
    if idle:
        clock += [(20990,1),(21010,0)]
    clock += [(22990,0),(23010,1)]
    data = [(0,1-forced),(10990,1-forced),(11010,forced),(17990,forced),(18010,1-forced)]
    body = stimulus(req,level,width,capacitance).replace("tran 5p 20n 0 5p","tran 5p 28n 0 5p")
    for name,pin,points in [('Vc','CLK',clock),('Vd','D',data)]:
        old, = [line for line in body.splitlines() if line.startswith(name+' ')]
        body = body.replace(old,f"{name} {req['pins'][pin]} 0 PWL("+
                            ' '.join(f'{t}p {1.8*v}' for t,v in points)+')')
    return body


def classify(wave, kind, level, width):
    rows = [tuple(map(float,line.split())) for line in wave.read_text().splitlines()]
    require(rows and 0<=rows[0][0]<5e-12 and rows[-1][0]>=27.999e-9 and
            all(len(r)==5 and all(map(math.isfinite,r)) for r in rows) and
            all(0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:])), 'Incomplete reverse capture waveform')
    forced=kind=='set'
    idle=level=='low'
    def stable(start,end,bit):
        values=[r[1] for r in rows if start<=r[0]*1e12<=end]
        return bool(values) and (min(values)>=1.44 if bit else max(values)<=.36)
    for rise in (True,False):
        expected=([6000] if rise else [2400 if idle else 9500])
        if width:
            expected.append(14000+(width if rise==idle else 0))
        if rise: expected.append(23000)
        elif idle: expected.append(21000)
        for col,times in [(2,expected),(3,[1000] if rise else []),(4,[11000] if rise==forced else [18000])]:
            actual=crossings(rows,col,.9,rise)
            require(len(actual)==len(times) and all(abs(a*1e12-b)<.02 for a,b in zip(actual,times)),
                    'Clock, asynchronous control or data differs from reverse challenge')
    edge=14000+(width if idle else 0)
    require(stable(700,5989,forced) and stable(10900,edge-11,not forced),'Reverse state preparation failed')
    if not width:
        require(stable(10900,27999,not forced),'No-pulse control changed output')
        return 'no-pulse-control'
    hold=[r for r in rows if edge-11<=r[0]*1e12<22989]
    after=[r for r in rows if r[0]*1e12>=22989]
    if (len(crossings(hold,1,.9,forced))==1 and not crossings(hold,1,.9,not forced)
            and stable(17500,22989,forced) and len(crossings(after,1,.9,not forced))==1
            and not crossings(after,1,.9,forced) and stable(26500,27999,not forced)):
        return 'captured-held-recaptured'
    return 'failed-state-sequence'


def measure(release,master,level,out):
    delivery=read(release/'delivery.json')
    qual=load(delivery['qualification'])
    inputs=load(delivery['inputs'])
    selected=load(qual['releaseReadback'])
    source=inputs['pair'][master]['template']
    require(delivery['candidate']==qual['candidate'] and qual['coordinate']==inputs['coordinate']
            and source==selected['cells'][master]['template'] and selected['liberty']==load(qual['plan'])['branches']['treatment']['liberty'],
            'Different selected candidate or Liberty')
    checked(selected['liberty'])
    req=load(source)
    for key in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models','timingEvidence'):
        verify(req[key])
    timing=load(req['timingEvidence'])['conditions']
    cap=timing['loadFarads']
    require(req['master']==master and req['conditions']==dict(corner='tt',temperatureC=25,vddV=1.8)
            and req['asyncControl']['activeLevel']=='low' and req['asyncControl']['kind'] in ('reset','set')
            and req['asyncControl']['pin']==req['pins']['async'] and req['modelSection'] is None
            and timing['fullRampSeconds']==20e-12 and math.isfinite(cap) and cap>0,'Unsupported PVT, pins or timing')
    binding=dict(qualification=delivery['qualification'],request=source,level=level,library=selected['liberty'],
                 producer=ref(Path(__file__).resolve()),capture='rise' if req['asyncControl']['kind']=='set' else 'fall')
    outcomes={}
    def trial(width):
        folder=out/str(width)
        folder.mkdir(exist_ok=True)
        deck,wave,log,receipt=(folder/name for name in ('run.cir','waveform.dat','ngspice.log','trial.json'))
        body=challenge(req,level,width,cap)
        if receipt.is_file():
            old=read(receipt)
            require(old['inputs']==binding and checked(old['deck'])==deck and deck.read_text()==body
                    and checked(old['waveform'])==wave and checked(old['log'])==log,'Archived trial differs')
        else:
            deck.write_text(body)
            with log.open('w') as stream:
                subprocess.run([str(checked(req['ngspice'])),'-b',deck.name],cwd=folder,
                               env=dict(os.environ,HOME=str(folder),SPICE_SCRIPTS=str(checked(req['spinit']).parent),OMP_NUM_THREADS='1'),
                               timeout=120,check=True,stdout=stream,stderr=subprocess.STDOUT)
        state=classify(wave,req['asyncControl']['kind'],level,width)
        result=dict(inputs=binding,widthPs=width,state=state,deck=ref(deck),waveform=ref(wave),log=ref(log))
        if receipt.exists(): require(read(receipt)==result,'Archived reverse classification differs')
        else: save(receipt,result)
        outcomes[width]=ref(receipt)
        return state
    trial(0)
    lo,hi=25,1600
    narrow,wide=trial(lo),trial(hi)
    require(wide=='captured-held-recaptured','Wide reverse capture failed')
    bracket=None
    if narrow=='failed-state-sequence':
        while hi-lo>10:
            mid=(lo+hi)//2
            if trial(mid)=='failed-state-sequence': lo=mid
            else: hi=mid
        bracket=[lo,hi]
    save(out/'screen.json',dict(inputs=binding,trials=outcomes,failPassBracketPs=bracket,
                                scope='Direct reverse capture, one PVT, clock slew and load.'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('master')
    parser.add_argument('level',choices=('high','low'))
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    with (out/'screen.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        measure(args.release.resolve(),args.master,args.level,out)
