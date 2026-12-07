"""Recheck inconclusive low-clock trials with a fixed settling interval after the capture edge."""
import argparse
import math
import os
from pathlib import Path
import subprocess
import fcntl

from dff_producer import crossings, require
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_measure_dff_clock_pulse import stimulus


def aligned_deck(request, width, load):
    # Keep the original initialization and measured pulse. Delay all subsequent events equally.
    deck = stimulus(request, 'low', width, load)
    for t in (9990,10010,12990,13010,14990,15010):
        deck = deck.replace(f' {t}p ', f' {t+width}p ')
    return deck.replace('tran 5p 20n 0 5p', f'tran 5p {20000+width}p 0 5p')


def state(path, kind, width):
    rows = [tuple(map(float,line.split())) for line in path.read_text().splitlines()]
    require(len(rows)>3900 and rows[0][0]<5e-12 and abs(rows[-1][0]*1e12-20000-width)<.02
            and all(len(r)==5 and all(map(math.isfinite,r)) for r in rows)
            and all(0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:])), 'Incomplete aligned waveform')
    forced = kind=='set'
    edge = 6000+width
    for col,rise,expected in [(2,True,([edge] if width else [])+[edge+9000]),
                              (2,False,([6000] if width else [])+[edge+7000]),
                              (3,True,[1000]),(3,False,[]),
                              (4,forced,[edge+4000]),(4,not forced,[])]:
        actual=crossings(rows,col,.9,rise)
        require(len(actual)==len(expected) and all(abs(a*1e12-b)<.02 for a,b in zip(actual,expected)),
                'Aligned stimulus edge differs')
    def span(start,end):
        return [r for r in rows if start<=r[0]*1e12<=end]
    def stable(start,end,bit):
        window=span(start,end)
        return bool(window) and all(r[1]>=1.44 if bit else r[1]<=.36 for r in window)
    require(stable(700,edge-11,forced),'Initialization or isolation failed')
    if not width:
        require(stable(700,19999,forced),'No-pulse control changed Q')
        return 'no-pulse-control'
    capture=span(edge-11,edge+8989)
    restore=span(edge+8989,edge+14000)
    if (len(crossings(capture,1,.9,not forced))==1 and not crossings(capture,1,.9,forced)
            and stable(edge+3500,edge+8989,not forced) and len(crossings(restore,1,.9,forced))==1
            and not crossings(restore,1,.9,not forced) and stable(edge+12500,edge+13999,forced)):
        return 'captured-held-recaptured'
    return 'failed-state-sequence'


def measure(folder):
    pairs=read(folder/'paired-endpoints.json')
    screen=read(checked(pairs['screen']))
    identity=screen['inputs']
    require(identity['level']=='low' and pairs['level']=='low' and pairs['directFailPassPs'] is None
            and pairs['candidate']==identity['candidate'], 'Expected an inconclusive low-clock screen')
    source=checked(identity['request'])
    request=read(source)
    out=folder/'edge-relative'
    out.mkdir(exist_ok=True)
    with (out/'measure.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        trials={}
        for key in ('modelEntry','extractedNetlist','ngspice','spinit'):
            checked(request[key])
        def trial(width):
            work=out/str(width)
            work.mkdir(exist_ok=True)
            contents=aligned_deck(request,width,identity['loadFarads'])
            deck,wave,log=(work/n for n in ('run.cir','waveform.dat','ngspice.log'))
            receipt=work/'trial.json'
            inputs=dict(screen=ref(folder/'screen.json'),classifier=ref(Path(__file__).resolve()),widthPs=width)
            if receipt.exists():
                old=read(receipt)
                require(old['inputs']==inputs and checked(old['deck'])==deck and deck.read_text()==contents
                        and checked(old['waveform'])==wave and checked(old['log'])==log,'Aligned trial changed')
            else:
                deck.write_text(contents)
                with log.open('w') as stream:
                    subprocess.run([checked(request['ngspice']),'-b',deck.name],cwd=work,stdout=stream,
                        stderr=subprocess.STDOUT,timeout=150,check=True,env=dict(os.environ,HOME=str(work),
                        SPICE_SCRIPTS=str(checked(request['spinit']).parent),OMP_NUM_THREADS='1'))
            outcome=state(wave,request['asyncControl']['kind'],width)
            record=dict(inputs=inputs,state=outcome,deck=ref(deck),waveform=ref(wave),log=ref(log))
            if receipt.exists(): require(old==record,'Aligned trial replay differs')
            else: save(receipt,record)
            trials[str(width)]=ref(receipt)
            return outcome
        trial(0)
        lo,hi=25,1600
        low,high=trial(lo),trial(hi)
        bracket=None
        if low=='failed-state-sequence' and high=='captured-held-recaptured':
            while hi-lo>10:
                mid=(lo+hi)//2
                if trial(mid)=='captured-held-recaptured': hi=mid
                else: lo=mid
            bracket=[lo,hi]
        save(out/'screen.json',dict(original=ref(folder/'paired-endpoints.json'),trials=trials,
            directFailPassPs=bracket,scope='Edge-relative direct screen. Independent endpoint and repeat checks pending.'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    measure(parser.parse_args().folder.resolve())
