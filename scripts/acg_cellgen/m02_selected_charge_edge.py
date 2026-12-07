"""Recheck a rejected waveform-publication event with local sampling near its input edge."""
import argparse
import fcntl
import json
import os
import runpy
from pathlib import Path
import subprocess
import tempfile

from m02_archived_charge_screen import check_rails
from m02_native_dff_event import WORKER, runtime
from sequential_direct import relative
from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_edge_resolution import sampling_deck
from m02_dff_event_refinement import record
from m02_dff_event_windows import verified_entry
from m02_ibex_finish_from_floorplan import checked
from m02_refine_rejected_charge import signed_integrals
from m02_waveform_pair_producer import sources
from sequential_latch_capacitance_v1 import trace


def run(screen, event, out, tail_witness=None, coarse_witness=None, reference_pair=None):
    require(reference_pair is None or coarse_witness is not None, 'Paired reference requires fine replay')
    audit = read(screen)
    request = load(audit['request'])
    timing, cell, _ = sources(request)
    window = load(cell['events'][event]['sources']['eventEnergy'])
    pair_file = checked(window['source'])
    pair = read(pair_file)
    baseline = load(audit['baseline'])
    source = pair['results']['independent']
    row = audit['events'][event]
    require(baseline['request'] == audit['request'] and baseline['events'][event]['source'] == window['source']
            and pair['event']['id'] == event
            and all(row[k] == source[k] for k in ('deck','log','waveform')), 'Different selected event')
    _, worker = runtime(WORKER.parent/'shards-v2')
    native = runpy.run_path(str(worker))
    control = dict(set='S',reset='R')[request['asyncControl']['kind']]
    original = check_rails(source,control,native)
    require(row['rails'] == original['rails'] and row['failedRails'] ==
            [rail for rail,value in original['rails'].items() if not value['passed']],
            'Archived charge screen differs from original waveform')
    entry, _ = verified_entry(checked(window['request']), pair_file.parent, pair)
    bounds = entry['plan']['energyInterval']
    center = entry['plan']['inputT50Seconds']
    times = [center - 100e-12 + i*.25e-12 for i in range(2401)]
    require(bounds == row['intervalSeconds'] and bounds[0] < times[0] < times[-1] < bounds[1],
            'Unexpected integration or local sampling interval')
    body = checked(source['deck']).read_text()
    require(len([l for l in body.splitlines() if l.startswith('tran 5p ') and l.endswith(' 0 5p')]) == 1,
            'Expected the archived 5 ps simulation')
    refined = list(times)
    extra = {}
    if tail_witness is not None:
        from m02_native_edge_pair import needs_tail
        prefixes = read(tail_witness)
        previous = load(prefixes['comparison'])
        prior = load(previous['inputs'])
        require(prior['screen'] == ref(screen) and prior['event'] == event and prior['source'] == source['deck']
                and prior['interval'] == [times[0],times[-1]] and 'tailWitness' not in prior
                and not previous['passed'] and needs_tail(prefixes,previous['charge']['integrals'],times[-1]),
                'Tail refinement requires a measured discrepancy after this event edge')
        require(times[-1]+1e-9 < bounds[1], 'Tail exceeds measurement window')
        refined.extend(times[-1]+i*1e-12 for i in range(1,1001))
        extra = dict(tailWitness=ref(tail_witness),tailEndSeconds=refined[-1],tailGapPs=1)
    gap_ps, tail_ps, step = .25, 1., 5e-12
    if coarse_witness is not None:
        coarse_metrics = read(coarse_witness)
        coarse = load(coarse_metrics['readback'])
        settings = load(coarse['inputs'])
        require(settings['screen'] == ref(screen)
                and settings['event'] == event and settings['source'] == source['deck']
                and settings.get('tailWitness') == extra.get('tailWitness') and settings['gapPs'] == .25
                and settings.get('tailGapPs') == extra.get('tailGapPs') and settings['interval'] == [times[0],times[-1]]
                and checked(settings['deck']).read_text() == sampling_deck(body,refined)
                and coarse['passed'] and coarse_metrics['withinFivePercent'],
                'Fine replay requires the matching successful coarse tail measurement')
        archived = signed_integrals(coarse['charge']['trace'],coarse['charge']['log'],bounds,step)
        require(archived == coarse['charge'] and all(v['withinFivePercent'] for v in archived['integrals'].values()),
                'Coarse signed charge does not replay')
        coarse_values = native['measure'](native['read_trace'](checked(archived['trace']),control),entry)
        require(coarse_metrics['metrics'] == json.loads(json.dumps(coarse_values,allow_nan=False)), 'Coarse metrics do not replay')
        base = next(line for line in body.splitlines() if line.startswith('tran 5p ') and line.endswith(' 0 5p'))
        body = body.replace(base, base.replace('5p','2.5p'))
        gap_ps, tail_ps, step = .125, .5, 2.5e-12
        times = [center-100e-12+i*.125e-12 for i in range(4801)]
        refined = list(times)
        extra.update(coarseWitness=ref(coarse_witness))
        if tail_witness is not None:
            refined.extend(times[-1]+i*.5e-12 for i in range(1,2001))
            extra.update(tailEndSeconds=refined[-1],tailGapPs=tail_ps)
    deck = out/'edge.cir'
    expected = sampling_deck(body, refined)
    if not deck.exists():
        deck.write_text(expected)
    require(deck.read_text() == expected, 'Changed local sampling deck')
    sim = checked(request['ngspice'])
    startup = checked(request['spinit'])
    record(out/'inputs.json', dict(screen=ref(screen), event=event, selected=ref(timing), source=source['deck'],
           deck=ref(deck), simulator=ref(sim), startup=ref(startup), interval=[times[0],times[-1]],gapPs=gap_ps,**extra))
    dest = out/'acquired'
    if not dest.exists():
        work = Path(tempfile.mkdtemp(prefix='attempt-',dir=out))
        with (work/'native.log').open('x') as log:
            subprocess.run([str(sim),'-b',str(deck)],cwd=work,stdout=log,stderr=subprocess.STDOUT,
                           check=True,timeout=900,env=dict(PATH='/usr/bin:/bin',HOME=str(work),
                           OMP_NUM_THREADS='1',NGSPICE_MEAS_PRECISION='17',SPICE_SCRIPTS=str(startup.parent),LC_ALL='C'))
        require((work/'waveform.dat').stat().st_size > 0,'Missing acquired waveform')
        work.rename(dest)
    wave = ref(dest/'waveform.dat')
    result = signed_integrals(wave,ref(dest/'native.log'),bounds,step)
    _, rows = trace(wave)
    gap = max(b[0]-a[0] for a,b in zip(rows,rows[1:]) if a[0]<times[-1] and b[0]>times[0])
    require(gap <= gap_ps*1.00001e-12, 'Requested local spacing was not achieved')
    tail_check = {}
    if tail_witness is not None:
        tail_gap = max(b[0]-a[0] for a,b in zip(rows,rows[1:]) if a[0]<refined[-1] and b[0]>times[-1])
        require(tail_gap <= tail_ps*1.00001e-12,'Requested tail spacing was not achieved')
        tail_check = dict(maximumTailGapSeconds=tail_gap)
    record(out/'readback.json',dict(inputs=ref(out/'inputs.json'),maximumLocalGapSeconds=gap,
           charge=result,passed=all(r['withinFivePercent'] for r in result['integrals'].values()),eligibleForFlow=False,**tail_check))

    if not all(row['withinFivePercent'] for row in result['integrals'].values()):
        from m02_locate_charge_discrepancy import locate
        locate(out/'readback.json',out/'prefixes.json',include_local_end=True)
    metrics = native['measure'](native['read_trace'](checked(wave),control),entry)
    direct = pair['results']['direct']['measurement']
    differences = {key:relative(metrics[key],direct[key]) for key in ('effectiveCapacitanceF','deembeddedEnergyJ')}
    record(out/'metric-comparison.json',dict(readback=ref(out/'readback.json'),worker=ref(worker),
           direct=pair['results']['direct']['waveform'],metrics=metrics,relativeDifferences=differences,
           withinFivePercent=all(v <= .05 for v in differences.values()),eligibleForFlow=False))

    if coarse_witness is not None:
        across = {key:relative(metrics[key],coarse_values[key]) for key in differences}
        record(out/'cross-step.json',dict(coarse=ref(coarse_witness),fine=ref(out/'metric-comparison.json'),
               relativeDifferences=across,passed=all(v <= .05 for v in [*differences.values(),*across.values()])
               and all(v['withinFivePercent'] for v in result['integrals'].values()),eligibleForFlow=False))

        if reference_pair is not None:
            from m02_dff_control_event import analyze_case
            from m02_dff_event_refinement import finer_deck
            reference = read(reference_pair)
            fine_file = checked(reference['fine'])
            fine = read(fine_file)
            require(reference['coarse'] == ref(pair_file) and load(fine['entry']) == load(pair['entry'])
                    and fine['event'] == pair['event'], 'Different reference step pair')
            for side in ('direct','independent'):
                archived_body = checked(pair['results'][side]['deck']).read_text()
                require(checked(fine['results'][side]['deck']).read_text() == finer_deck(archived_body),
                        'Reference fine deck differs from selected event')
            require(fine == json.loads(json.dumps(analyze_case(entry,fine_file.parent),allow_nan=False)),
                    'Reference fine waveform does not replay')
            direct_fine = fine['results']['direct']['measurement']
            matched = {k:relative(metrics[k],direct_fine[k]) for k in differences}
            step_check = out/'cross-step.json'
            record(out/'paired-reference.json',dict(convergence=ref(step_check),reference=ref(reference_pair),
                   fineDirect=ref(fine_file),relativeDifferences=matched,
                   passed=read(step_check)['passed'] and all(v <= .05 for v in matched.values()),eligibleForFlow=False))


