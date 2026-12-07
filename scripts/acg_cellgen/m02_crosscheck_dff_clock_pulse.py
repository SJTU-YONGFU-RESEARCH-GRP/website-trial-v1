"""Replay a selected cell's direct clock-width trial with a LibCharX-generated stimulus."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import subprocess

from libcharx.config import CellConfig, PinConfig, PinDirection, SequentialCellConfig
from libcharx import sequential_characterization as engine

from dff_producer import crossings, netlist_ports, require, verify
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
import m02_measure_dff_clock_pulse as direct


def bench(req, level, width, load):
    p = req['pins']
    ports = netlist_ports(req['extractedNetlist']['path'], req['cellName'])
    directions = {p['VDD']:PinDirection.POWER,p['VSS']:PinDirection.GROUND,p['Q']:PinDirection.OUTPUT}
    cell = CellConfig(name=req['cellName'],netlist_path=req['extractedNetlist']['path'],clock_pin=p['CLK'],
        pins=[PinConfig(name=n,direction=directions.get(n,PinDirection.INPUT)) for n in ports],is_sequential=True,
        sequential=SequentialCellConfig(data_pin=p['D'],output_pin=p['Q'],next_state=p['D'],
                                        async_clear_pin=p['async'],async_clear_active_level=0))
    deck,edge,stop,q0,q1 = engine.build_clock_pulse_width_testbench(cell=cell,ports=ports,
        includes=[req['modelEntry']['path']],vdd=1.8,temp_c=25,load_f=load,clock_slew_s=12e-12,
        pulse_kind=level,width_s=width*1e-12,cycle_time_s=7e-9,settle_time_s=4e-9)
    require(q0==0 and q1==1 and abs(stop-edge-4e-9)<1e-16 and deck.endswith('.end\n'),'unexpected native bench')
    forced = int(req['asyncControl']['kind']=='set')
    lines=deck[:-5].splitlines()
    for role in ('D','CLK'):
        prefix=f"V{p[role]} {p[role]} 0 PWL("
        index,=[i for i,line in enumerate(lines) if line.startswith(prefix)]
        tokens=lines[index][len(prefix):-1].split()
        if role=='D' and forced:
            tokens[1::2]=[f'{1.8-float(v):.12g}' for v in tokens[1::2]]
        last=float(tokens[-1])
        transitions=[(edge+4.5e-9,1.8*forced)] if role=='D' else (
            [(edge+6e-9,0.),(edge+8e-9,1.8)] if level=='low' else [(edge+8e-9,1.8)])
        for center,target in transitions:
            require(last!=target and float(tokens[-2])<center-10e-12,'invalid appended edge')
            tokens.extend([f'{center-10e-12:.12g}',str(last),f'{center+10e-12:.12g}',str(target)])
            last=target
        lines[index]=prefix+' '.join(tokens)+')'
    vectors=' '.join(f'v({p[role]})' for role in ('Q','CLK','async','D'))
    lines += ['.save '+vectors,'.options method=gear maxord=2','.control','set wr_singlescale','set numdgt=17',
              f'tran 5p {edge+12e-9:.12g} 0 5p','wrdata waveform.dat '+vectors,'quit','.endc','.end']
    return '\n'.join(lines)+'\n'


def classify(wave,kind,level,width):
    rows=[tuple(map(float,line.split())) for line in wave.read_text().splitlines()]
    edge=11000 if level=='high' else 7500+width
    require(all(len(r)==5 and all(map(math.isfinite,r)) for r in rows) and len(rows)>3000 and
            rows[0][0]<5e-12 and abs(rows[-1][0]*1e12-edge-12000)<.02 and
            all(0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:])), 'incomplete independent waveform')
    forced=kind=='set'
    data_change=7850 if level=='high' else 5750
    for rise in (True,False):
        edges=[4000,edge,edge+8000] if rise else ([6800,edge+width] if level=='high' else [7500,edge+6000])
        for col,expected in ((2,edges),(4,[edge+4500] if rise==forced else [data_change])):
            actual=crossings(rows,col,.9,rise)
            require(len(actual)==len(expected) and all(abs(a*1e12-b)<.02 for a,b in zip(actual,expected)),
                    'independent stimulus timing differs')
    require(all(r[3]>=1.44 for r in rows),'asynchronous control asserted')
    def span(start,end):
        return [r for r in rows if start<=r[0]*1e12<=end]
    def stable(window,bit):
        return bool(window) and all(r[1]>=1.44 if bit else r[1]<=.36 for r in window)
    require(stable(span(6000,edge-11),forced),'independent initialization or isolation failed')
    capture=span(edge-11,edge+7989)
    recapture=span(edge+7989,edge+12000)
    if (len(crossings(capture,1,.9,not forced))==1 and not crossings(capture,1,.9,forced)
            and stable(span(edge+3500,edge+7989),not forced) and len(crossings(recapture,1,.9,forced))==1
            and not crossings(recapture,1,.9,not forced) and stable(span(edge+11000,edge+11999),forced)):
        return 'captured-held-recaptured'
    return 'failed-state-sequence'


def check(release,trial_path,out):
    trial=read(trial_path)
    identity=trial['inputs']
    width=trial['widthPs']
    level=identity['level']
    require(width>=25 and level in ('low','high'),'expected a finite clock pulse')
    delivery=read(release/'delivery.json')
    qual=read(checked(delivery['qualification']))
    selected=read(checked(qual['releaseReadback']))
    require(identity['qualification']==delivery['qualification'] and qual['candidate']==identity['candidate']
            and qual['coordinate']==identity['coordinate'] and checked(identity['classifier'])==Path(direct.__file__).resolve()
            and selected['cells'][identity['master']]['template']==identity['request']
            and selected['liberty']==read(checked(qual['plan']))['branches']['treatment']['liberty'],'wrong selected cell')
    checked(selected['liberty'])
    req=read(checked(identity['request']))
    for key in ('ngspice','spinit','extractedNetlist','gds','models','modelEntry','timingEvidence'): verify(req[key])
    load=read(checked(req['timingEvidence']))['conditions']['loadFarads']
    kind=req['asyncControl']['kind']
    require(load==identity['loadFarads'] and identity['slew20to80Ps']==12 and req['asyncControl']['activeLevel']=='low'
            and req['conditions']==dict(corner='tt',temperatureC=25,vddV=1.8) and
            checked(trial['deck']).read_text()==direct.stimulus(req,level,width,load)
            and direct.observe(checked(trial['waveform']),kind,level,width)==trial['state'],'direct trial changed')
    checked(trial['log'])
    out.mkdir(parents=True,exist_ok=True)
    with (out/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        proof=out/'comparison.json'
        upstream=dict(trial=ref(trial_path),engine=ref(Path(engine.__file__)),verifier=ref(Path(__file__).resolve()))
        deck=out/'independent.cir'
        wave=out/'waveform.dat'
        log=out/'ngspice.log'
        expected=bench(req,level,width,load)
        if proof.exists():
            prior=read(proof)
            require(prior['inputs']==upstream and checked(prior['deck'])==deck and deck.read_text()==expected
                    and checked(prior['waveform'])==wave and checked(prior['log'])==log,'changed independent trial')
        else:
            deck.write_text(expected)
            with log.open('w') as fp:
                subprocess.run([req['ngspice']['path'],'-b',deck.name],cwd=out,stdout=fp,stderr=subprocess.STDOUT,
                    env=dict(os.environ,HOME=str(out),SPICE_SCRIPTS=str(checked(req['spinit']).parent),OMP_NUM_THREADS='1'),
                    timeout=150,check=True)
        state=classify(wave,kind,level,width)
        result=dict(inputs=upstream,candidate=identity['candidate'],master=identity['master'],widthPs=width,level=level,
                    deck=ref(deck),waveform=ref(wave),log=ref(log),direct=trial['state'],independent=state,
                    agrees=state==trial['state'])
        if proof.exists(): require(prior==result,'independent classification changed')
        else: save(proof,result)
        return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('release','trial','output'): p.add_argument(key,type=Path)
    args=p.parse_args()
    print(check(args.release.resolve(),args.trial.resolve(),args.output.resolve())['agrees'])
