"""Locate the native-versus-trapezoid discrepancy on an archived physical transient."""
import argparse
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

import numpy as np

from dff_producer import require
from m02_refine_rejected_charge import rejection_inputs, signed_integrals
from m02_7t_dff_catalog import load, read, ref
from m02_dff_event_refinement import record
from m02_ibex_finish_from_floorplan import checked
from m02_replay_charge_quadrature import write_raw


def locate(comparison, output, include_local_end=False):
    result = read(comparison)
    if comparison.name == 'fine-rejection.json':
        rejection = rejection_inputs(comparison)
        case = load(rejection['case'])
        fine = load(rejection['fine'])
        template = load(load(load(fine['selection'])['capture'])['template'])
        inputs = dict(simulator=template['ngspice'],startup=template['spinit'])
        start,end = case['entry']['plan']['energyInterval']
        require(case['startup']==inputs['startup'] and result['intervalSeconds']==[start,end],
                'Fine rejection differs from the original measurement conditions')
        step = signed_integrals(result['waveform'],result['log'],(start,end),2.5e-12)
        require({pin for pin,row in step['integrals'].items() if not row['withinFivePercent']}
                ==set(result['failedRails']), 'Fine rejection has different failed rails')
    elif 'steps' in result:
        diagnostic = load(result['diagnostic'])
        inputs = load(diagnostic['input'])
        step = result['steps']['1.25ps']
        require(step['trace'] == diagnostic['trace'] and step['integrals'] == diagnostic['integrals'],
                'Comparison and physical diagnostic disagree')
        start,end = result['interval']
    elif 'maximumLocalGapSeconds' in result and 'charge' in result:
        inputs = load(result['inputs'])
        screen = load(inputs['screen'])
        selected = load(screen['request'])
        row = screen['events'][inputs['event']]
        require(row['deck'] == inputs['source'] and selected['ngspice'] == inputs['simulator']
                and selected['spinit'] == inputs['startup'], 'Different selected waveform publication')
        start,end = row['intervalSeconds']
        step = result['charge']
        require(signed_integrals(step['trace'],step['log'],(start,end),5e-12) == step,
                'Localized charge readback differs from captured data')
        inputs = dict(inputs,refinedIntervalSeconds=inputs['interval'])
    elif 'physicalResult' in result:
        inputs = load(result['input'])
        parent = load(inputs['parent'])
        rejection = rejection_inputs(checked(parent['rejection']))
        case = load(rejection['case'])
        require(case['startup']==inputs['startup'] and parent['simulator']==inputs['simulator'],
                'Localized physical inputs differ')
        start,end = case['entry']['plan']['energyInterval']
        step = result['physicalResult']
        checked(step['log'])
    else:
        native_inputs = load(result['inputs'])
        local_metric = load(native_inputs['witness'])
        inputs = load(load(local_metric['readback'])['input'])
        source = load(native_inputs['originalCase'])
        case = load(native_inputs['case'])
        require(source['entry']==case['entry'] and native_inputs['originalCase']==local_metric['case']
                and case['startup']==inputs['startup'], 'Localized worker belongs to another event')
        start,end = case['entry']['plan']['energyInterval']
        step = result['integrals']
        checked(result['result'])
        checked(step['log'])
    simulator = checked(inputs['simulator'])
    startup = checked(inputs['startup'])
    with checked(step['trace']).open() as stream:
        columns = stream.readline().lower().split()
        values = np.loadtxt(stream)
    t = values[:, 0]
    require(np.all(np.diff(t) > 0) and t[0] <= start < end <= t[-1], 'Invalid sample interval')
    inside = (t >= start) & (t <= end)
    signals = {pin: values[:, columns.index('v('+pin+')')] for pin in ('nd','nc','nctrl')}
    switched = [pin for pin, signal in signals.items() if np.ptp(signal[inside]) > 1]
    require(len(switched) == 1, 'Expected one input transition')
    signal = signals[switched[0]]
    middle = (max(signal[inside])+min(signal[inside]))/2
    crossing = np.flatnonzero(inside[:-1] & ((signal[:-1] < middle) != (signal[1:] < middle)))
    require(len(crossing) == 1, 'Ambiguous input transition')
    k = crossing[0]
    edge = t[k]+(t[k+1]-t[k])*(middle-signal[k])/(signal[k+1]-signal[k])
    ends = sorted({edge+ps*1e-12 for ps in (-100,-10,0,10,100,500,1000) if start < edge+ps*1e-12 < end} | {end})
    if include_local_end:
        window = inputs['refinedIntervalSeconds']
        require(start < window[0] < window[1] < end, 'Local sampling window outside event')
        if not any(abs(stop-window[1]) < 1e-17 for stop in ends):
            ends = sorted([*ends, window[1]])
    data = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, witness in step['integrals'].items():
            if witness['withinFivePercent']:
                continue
            current = values[:, columns.index('i('+name+')')]
            write_raw(work/'samples.raw',list(zip(t,current)),name,1)
            commands = [f'meas tran point{i} integ i({name}) from={start:.17g} to={stop:.17g}'
                        for i,stop in enumerate(ends)]
            (work/'read.cir').write_text('\n'.join(['Diagnostic prefix integrals','.control','load samples.raw',
                                                     *commands,'quit','.endc','.end','']))
            run = subprocess.run([str(simulator),'-b','read.cir'],cwd=work,check=True,capture_output=True,
                                 text=True,timeout=30,env=dict(os.environ,SPICE_SCRIPTS=str(startup.parent),
                                                              NGSPICE_MEAS_PRECISION='17'))
            rows = []
            for i,stop in enumerate(ends):
                hits = re.findall(rf'(?im)^point{i}\s+=\s*([0-9e.+-]+)',run.stdout)
                require(len(hits)==1,'Missing native prefix integral')
                grid = np.r_[start,t[(t>start)&(t<stop)],stop]
                y = np.interp(grid,t,current)
                charge = math.fsum(np.diff(grid)*(y[:-1]+y[1:])/2)
                rows.append(dict(endSeconds=stop,nativeChargeC=float(hits[0]),waveformChargeC=charge,
                                 differenceC=float(hits[0])-charge))
            require(rows[-1]['nativeChargeC']==witness['nativeChargeC'] and
                    math.isclose(rows[-1]['waveformChargeC'],witness['waveformChargeC'],rel_tol=1e-8),
                    'Full interval does not reproduce original witness')
            data[name] = rows
    record(output,dict(comparison=ref(comparison),eligibleForFlow=False,switchedInput=switched[0],
                       crossingSeconds=float(edge),startSeconds=start,prefixes=data))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('comparison',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--include-local-end', action='store_true',
                        help='Also measure the exact endpoint from the verified local sampling inputs')
    args = parser.parse_args()
    locate(args.comparison.resolve(),args.output.resolve(), args.include_local_end)
