"""Bracket data setup and hold on the selected extracted DFF, at its recorded timing workpoint."""
import argparse
import math
import os
from pathlib import Path
import subprocess

import libcharx.sequential_characterization as generator
from libcharx.config import CellConfig, PinConfig, PinDirection, SequentialCellConfig
from dff_producer import crossings, netlist_ports
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save


def measure(request, out, kind, direction):
    req = read(request)
    pins = req['pins']
    extraction = checked(req['extractedNetlist'])
    model = checked(req['modelEntry'])
    for file in req['models']:
        checked(file)
    checked(req['extractionEvidence'])
    simulator, startup = checked(req['ngspice']), checked(req['spinit'])
    policy = read(checked(req['timingEvidence']))['conditions']
    if (req['modelSection'] is not None or req['conditions'] != dict(corner='tt',temperatureC=25,vddV=1.8)
            or req['asyncControl']['activeLevel'] != 'low' or req['asyncControl']['pin'] != pins['async']
            or policy['maxClockToQDegradation'] != 0.1 or policy['fullRampSeconds'] != 20e-12):
        raise ValueError('Unsupported model, timing workpoint or control')
    ports = netlist_ports(str(extraction),req['cellName'])
    if len(ports) != len(set(ports)) or set(ports) != set(pins.values()):
        raise ValueError('Extracted ports differ')
    directions={pins['VDD']:PinDirection.POWER,pins['VSS']:PinDirection.GROUND,pins['Q']:PinDirection.OUTPUT}
    cell=CellConfig(name=req['cellName'],netlist_path=str(extraction),clock_pin=pins['CLK'],
                    pins=[PinConfig(name=p,direction=directions.get(p,PinDirection.INPUT)) for p in ports],
                    is_sequential=True,sequential=SequentialCellConfig(data_pin=pins['D'],output_pin=pins['Q'],next_state=pins['D']))
    rising = direction=='rise'
    before={pins['D']:int(not rising),pins['async']:1}
    scenario=generator._TransitionScenario(pin=pins['D'],direction=direction,before=before,
            after=dict(before,**{pins['D']:int(rising)}),before_q=int(not rising),after_q=int(rising))
    out.mkdir(parents=True,exist_ok=False)
    trials={}
    def sample(offset):
        folder=out/str(offset)
        folder.mkdir()
        text,edge,_=generator.build_constraint_testbench(cell=cell,ports=ports,includes=[str(model)],
            vdd=1.8,temp_c=25,load_f=policy['loadFarads'],clock_slew_s=12e-12,constrained_slew_s=12e-12,
            scenario=scenario,constraint_kind=kind,offset_s=offset*1e-12,cycle_time_s=5e-9,settle_time_s=3e-9)
        includes=[line for line in text.splitlines() if line.lower().startswith('.include ')]
        if (includes != [f'.include "{model}"',f'.include "{extraction}"'] or
                not text.endswith('.end\n') or abs(edge-8e-9)>1e-15):
            raise ValueError('Unexpected generated fixture or circuit closure')
        vectors=' '.join('v('+pins[k]+')' for k in ('Q','CLK','D','async'))
        deck=folder/'test.cir'
        deck.write_text(text[:-5]+f'.save v({pins["async"]})\n.options method=gear maxord=2\n.control\nset wr_singlescale\nset numdgt=17\ntran 5p 16n 0 5p\nwrdata waveform.dat {vectors}\nquit\n.endc\n.end\n')
        with (folder/'ngspice.log').open('w') as log:
            subprocess.run([simulator,'-b',deck],cwd=folder,env=dict(os.environ,HOME=str(folder),SPICE_SCRIPTS=str(startup.parent),
                           OMP_NUM_THREADS='1'),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
        wave=folder/'waveform.dat'
        rows=[list(map(float,s.split())) for s in wave.read_text().splitlines()]
        if (not rows or not all(len(r)==5 and all(math.isfinite(v) for v in r) and r[4]>=1.44 for r in rows)
                or rows[0][0]>1e-11 or rows[-1][0]<15.99e-9 or any(not 0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:]))):
            raise ValueError('Invalid waveform or active asynchronous control')
        def edges(column,up,expected):
            times=crossings(rows,column,.9,up)
            if len(times)!=len(expected) or any(abs(x-y)>0.1e-12 for x,y in zip(times,expected)):
                raise ValueError('Wrong stimulus transitions')
        edges(2,True,[3e-9,edge]);edges(2,False,[5.5e-9])
        edges(3,rising,[edge+(-1 if kind=='setup' else 1)*offset*1e-12])
        edges(3,not rising,[] if kind=='setup' else [6.1e-9])
        target=rising if kind=='setup' else not rising
        def settled(row,bit):
            return row[1]>=1.44 if bit else row[1]<=0.36
        before_edge=[r for r in rows if 7.6e-9<=r[0]<=edge-10e-12]
        if not before_edge or not all(settled(r,not target) for r in before_edge):
            raise ValueError('Initialized output was not retained before measurement edge')
        history=[r for r in rows if r[0]>=7.6e-9]
        hits=crossings(history,1,.9,target)
        reverse=crossings(history,1,.9,not target)
        captured=(len(hits)==1 and hits[0]>=edge and not reverse and all(settled(r,target) for r in rows if r[0]>=14e-9))
        entry=dict(offsetPs=offset,captured=captured,clockToQSeconds=hits[0]-edge if captured else None,
                   deck=ref(deck),waveform=ref(wave),log=ref(folder/'ngspice.log'))
        trials[offset]=entry
        save(folder/'trial.json',entry)
        return entry
    first,second=sample(1500),sample(1000)
    status='baseline-unresolved'
    bounds=None
    if first['captured'] and second['captured'] and abs(first['clockToQSeconds']-second['clockToQSeconds'])<=5e-12:
        limit=1.1*first['clockToQSeconds']
        def passed(t): return t['captured'] and t['clockToQSeconds']<=limit
        low,high=-1000,1000
        if not passed(sample(low)):
            while high-low>10:
                mid=(low+high)//2
                if passed(sample(mid)): high=mid
                else: low=mid
            bounds=[low,high]
            status='bracketed'
        else: status='no-failing-endpoint'
    save(out/'result.json',dict(request=ref(request),extracted=req['extractedNetlist'],model=req['modelEntry'],
             generator=ref(Path(generator.__file__)),protocol=ref(Path(__file__).resolve()),kind=kind,direction=direction,
             status=status,failPassBracketPs=bounds,trials=trials))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('request',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('kind',choices=('setup','hold'))
    p.add_argument('direction',choices=('rise','fall'))
    args=p.parse_args()
    measure(args.request.resolve(),args.output.resolve(),args.kind,args.direction)
