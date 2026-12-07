"""Retest an uninitialized reverse-capture fixture with its first clock edge 1.5 ns earlier."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import subprocess

import m02_dff_reverse_capture as direct
import m02_crosscheck_dff_clock_pulse as native
from m02_verify_reverse_capture import reverse_data
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from dff_producer import require, verify


def earlier_clock(deck, pin):
    prefix = f'V{pin} {pin} 0 PWL('
    line, = [line for line in deck.splitlines() if line.startswith(prefix)]
    tokens = line[len(prefix):-1].split()
    require(list(map(float,tokens[:6]))==[0.,0.,3.99e-9,0.,4.01e-9,1.8], 'Unexpected first clock edge')
    tokens[2], tokens[4] = '2.49e-9','2.51e-9'
    return deck.replace(line,prefix+' '.join(tokens)+')')


def classify(wave, initial_high, level, width):
    rows = [tuple(map(float,line.split())) for line in wave.read_text().splitlines()]
    edge = 11000 if level=='high' else 7500+width
    require(len(rows)>3000 and all(len(r)==5 and all(map(math.isfinite,r)) for r in rows)
            and rows[0][0]<5e-12 and abs(rows[-1][0]*1e12-edge-12000)<.02
            and all(0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:])),'Incomplete independent waveform')
    def check_edges(column, rising, expected):
        actual=native.crossings(rows,column,.9,rising)
        require(len(actual)==len(expected) and all(abs(t*1e12-v)<.02 for t,v in zip(actual,expected)),
                'Independent stimulus timing differs')
    check_edges(2,True,[2500,edge,edge+8000])
    check_edges(2,False,[6800,edge+width] if level=='high' else [7500,edge+6000])
    for rising in (True,False):
        check_edges(4,rising,[edge+4500] if rising==initial_high else [7850 if level=='high' else 5750])
    require(all(r[3]>=1.44 for r in rows),'Asynchronous control asserted')
    def span(start,end):
        return [r for r in rows if start<=r[0]*1e12<=end]
    def stable(start,end,high):
        window=span(start,end)
        return bool(window) and all(r[1]>=1.44 if high else r[1]<=.36 for r in window)
    require(stable(6000,edge-11,initial_high),'Earlier edge did not establish initial state')
    def transitions(start,end,rising):
        window=span(start,end)
        return len(native.crossings(window,1,.9,rising))==1 and not native.crossings(window,1,.9,not rising)
    passed=(transitions(edge-11,edge+7989,not initial_high) and stable(edge+3500,edge+7989,not initial_high)
            and transitions(edge+7989,edge+12000,initial_high) and stable(edge+11000,edge+11999,initial_high))
    return 'captured-held-recaptured' if passed else 'failed-state-sequence'


def run(release, trial_file, root, timeout):
    trial=read(trial_file)
    bind=trial['inputs']
    request=load(bind['request'])
    level,width=bind['level'],trial['widthPs']
    kind=request['asyncControl']['kind']
    delivery=read(release/'delivery.json')
    qual=load(delivery['qualification'])
    clocks=load(qual['dffClockWidths'])
    selected=clocks['cells'][request['master']]
    require(qual['candidate']==delivery['candidate']==clocks['candidate'] and bind['qualification']==delivery['qualification']
            and checked(bind['producer'])==Path(direct.__file__).resolve()
            and bind['library']==clocks['liberty']==load(qual['plan'])['branches']['treatment']['liberty']
            and bind['request']==selected['template'] and selected['openstaPs'][level]==width
            and bind['capture']==('rise' if kind=='set' else 'fall'),'Different selected trial')
    for key in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models','timingEvidence'):
        verify(request[key])
    load_ff=load(request['timingEvidence'])['conditions']['loadFarads']
    require(checked(trial['deck']).read_text()==direct.challenge(request,level,width,load_ff)
            and direct.classify(checked(trial['waveform']),kind,level,width)==trial['state'],'Direct trial differs')
    old=trial_file.parent/'independent'
    source=old/'independent.cir'
    body=reverse_data(request,level,width,load_ff)
    require(source.read_text()==body,'Independent source changed')
    try:
        native.classify(old/'waveform.dat','set' if kind=='reset' else 'reset',level,width)
    except ValueError as exc:
        require(str(exc)=='independent initialization or isolation failed','Different original failure')
    else:
        raise ValueError('Original fixture already initialized')
    inputs=dict(trial=ref(trial_file),originalWave=ref(old/'waveform.dat'),originalDeck=ref(source),
                executor=ref(Path(__file__).resolve()),qualification=delivery['qualification'])
    deck,wave,log,receipt=[root/name for name in ('early.cir','waveform.dat','ngspice.log','comparison.json')]
    expected=earlier_clock(body,request['pins']['CLK'])
    if receipt.exists():
        prior=read(receipt)
        require(prior['inputs']==inputs and checked(prior['deck'])==deck and deck.read_text()==expected
                and checked(prior['waveform'])==wave and checked(prior['log'])==log,'Recorded trial changed')
    else:
        deck.write_text(expected)
        with log.open('w') as stream:
            subprocess.run([checked(request['ngspice']),'-b',deck.name],cwd=root,stdout=stream,stderr=subprocess.STDOUT,
                           env=dict(os.environ,HOME=str(root),SPICE_SCRIPTS=str(checked(request['spinit']).parent),
                                    OMP_NUM_THREADS='1'),timeout=timeout,check=True)
    measured=classify(wave,kind=='reset',level,width)
    result=dict(inputs=inputs, master=request['master'],level=level,widthPs=width,initialClockPs=2500,
                direct=trial['state'],independent=measured,agrees=measured==trial['state'],
                deck=ref(deck),waveform=ref(wave),log=ref(log))
    if receipt.exists(): require(read(receipt)==result,'Replayed classifications differ')
    else: save(receipt,result)
    return result['agrees'] and measured=='captured-held-recaptured'


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('release','trial','output'): cli.add_argument(name,type=Path)
    cli.add_argument('--timeout',type=int,default=180)
    args=cli.parse_args()
    root=args.output.resolve()
    root.mkdir(exist_ok=True,parents=True)
    with (root/'simulation.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        passed=run(args.release.resolve(),args.trial.resolve(),root,args.timeout)
    raise SystemExit(0 if passed else 1)