def compare_recovered_paths(screen, event, root, recovery):
    """Replay both complete baseline windows with the actual recovered coarse/fine waveforms."""
    from m02_dff_control_event import analyze_case
    from m02_dff_event_refinement import check_baselines, finer_deck
    from m02_mixed_event_refinement import acquire_side, bind

    evidence = read(recovery)
    require(evidence['screen'] == ref(screen) and evidence['event'] == event and evidence['passed'],
            'Expected a passing two-step charge recovery')
    audit = read(screen)
    pair_file = checked(load(audit['baseline'])['events'][event]['source'])
    pair = read(pair_file)
    request = load(audit['request'])
    _,cell,_ = sources(request)
    source_request = checked(load(cell['events'][event]['sources']['eventEnergy'])['request'])
    entry,contract = verified_entry(source_request,pair_file.parent,pair)
    out = root/'recovered-paths'
    out.mkdir(exist_ok=True)
    record(out/'selection.json',dict(screen=ref(screen),event=event,recovery=ref(recovery),original=ref(pair_file)))
    coarse_metrics = checked(evidence['steps']['coarse'])
    fine_file = checked(evidence['steps']['fine'])
    fine_check = read(fine_file)
    fine_pair = load(fine_check['convergence']) if 'convergence' in fine_check else fine_check
    require(fine_pair['coarse'] == ref(coarse_metrics) and fine_pair['passed'], 'Fine and coarse receipts differ')
    pairs = {}
    for stage,metric_file in [('coarse',coarse_metrics),('fine',checked(fine_pair['fine']))]:
        directory = out/stage
        directory.mkdir(exist_ok=True)
        record(directory/'entry.json',entry)
        metric = read(metric_file)
        observed = load(metric['readback'])
        settings = load(observed['inputs'])
        require(settings['screen'] == ref(screen) and settings['event'] == event and observed['passed']
                and settings['source'] == pair['results']['independent']['deck'], 'Mismatched captured event')
        side = directory/'independent'
        side.mkdir(exist_ok=True)
        bind(directory/'independent.cir',settings['deck'])
        bind(side/'waveform.dat',observed['charge']['trace'])
        bind(side/'ngspice.log',observed['charge']['log'])
        direct = pair['results']['direct']
        if stage == 'fine' and 'fineDirect' not in fine_check:
            acquire_side(directory,'direct',finer_deck(checked(direct['deck']).read_text()),read(source_request),True)
        else:
            if stage == 'fine':
                direct = load(fine_check['fineDirect'])['results']['direct']
            side = directory/'direct'
            side.mkdir(exist_ok=True)
            bind(directory/'direct.cir',direct['deck'])
            bind(side/'waveform.dat',direct['waveform'])
            bind(side/'ngspice.log',direct['log'])
        data = analyze_case(entry,directory)
        limit = 5e-12 if stage == 'coarse' else 2.5e-12
        for run_data in data['results'].values():
            _, samples = trace(run_data['waveform'])
            require(all(0 < b[0]-a[0] <= limit*1.00001 for a,b in zip(samples,samples[1:])),
                    'Paired waveform exceeds requested step')
        record(directory/'comparison.json',data)
        pairs[stage] = data
    check_baselines(entry,contract,pairs['coarse'],pairs['fine'],read(source_request),out)
    record(out/'verified.json',dict(selection=ref(out/'selection.json'),windows=ref(out/'bridge-baselines.json'),
           paths={side:ref(out/(side+'-bridge-convergence.json')) for side in ('direct','independent')},
           eligibleForFlow=False))


