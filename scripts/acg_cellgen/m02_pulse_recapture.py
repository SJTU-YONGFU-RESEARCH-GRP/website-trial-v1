"""Resolve an asynchronous pulse using the same DUT's clean clock capture as the deadline."""
import os
from pathlib import Path
import subprocess
import tempfile

from dff_producer import crossings, ref, require, verify
from m02_dff_release_aperture import save
from m02_measure_async_pulse import classify, stimulus
from m02_7t_dff_catalog import load, read


def classify_recapture(trace, width, forced):
    # This also validates all inputs, edge times, sample coverage and initialization.
    legacy = classify(trace, width, forced)
    if width == 0:
        return legacy
    rows = [tuple(map(float, line.split())) for line in trace.read_text().splitlines()]
    def stable(start, end, high):
        values = [r[1] for r in rows if start <= r[0] <= end]
        return bool(values) and (min(values) >= 1.44 if high else max(values) <= .36)
    def capture(start, end):
        window = [r for r in rows if start <= r[0] <= end]
        edges = crossings(window, 1, .9, not forced)
        if len(edges) != 1 or crossings(window, 1, .9, forced):
            return None
        return edges[0] - start
    reference = capture(2e-9, 5.99e-9)
    require(reference is not None and reference > 0, 'No clean reference capture')
    asserted = [r for r in rows if 5.98e-9 <= r[0] <= 11.98e-9]
    edges = crossings(asserted, 1, .9, forced)
    recapture = capture(12e-9, 16e-9)
    if (len(edges) == 1 and edges[0] >= 5.99e-9 and not crossings(asserted, 1, .9, not forced)
            and stable(9e-9, 11.98e-9, forced) and stable(15e-9, 16e-9, not forced)
            and recapture is not None and recapture <= 1.1 * reference):
        return 'retained-and-recaptured'
    return 'pulse-failed'


def resolve(original_path, output):
    original = read(original_path)
    require(original['status'] == 'unbracketed' and original['protocol'] == ref(
        Path(__file__).with_name('m02_measure_async_pulse.py').resolve()), 'Expected original unresolved sweep')
    request = load(original['request'])
    load_ff = load(request['timingEvidence'])['conditions']['loadFarads'] * 1e15
    require(load_ff == original['loadFf'] and request['asyncControl'] == original['control'], 'Wrong source')
    verify([request[k] for k in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models')])
    output.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='run-', dir=output))
    trials = {}
    forced = request['asyncControl']['kind'] == 'set'
    def trial(width):
        retained = original['trials'].get(str(width))
        if retained:
            verify(retained)
            deck = Path(retained['deck']['path'])
            wave = Path(retained['waveform']['path'])
            log = Path(retained['log']['path'])
            require(deck.read_text() == stimulus(request, width, load_ff)
                    and classify(wave, width, forced) == retained['state'], 'Archived trial differs')
        else:
            work = run / str(width)
            work.mkdir()
            deck, wave, log = (work / name for name in ('run.cir','waveform.dat','ngspice.log'))
            deck.write_text(stimulus(request, width, load_ff))
            env = dict(os.environ, HOME=str(work), SPICE_SCRIPTS=str(Path(request['spinit']['path']).parent),
                       OMP_NUM_THREADS='1')
            with log.open('w') as stream:
                subprocess.run([request['ngspice']['path'],'-b',deck.name],cwd=work,env=env,
                               stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=120)
        state = classify_recapture(wave, width, forced)
        trials[width] = dict(state=state, deck=ref(deck), waveform=ref(wave), log=ref(log))
        return state
    lo, hi = 25, 1600
    status = 'unbracketed'
    require(trial(0) == 'control-pass', 'No control')
    low, high = trial(lo), trial(hi)
    if low == 'pulse-failed' and high == 'retained-and-recaptured':
        while hi - lo > 10:
            mid = (lo + hi) // 2
            if trial(mid) == 'pulse-failed':
                lo = mid
            else:
                hi = mid
        status = 'sampled-bracket'
    path = run / 'result.json'
    save(path, dict(original, protocol=ref(Path(__file__).resolve()), originalSweep=ref(original_path),
                    status=status, endpointsPs=[lo, hi], trials=trials))
    return path
