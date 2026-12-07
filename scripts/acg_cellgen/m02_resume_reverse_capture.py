"""Resume one selected clock screen with a configurable native simulation budget."""
import argparse
import fcntl
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import m02_dff_reverse_capture as protocol
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save


def resume(release, master, level, root, timeout):
    delivery = read(release / 'delivery.json')
    qualification = load(delivery['qualification'])
    selected = load(qualification['releaseReadback'])
    template = load(delivery['inputs'])['pair'][master]['template']
    request = load(template)
    kind = request['asyncControl']['kind']
    protocol.require(template == selected['cells'][master]['template']
                     and master == request['master'] and kind in ('set', 'reset')
                     and qualification['candidate'] == delivery['candidate']
                     and selected['liberty'] == load(qualification['plan'])['branches']['treatment']['liberty'],
                     'Different release or selected cell')
    checked(selected['liberty'])
    for key in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models','timingEvidence'):
        protocol.verify(request[key])
    capacitance = load(request['timingEvidence'])['conditions']['loadFarads']
    binding = dict(qualification=delivery['qualification'], request=template, level=level,
                   library=selected['liberty'], producer=ref(Path(protocol.__file__).resolve()),
                   capture='rise' if kind=='set' else 'fall')

    def acquire(width):
        folder = root / str(width)
        folder.mkdir(exist_ok=True)
        receipt = folder / 'trial.json'
        body = protocol.challenge(request, level, width, capacitance)
        if receipt.exists():
            prior = read(receipt)
            protocol.require(prior['inputs']==binding and prior['widthPs']==width
                             and checked(prior['deck']).read_text()==body, 'Existing trial differs')
            checked(prior['log'])
            state = protocol.classify(checked(prior['waveform']), kind, level, width)
            protocol.require(state == prior['state'], 'Existing classification differs')
            return state
        # Keep partial attempts and their stderr available even after a successful retry.
        work = folder / 'continued'
        work.mkdir(exist_ok=True)
        attempt = Path(tempfile.mkdtemp(prefix='native-', dir=work))
        deck, log, wave = (attempt / name for name in ('run.cir','ngspice.log','waveform.dat'))
        deck.write_text(body)
        with log.open('w') as stream:
            subprocess.run([str(checked(request['ngspice'])), '-b', deck.name], cwd=attempt,
                           env=dict(os.environ, HOME=str(attempt), SPICE_SCRIPTS=str(checked(request['spinit']).parent),
                                    OMP_NUM_THREADS='1'), stdout=stream, stderr=subprocess.STDOUT,
                           check=True, timeout=timeout)
        state = protocol.classify(wave, kind, level, width)
        origin = dict(driver=ref(Path(__file__).resolve()), timeoutSeconds=timeout, inputs=binding,
                      widthPs=width, state=state, deck=ref(deck), waveform=ref(wave), log=ref(log))
        save(attempt/'execution.json', origin)
        for path in (deck, log, wave):
            previous = folder/path.name
            if previous.exists() and not (work/('before-'+path.name)).exists():
                shutil.copy2(previous, work/('before-'+path.name))
            shutil.copy2(path, previous)
        save(folder/'execution-source.json', ref(attempt/'execution.json'))
        save(receipt,dict(inputs=binding,widthPs=width,state=state,deck=ref(folder/deck.name),
                          waveform=ref(folder/wave.name),log=ref(folder/log.name)))
        return state

    acquire(0)
    lo, hi = 25, 1600
    narrow, wide = acquire(lo), acquire(hi)
    protocol.require(wide=='captured-held-recaptured','Wide reverse capture failed')
    if narrow=='failed-state-sequence':
        while hi-lo>10:
            mid=(hi+lo)//2
            if acquire(mid)=='failed-state-sequence':
                lo=mid
            else:
                hi=mid
    # Replay every receipt through the original release/PVT and waveform checks.
    protocol.measure(release, master, level, root)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('master')
    parser.add_argument('level',choices=('high','low'))
    parser.add_argument('output',type=Path)
    parser.add_argument('--timeout',type=int,default=300)
    args=parser.parse_args()
    if args.timeout<=0:
        parser.error('timeout must be positive')
    root=args.output.resolve()
    root.mkdir(parents=True,exist_ok=True)
    with (root/'screen.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        resume(args.release.resolve(),args.master,args.level,root,args.timeout)