def recover_event(screen, event, root, reference_pair=None):
    """Use retained captures at each step and advance only on a measured trigger."""
    from m02_native_edge_pair import needs_tail
    from m02_ibex_finish_from_floorplan import save

    def acquire(directory, tail=None, coarse=None):
        directory.mkdir(exist_ok=True)
        with (directory/'run.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            run(screen,event,directory,tail,coarse,reference_pair if coarse else None)
        return read(directory/'readback.json')

    local = root/'local-grid'
    current = local
    result = acquire(local)
    witness = None
    if not result['passed']:
        prefixes = local/'prefixes.json'
        end = load(result['inputs'])['interval'][1]
        if needs_tail(read(prefixes),result['charge']['integrals'],end):
            current = root/'tail-grid'
            witness = prefixes
            result = acquire(current,witness)
    metrics = current/'metric-comparison.json'
    stages = dict(coarse=ref(metrics))
    if result['passed'] and read(metrics)['withinFivePercent']:
        fine = root/(current.name+'-fine')
        acquire(fine,witness,metrics)
        comparison = fine/('paired-reference.json' if reference_pair else 'cross-step.json')
        stages['fine'] = ref(comparison)
        passed = read(comparison)['passed']
    else:
        passed = False
    save(root/'recovery-result.json',dict(screen=ref(screen),event=event,steps=stages,
         passed=passed,eligibleForFlow=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('screen', type=Path)
    parser.add_argument('event')
    parser.add_argument('output', type=Path)
    parser.add_argument('--tail-witness',type=Path)
    parser.add_argument('--coarse-witness',type=Path)
    parser.add_argument('--reference-pair',type=Path)
    parser.add_argument('--recover-event',action='store_true',help='Resume local, tail when indicated, and fine captures')
    args = parser.parse_args()
    if args.recover_event and (args.tail_witness or args.coarse_witness):
        parser.error('Automatic recovery selects its own intermediate witnesses')
    out = args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    if args.recover_event:
        with (out/'recovery.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            recover_event(args.screen.resolve(),args.event,out,args.reference_pair.resolve() if args.reference_pair else None)
        parser.exit()
    with (out/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        run(args.screen.resolve(),args.event,out,args.tail_witness.resolve() if args.tail_witness else None,
            args.coarse_witness.resolve() if args.coarse_witness else None,
            args.reference_pair.resolve() if args.reference_pair else None)
