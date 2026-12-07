"""Check whether longer relaxed data offsets stabilize an unresolved DFF timing baseline."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess

from m02_7t_dff_catalog import load, read, ref
from m02_dff_data_crosscheck import classify, direct_deck
from m02_ibex_finish_from_floorplan import checked, save
from m02_release_data_constraints import replay


def probe(index, arc, out, verify_only=False, *, clock_output=False):
    snapshot = read(index)
    cell, kind, direction = arc.split('-')
    binding = snapshot['cells'][cell]['request']
    record = snapshot['arcs'][arc]
    source = checked(record['result'])
    expected_status = 'bracketed' if clock_output else 'baseline-unresolved'
    if replay(source.parent, binding, kind, direction) != record or record['status'] != expected_status:
        raise ValueError('Expected a reproducible '+expected_status+' acquisition')
    req = load(binding)
    original = read(source)['trials']
    simulator = checked(req['ngspice'])
    startup = checked(req['spinit'])
    result = dict(arc=arc, source=record['result'], request=binding,
                  originalPs={offset: t['clockToQSeconds']*1e12 if t['captured'] else None
                              for offset,t in original.items()}, direct={})
    if clock_output:
        result['scope'] = 'Clock delay stability from a previously bracketed data arc'
    # Preserve a 500 ps spacing. The 2300 ps setup trial is after the initializing falling clock.
    if verify_only and not (out/'baseline.json').is_file():
        raise ValueError('Missing completed baseline probe')
    out.mkdir(parents=True, exist_ok=True)
    with (out/'baseline.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for offset in (1000,1500,1800,2300):
            trial = out/str(offset)
            deck = trial/'direct.cir'
            wave = trial/'waveform.dat'
            log = trial/'ngspice.log'
            body = direct_deck(req,kind,direction=='rise',offset)
            receipt = trial/'capture.json'
            if not receipt.exists():
                if verify_only:
                    raise ValueError('Missing direct capture')
                trial.mkdir(exist_ok=True)
                deck.write_text(body)
                with log.open('w') as stream:
                    subprocess.run([simulator,'-b',deck.name],cwd=trial,check=True,timeout=210,
                                   env=dict(os.environ,HOME=str(trial),SPICE_SCRIPTS=str(startup.parent),
                                            OMP_NUM_THREADS='1'),stdout=stream,stderr=subprocess.STDOUT)
            if deck.read_text()!=body:
                raise ValueError('Different direct fixture')
            delay = classify(wave,kind,direction=='rise',offset)
            row = dict(deck=ref(deck),waveform=ref(wave),log=ref(log),clockToQPs=delay)
            if receipt.exists():
                if read(receipt)!=row:
                    raise ValueError('Direct delay or evidence changed')
            else:
                save(receipt,row)
            result['direct'][str(offset)] = row
        for label,offsets in [('originalDirectSpreadPs',(1000,1500)),('extendedDirectSpreadPs',(1800,2300))]:
            values=[result['direct'][str(k)]['clockToQPs'] for k in offsets]
            result[label]=None if None in values else abs(values[0]-values[1])
        spread=result['extendedDirectSpreadPs']
        result['extendedDirectStable']=spread is not None and spread<=5
        target=out/'baseline.json'
        if target.exists() and read(target)!=result:
            raise ValueError('Saved baseline probe differs')
        if not target.exists():
            save(target,result)
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index',type=Path)
    parser.add_argument('arc')
    parser.add_argument('output',type=Path)
    parser.add_argument('--check-only',action='store_true')
    parser.add_argument('--clock-output',action='store_true',help='Probe clock delay stability after measuring the data boundary')
    args=parser.parse_args()
    row=probe(args.index.resolve(),args.arc,args.output.resolve(),args.check_only,clock_output=args.clock_output)
    print(row['arc'],row['originalDirectSpreadPs'],row['extendedDirectSpreadPs'],row['extendedDirectStable'])
    raise SystemExit(0 if row['extendedDirectStable'] else 1)
