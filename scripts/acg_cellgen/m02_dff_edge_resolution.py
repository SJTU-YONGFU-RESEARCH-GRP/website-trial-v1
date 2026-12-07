"""Repeat and read a localized DFF sampling diagnostic using verified event inputs."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import subprocess
import tempfile

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_event_refinement import record
from m02_ibex_finish_from_floorplan import checked
from m02_refine_rejected_charge import rejection_inputs, signed_integrals
from m02_native_dff_event import runtime, replay_measurement
from sequential_direct import relative
from sequential_latch_capacitance_v1 import trace


def sampling_deck(source, times):
    require('m02_grid' not in source.lower() and source.count('.control\n')==1,'Unexpected original deck')
    points = ['0 0']+[f'{t:.17g} {i%2}' for i,t in enumerate(times)]
    lines = ['V_M02_GRID m02_grid 0 PWL(']+['+ '+' '.join(points[i:i+8]) for i in range(0,len(points),8)]+['+ )']
    return source.replace('.control\n','\n'.join(lines)+'\n.control\n')


def run(prefix_file, output, acquire, gap_ps=.25, tail_witness=None):
    prefixes = read(prefix_file)
    comparison = load(prefixes['comparison'])
    diagnostic = load(comparison['diagnostic'])
    parent = checked(diagnostic['input'])
    inputs = read(parent)
    source = checked(inputs['deck']).read_text()
    simulator = checked(inputs['simulator'])
    startup = checked(inputs['startup'])
    comparison_step = comparison['steps']['1.25ps']
    require(inputs['stepSeconds']==1.25e-12 and comparison_step['integrals']==diagnostic['integrals']
            and comparison_step['trace']==diagnostic['trace'], 'Different base simulation')
    require(set(prefixes['prefixes']) == {name for name,v in diagnostic['integrals'].items()
                                         if not v['withinFivePercent']}, 'Different failed pins')
    require(gap_ps in (.25,.5),'Unsupported local step')
    gap = gap_ps*1e-12
    times = [prefixes['crossingSeconds']-100e-12+i*gap for i in range(int(600/gap_ps)+1)]
    if tail_witness:
        from m02_native_edge_pair import needs_tail
        prior = read(tail_witness)
        previous = load(prior['comparison'])
        setup = load(previous['input'])
        require(setup['parent']==ref(parent) and setup['prefixes']==ref(prefix_file)
                and setup['requestedGapSeconds']==gap and setup['refinedIntervalSeconds']==[times[0],times[-1]]
                and previous['intervalSampleSpacingVerified'], 'Tail witness belongs to another acquisition')
        require(needs_tail(prior, previous['physicalResult']['integrals'], times[-1]),
                'The measured discrepancy does not justify a longer local interval')
        end = times[-1]
        times.extend(end+i*gap for i in range(1,round(1e-9/gap)+1))
    bounds = comparison['interval']
    require(bounds[0] < times[0] < times[-1] < bounds[1], 'Refinement outside measurement window')
    body = sampling_deck(source, times)
    deck = output/'edge.cir'
    if deck.exists():
        require(deck.read_text()==body,'Existing diagnostic deck differs')
    else:
        deck.write_text(body)
    record(output/'input.json',dict(parent=ref(parent),prefixes=ref(prefix_file),deck=ref(deck),
           simulator=inputs['simulator'],startup=inputs['startup'],requestedGapSeconds=gap,
           refinedIntervalSeconds=[times[0],times[-1]],eligibleForFlow=False,
           **(dict(tailWitness=ref(tail_witness)) if tail_witness else {})))
    capture = output
    if (output/'acquired').is_dir():
        capture = output/'acquired'
    elif acquire and not (output/'native.log').exists():
        timeout = 2400 if any(output.glob('attempt-*/native.log')) else 900
        work = Path(tempfile.mkdtemp(prefix='attempt-',dir=output))
        with (work/'native.log').open('x') as log:
            subprocess.run([str(simulator),'-b',str(deck)],cwd=work,stdout=log,stderr=subprocess.STDOUT,
                           check=True,timeout=timeout,env=dict(PATH='/usr/bin:/bin',HOME=str(work),
                           OMP_NUM_THREADS='1',NGSPICE_MEAS_PRECISION='17',SPICE_SCRIPTS=str(startup.parent),LC_ALL='C'))
        require((work/'trace.txt').is_file(),'Missing captured trace')
        capture = output/'acquired'
        work.rename(capture)
    if not (capture/'trace.txt').is_file():
        print('Awaiting completed transient at',capture)
        return
    log_text = (capture/'native.log').read_text()
    require(all(re.search(r'(?m)^'+node+r'\s+0\s*$',log_text) for node in ('m02_grid','v_m02_grid#branch')),
            'Log lacks the isolated sampling source')
    waveform = ref(capture/'trace.txt')
    result = signed_integrals(waveform,ref(capture/'native.log'),bounds,inputs['stepSeconds'])
    _,rows = trace(waveform)
    gaps = [b[0]-a[0] for a,b in zip(rows,rows[1:]) if a[0]<times[-1] and b[0]>times[0]]
    max_gap = max(gaps)
    verified = max_gap <= gap*1.00001
    record(output/'readback.json',dict(input=ref(output/'input.json'),eligibleForFlow=False,
           maximumIntervalGapSeconds=max_gap,intervalSampleSpacingVerified=verified,
           allFiveIntegralsWithinFivePercent=all(v['withinFivePercent'] for v in result['integrals'].values()),
           physicalResult=result))
    rejection = rejection_inputs(checked(inputs['rejection']))
    fine = load(rejection['fine'])
    case_file = checked(rejection['case'])
    require(fine['case']==rejection['case'] and inputs['source']==fine['nativeDeck'],
            'Physical diagnostic and direct measurement belong to different events')
    independent = replay_measurement(*runtime(),checked(waveform),case_file)
    direct = load(fine['direct'])['metrics']
    differences = {name:relative(independent[name],direct[key]) for name,key in (
                   ('effectiveCapacitanceF','capacitanceFarads'),('deembeddedEnergyJ','eventEnergyJoules'))}
    record(output/'metric-comparison.json',dict(readback=ref(output/'readback.json'),direct=fine['direct'],
           case=rejection['case'],independent=independent,relativeDifferences=differences,
           bothMetricsWithinFivePercent=all(delta<=.05 for delta in differences.values()),eligibleForFlow=False))
    print('Local spacing verified:',verified,'; relative differences:',
          {k:round(v['relativeDifference'],5) for k,v in result['integrals'].items()})


def compare_resolutions(coarse, fine):
    cases = []
    for folder,gap in ((coarse,.5e-12),(fine,.25e-12)):
        metric_file = folder/'metric-comparison.json'
        metric = read(metric_file)
        result = load(metric['readback'])
        inputs = load(result['input'])
        require(metric['readback']==ref(folder/'readback.json') and result['input']==ref(folder/'input.json')
                and inputs['requestedGapSeconds']==gap, 'Wrong diagnostic folder or resolution')
        checks = (result['intervalSampleSpacingVerified'],result['allFiveIntegralsWithinFivePercent'],
                  metric['bothMetricsWithinFivePercent'])
        cases.append((inputs,metric,result,all(checks),ref(metric_file)))
    left,right = cases
    for key in ('parent','prefixes','simulator','startup','refinedIntervalSeconds'):
        require(left[0][key]==right[0][key], 'Resolution comparison changed '+key)
    require(left[1]['case']==right[1]['case'] and left[1]['direct']==right[1]['direct']
            and left[2]['physicalResult']['trace']!=right[2]['physicalResult']['trace'],
            'Resolution comparison requires two acquisitions of one event')
    differences = {k:relative(left[1]['independent'][k],right[1]['independent'][k])
                   for k in ('effectiveCapacitanceF','deembeddedEnergyJ')}
    record(fine/'resolution-comparison.json',dict(coarse=left[4],fine=right[4],relativeDifferences=differences,
           diagnosticsPassed=left[3] and right[3] and all(value<=.05 for value in differences.values()),
           eligibleForFlow=False))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('prefixes',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--acquire',action='store_true',help='Run a missing physical capture')
    parser.add_argument('--gap-ps',type=float,choices=(.25,.5),default=.25)
    parser.add_argument('--tail-witness',type=Path,help='Extend sampling after a witnessed tail discrepancy')
    parser.add_argument('--compare-with-coarse',type=Path,help='Check a completed 0.5 ps run of this event')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True,exist_ok=True)
    with (output/'edge.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        run(args.prefixes.resolve(),output,args.acquire,args.gap_ps,args.tail_witness.resolve() if args.tail_witness else None)
        if args.compare_with_coarse:
            compare_resolutions(args.compare_with_coarse.resolve(),output)
