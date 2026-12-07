"""Replay a latch hold trial with the load and edge slews from an archived CTS observation."""
import argparse
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import re
from tempfile import mkdtemp

from dff_producer import crossings
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_latch_narrow_response import execute_capture
from m02_latch_preconditioned_hold import waveform, observe


def measured(row):
    value = row.get('value')
    if row['status'] != 'OBSERVED' or not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
        raise ValueError('Expected a positive observed slew or load')
    return value


def apply_coordinate(source, side, slews, capacitance, advance_seconds=0):
    lines = source.splitlines()
    cap, = [i for i, line in enumerate(lines) if line.lower().startswith('cload ')]
    name, output, ground, previous = lines[cap].split()
    if float(previous) != 1e-14:
        raise ValueError('Expected nominal 10 fF bench')
    lines[cap] = f'{name} {output} {ground} {capacitance:.17g}'
    if slews is None and not advance_seconds:
        return '\n'.join(lines)+'\n'
    names = ('VIN_D','VIN_G') if side == 'direct' else ('VD','VGATE_N')
    for role, voltage in zip(('D','G'), names):
        index, = [i for i, line in enumerate(lines) if line.startswith(voltage+' ')]
        head, data = lines[index].split('PWL(')
        raw = list(map(float, data.rstrip(')').split()))
        times, levels = raw[::2], raw[1::2]
        original = times.copy()
        if role == 'D' and advance_seconds:
            transitions = [i for i in range(1, len(levels)) if levels[i] != levels[i-1]]
            if len(transitions) != 2:
                raise ValueError('Expected a write followed by a data challenge')
            first = transitions[0]
            for j in (first-1, first):
                times[j] -= advance_seconds
            original = times.copy()
        for i in range(1,len(levels)):
            if slews is None or levels[i] == levels[i-1]:
                continue
            if {levels[i-1],levels[i]} != {0.,1.8}:
                raise ValueError('Expected full-swing PWL edges')
            edge = 'rise' if levels[i] else 'fall'
            middle = (original[i]+original[i-1])/2
            half = slews[role][edge]/1.2
            times[i-1], times[i] = middle-half, middle+half
        if any(t >= u for t,u in zip(times,times[1:])):
            raise ValueError('Coordinate produces overlapping transitions')
        lines[index] = head+'PWL('+' '.join(f'{t:.17g} {v:g}' for t,v in zip(times,levels))+')'
    return '\n'.join(lines)+'\n'


def write_response(rows, write_high):
    """Measure Q through the write and the interval in which the gate is closed."""
    write, = crossings(rows, 1, .9, write_high)
    close = crossings(rows, 2, 1.44, True)[-1]
    reopen = crossings(rows, 2, 1.44, False)[-1]
    if not write < close < reopen:
        raise ValueError('Unexpected write or gate transition order')
    times = [row[0] for row in rows]

    def output_at(t):
        i = bisect_left(times, t)
        if not 0 < i < len(rows) or times[i] <= times[i-1]:
            raise ValueError('Missing waveform at gate boundary')
        fraction = (t - times[i-1]) / (times[i] - times[i-1])
        return rows[i-1][3] + fraction * (rows[i][3] - rows[i-1][3])

    at_close = output_at(close)
    at_reopen = output_at(reopen)
    before = [output_at(write), at_close] + [q for t, _, _, q in rows if write < t < close]
    closed = [at_close, at_reopen] + [q for t, _, _, q in rows if close < t < reopen]
    valid = (lambda v: v >= 1.44) if write_high else (lambda v: v <= .36)
    return dict(outputAtClosureV=at_close, outputAtEndOfClosureV=at_reopen,
                reachedWriteLevelBeforeClosure=any(map(valid, before)),
                validAtClosure=valid(at_close), validThroughoutClosure=all(map(valid, closed)),
                minWhileClosedV=min(closed), maxWhileClosedV=max(closed))


def reopening(rows, write_high):
    edge = crossings(rows,2,.9,False)[-1]
    high = not write_high
    level = 1.44 if high else .36
    delays = [t-edge for t in crossings(rows,3,level,high) if t>edge]
    after = [q for t,_,_,q in rows if edge+2e-9<t<edge+3e-9]
    if not after:
        raise ValueError('Missing post-reopen samples')
    return dict(targetVoltage=level,firstCrossingDelaySeconds=delays[0] if delays else None,
                stableDuringTwoToThreeNs=min(after)>=level if high else max(after)<=level)


