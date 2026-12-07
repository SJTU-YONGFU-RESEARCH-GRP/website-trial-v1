"""Bracket a selected DFF's high or low clock pulse from its extracted circuit at one PVT."""
import argparse
import math
import os
import subprocess
from pathlib import Path

from dff_producer import crossings, netlist_ports, require, verify
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save


def stimulus(req, level, width, load):
    pins = req['pins']
    ports = netlist_ports(req['extractedNetlist']['path'], req['cellName'])
    require(len(ports) == len(pins) == 6 and set(ports) == set(pins.values()), 'PEX ports differ')
    idle = int(level == 'low')
    forced = int(req['asyncControl']['kind'] == 'set')
    clock = [(0,idle)]
    if width:
        clock += [(5990,idle),(6010,1-idle),(5990+width,1-idle),(6010+width,idle)]
    if idle:
        clock += [(12990,1),(13010,0)]
    clock += [(14990,0),(15010,1)]
    def pwl(points):
        return 'PWL('+' '.join(f'{t}p {1.8*v}' for t,v in points)+')'
    return f"""* extracted DFF: capture opposing D, retain after data reverses, recapture
.include "{req['modelEntry']['path']}"
.include "{req['extractedNetlist']['path']}"
.temp 25
.options method=gear maxord=2
Vdd {pins['VDD']} 0 1.8
Vss {pins['VSS']} 0 0
Va {pins['async']} 0 {pwl([(0,0),(990,0),(1010,1)])}
Vd {pins['D']} 0 {pwl([(0,1-forced),(9990,1-forced),(10010,forced)])}
Vc {pins['CLK']} 0 {pwl(clock)}
Xdut {' '.join(ports)} {req['cellName']}
Cl {pins['Q']} 0 {load:.17g}
.control
set wr_singlescale
set numdgt=17
tran 5p 20n 0 5p
wrdata waveform.dat v({pins['Q']}) v({pins['CLK']}) v({pins['async']}) v({pins['D']})
quit
.endc
.end
"""


def observe(wave, kind, level, width):
    rows = [tuple(map(float,line.split())) for line in wave.read_text().splitlines()]
    require(len(rows)>3900 and rows[0][0]<5e-12 and rows[-1][0]>=19.999e-9 and
            all(len(r)==5 and all(map(math.isfinite,r)) for r in rows) and
            all(0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:])), 'incomplete waveform')
    idle = level == 'low'
    forced = kind == 'set'
    def edges(col,rise,expected):
        actual = crossings(rows,col,.9,rise)
        require(len(actual)==len(expected) and all(abs(a*1e12-b)<.02 for a,b in zip(actual,expected)),
                'unexpected clock, control or data edge')
    for rise in (True,False):
        clock = []
        if width:
            clock.append(6000+(width if rise==idle else 0))
        if rise: clock.append(15000)
        elif idle: clock.append(13000)
        edges(2,rise,clock)
        edges(3,rise,[1000] if rise else [])
        edges(4,rise,[10000] if rise==forced else [])
    def stable(start,end,bit):
        return all((r[1]>=1.44 if bit else r[1]<=.36) for r in rows if start<=r[0]*1e12<=end)
    edge = 6000+(width if idle else 0)
    require(stable(700,edge-11,forced), 'invalid initialization or premature change')
    if not width:
        require(stable(700,19999,forced), 'no-pulse control changed Q')
        return 'no-pulse-control'
    hold = [r for r in rows if (edge-11)*1e-12<=r[0]<14989e-12]
    capture = crossings(hold,1,.9,not forced)
    back = crossings(hold,1,.9,forced)
    after = [r for r in rows if r[0]>=14989e-12]
    restored = crossings(after,1,.9,forced)
    if (len(capture)==1 and not back and stable(9500,14989,not forced) and
            len(restored)==1 and not crossings(after,1,.9,not forced) and stable(18500,19999,forced)):
        return 'captured-held-recaptured'
    return 'failed-state-sequence'


def measure(release, master, level, out):
    delivery = read(release/'delivery.json')
    qual = read(checked(delivery['qualification']))
    inputs = read(checked(delivery['inputs']))
    selected = read(checked(qual['releaseReadback']))
    source = inputs['pair'][master]['template']
    require(delivery['candidate']==qual['candidate'] and qual['coordinate']==inputs['coordinate'] and
            source==selected['cells'][master]['template'] and
            selected['liberty']==read(checked(qual['plan']))['branches']['treatment']['liberty'], 'wrong selected cell')
    checked(selected['liberty'])
    req = read(checked(source))
    for key in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models','timingEvidence'):
        verify(req[key])
    require(req['master']==master and req['asyncControl']['activeLevel']=='low' and
            req['asyncControl']['pin']==req['pins']['async'] and req['asyncControl']['kind'] in ('reset','set') and
            req['conditions']==dict(corner='tt',temperatureC=25,vddV=1.8) and req['modelSection'] is None,'unsupported cell or PVT')
    condition=read(checked(req['timingEvidence']))['conditions']
    load=condition['loadFarads']
    require(math.isfinite(load) and load>0 and condition['fullRampSeconds']==20e-12,'unsupported load or slew')
    out.mkdir(parents=True,exist_ok=True)
    identity=dict(candidate=qual['candidate'], coordinate=qual['coordinate'], qualification=delivery['qualification'],
                  master=master, request=source, level=level, loadFarads=load, slew20to80Ps=12,
                  classifier=ref(Path(__file__).resolve()))
    trials={}
    def trial(width):
        work=out/str(width)
        work.mkdir(exist_ok=True)
        deck=work/'run.cir'
        wave=work/'waveform.dat'
        log=work/'ngspice.log'
        receipt=work/'trial.json'
        expected=stimulus(req,level,width,load)
        if receipt.exists():
            old=read(receipt)
            require(old['inputs']==identity and old['widthPs']==width and checked(old['deck'])==deck and
                    deck.read_text()==expected and checked(old['waveform'])==wave and checked(old['log'])==log,'trial inputs changed')
        else:
            deck.write_text(expected)
            with log.open('w') as fp:
                subprocess.run([req['ngspice']['path'],'-b',deck.name],cwd=work,stdout=fp,stderr=subprocess.STDOUT,
                    env=dict(os.environ,HOME=str(work),SPICE_SCRIPTS=str(checked(req['spinit']).parent),OMP_NUM_THREADS='1'),
                    timeout=120,check=True)
        state=observe(wave,req['asyncControl']['kind'],level,width)
        result=dict(inputs=identity,widthPs=width,state=state,deck=ref(deck),waveform=ref(wave),log=ref(log))
        if receipt.exists(): require(read(receipt)==result,'waveform classification changed')
        else: save(receipt,result)
        trials[width]=ref(receipt)
        return state
    trial(0)
    lo,hi=25,1600
    low_state,high_state=trial(lo),trial(hi)
    bracket=None
    if low_state=='failed-state-sequence' and high_state=='captured-held-recaptured':
        while hi-lo>10:
            middle=(lo+hi)//2
            if trial(middle)=='failed-state-sequence': lo=middle
            else: hi=middle
        bracket=[lo,hi]
    save(out/'screen.json',dict(inputs=identity,trials=trials,failPassBracketPs=bracket,
         evaluatedEndpointsPs=[lo,hi],scope='Direct PEX state screen at selected load and slew; independent trials and formal qualification pending.'))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('release',type=Path)
    p.add_argument('master')
    p.add_argument('level',choices=('high','low'))
    p.add_argument('out',type=Path)
    args=p.parse_args()
    measure(args.release.resolve(),args.master,args.level,args.out.resolve())