def run(observation_path, trial_path, output, mode="both", advance_write_ps=0):
    bound_observation, bound_trial = ref(observation_path), ref(trial_path)
    record, trial = load(bound_observation), load(bound_trial)
    written_state = trial.get('writeState', 'low')
    if written_state not in ('low', 'high'):
        raise ValueError('Unknown latch write state')
    write_high = written_state == 'high'
    observation = record['observation']
    publication = load(trial['publication'])
    template = load(publication['request'])
    origin = load(load(load(publication['response'])['shortSource'])['request'])
    if template['cellName'] != observation['endpoint']['master'] or template['extractedNetlist'] != origin['extractedNetlist']:
        raise ValueError('Different latch or extraction')
    for source in [origin['extractedNetlist'], *origin['models']['files']]:
        checked(source)
    slews = {role:{edge:measured(observation['slewSeconds'][role][edge]) for edge in ('rise','fall')} for role in ('D','G')}
    capacitance = measured(observation['qLoadFarads'])
    if mode not in ('both', 'load', 'slew'):
        raise ValueError('Unknown replay mode')
    if advance_write_ps < 0 or (advance_write_ps and mode != 'both'):
        raise ValueError('Write advance requires both archived endpoint conditions')
    advance = advance_write_ps * 1e-12
    if mode == 'slew':
        capacitance = 1e-14
    output.mkdir(parents=True,exist_ok=True)
    directory = Path(mkdtemp(prefix='cts-latch-hold-',dir=output))
    def simulate(side):
        source = checked(trial['paths'][side]['capture']['deck']).read_text()
        includes = re.findall(r'(?im)^\.include\s+"?([^"\s]+)"?\s*$', source)
        if includes != [str(checked(origin['models']['entry'])),str(checked(origin['extractedNetlist']))]:
            raise ValueError('Bench differs from the selected model or extraction')
        work = directory/side
        work.mkdir()
        deck = work/'bench.sp'
        deck.write_text(apply_coordinate(source, side, None if mode == 'load' else slews, capacitance, advance))
        execute_capture(origin,deck)
        binding = ref(work/'sample.dat')
        rows = waveform(binding,side)
        nominal = waveform(trial['paths'][side]['capture']['wave'],side)
        for col,role in [(1,'D'),(2,'G')]:
            for edge in ('rise','fall'):
                rise = edge == 'rise'
                a = crossings(rows,col,.36 if rise else 1.44,rise)
                b = crossings(rows,col,1.44 if rise else .36,rise)
                if mode == 'load':
                    old_a = crossings(nominal,col,.36 if rise else 1.44,rise)
                    old_b = crossings(nominal,col,1.44 if rise else .36,rise)
                    if not a or len(a)!=len(old_a) or len(b)!=len(old_b) or any(abs(x-y)>1e-12 for x,y in zip(a+b,old_a+old_b)):
                        raise ValueError('Load-only replay changed an input edge')
                    continue
                if not a or len(a)!=len(b) or any(abs((y-x)-slews[role][edge])>1e-12 for x,y in zip(a,b)):
                    raise ValueError('Simulated edge differs from CTS slew')
        result = observe(binding,side,trial['widthPs']*1e-12,trial['setupSeconds']+advance,trial['holdSeconds'],
                         write_high=write_high,capture_output=True)
        response = reopening(rows,write_high)
        held = result['closedEndState'] == written_state
        return side,dict(process=ref(work/'capture-process.json'),state=result,
                         writeResponse=write_response(rows, write_high),
                         nominalWriteResponse=write_response(nominal, write_high),
                         closedStateMatchesWrite=held,
                         holdAndReopenWindowPassed=held and response['stableDuringTwoToThreeNs'],
                         reopening=response,nominalReopening=reopening(nominal,write_high))
    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = dict(pool.map(simulate,('direct','independent')))
    checked(bound_trial)
    checked(bound_observation)
    report = directory/'readback.json'
    save(report,dict(observation=bound_observation,trial=bound_trial,writeState=written_state,advanceWritePs=advance_write_ps,mode=mode,slewSeconds=None if mode == 'load' else slews,externalLoadFarads=capacitance,
                     paths=paths,scope='Single hold challenge with the selected archived CTS conditions.'))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('observation','trial','output'):
        parser.add_argument(key,type=Path)
    parser.add_argument('--mode',choices=('both','load','slew'),default='both')
    parser.add_argument('--advance-write-ps',type=int,default=0,help='Move only the initial data transition earlier at the archived endpoint conditions')
    args = parser.parse_args()
    print(run(args.observation.resolve(),args.trial.resolve(),args.output.resolve(),args.mode,args.advance_write_ps))
