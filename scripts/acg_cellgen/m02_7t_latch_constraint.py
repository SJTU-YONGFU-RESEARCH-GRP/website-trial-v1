"""Run the measured, repeated state-only setup/hold bracket on a retained SKY130 latch."""
import argparse
import tempfile
import json
import sys
import time
from pathlib import Path

from m02_7t_latch_assembly_v1 import CELL, check_refs, ref
from m02_7t_latch_physical_v1 import prerequisite
from sequential_latch_promotion_v1 import authenticate_trial, bracket_value, tested_high_width, verify_high_pulse_runs as verify_distinct_runs

ROOT=Path('/home/duhaochen/dtco-m2-inputs/latch-pex-cut-aware-v1')
SETUP=('joint-bracket-prospective-v4','abc14de8918279acab32a4dfd92dbf4f8f0b01ff28610223dcbba7da5a9772d5')
KITS={
    'setup_D_rise':SETUP, 'setup_D_fall':SETUP,
    'hold_D_rise':('joint-bracket-hold_d_rise-v1','9f9a48d6f6f7efc142fd60b333f1c5a6c101aaa847dfc5c915dd88acc799e7ce'),
    'hold_D_fall':('joint-bracket-hold_d_fall-v1','d9cdad0f105f6fc749af5759a3e44fa5757a5f7f90b229ef668cf46e51cb8ebb'),
    'pulse_G_low':('low-pulse-postcapture-v1','fc261ed0edc5b7b9da1cca49257d2b7e8c2c7a7bb44f6d6efb3bae4e7dc9e087'),
    'pulse_G_high':('high-pulse-isolation-v3','2587001d01fa3f87e9d54af8537074afab22c36cbe4186a105757038b3deda07'),
}
PACKAGE=Path('/home/duhaochen/dtco-m2-inputs/libcharx-sequential-v1')


def put(path, value):
    pending = path.with_suffix('.pending')
    pending.write_text(json.dumps(value,indent=2)+'\n')
    pending.replace(path)


# A clean simulator timeout at the arc deadline may resume from authenticated trials.
RESUMABLE_DEADLINE = 75


def clean_deadline(exc, out, deadline, gained_trials, *, coordinate=None):
    if not gained_trials or time.monotonic() < deadline:
        return False
    message = str(exc)
    prefix = 'native run unavailable or cleanup unverified; evidence at '
    if isinstance(exc, TimeoutError) and message.startswith(prefix):
        run = Path(message[len(prefix):]).resolve()
        if not run.is_relative_to(out.resolve()) or not (run/'process.json').is_file():
            return False
        status = json.loads((run/'process.json').read_bytes())
    elif coordinate is not None and message == 'native process failed/timed out/cancelled; not an electrical failure':
        ledger = out/'direct'/'runs.json'
        if not ledger.is_file():
            return False
        records = json.loads(ledger.read_bytes())
        if not records:
            return False
        last = records[-1]
        folder = ledger.parent/f'run-{len(records)-1:04d}'
        status = last['process']
        if (last.get('coordinateSeconds') != coordinate or status.get('cwd') != str(folder)
                or last['deck']['path'] != str(folder/'bench.cir') or status.get('launchError')):
            return False
    else:
        return False
    return (status.get('timedOut') is True and status.get('cancelled') is False
            and status.get('cleanupStatus') == 'GROUP_GONE' and status.get('cleanupError') is None)


def constraint_attempt(directory, arc):
    """Keep interrupted trials at their original paths for waveform provenance."""
    attempt = directory/arc
    index = 1
    partial = None
    while attempt.is_dir() and not (attempt/'result.json').exists():
        if (attempt/'prepared.json').is_file() and (attempt/'trials.json').is_file():
            partial = attempt
        index += 1
        attempt = directory/f'{arc}-attempt-{index}'
    if not attempt.exists() and partial is not None:
        return partial
    return attempt


def verify_data_trial(acquisition, contract, request, meta, independent, item):
    """Repeat the acquisition kit's state and transition checks on saved traces."""
    from types import SimpleNamespace
    from libcharx.spice import SpiceSimulator

    coordinate = item['coordinateSeconds']
    scenario = independent['scenarioArgs']
    if item['path'] == 'direct':
        direct = acquisition.direct
        record = json.loads(Path(item['measurement']['path']).read_bytes())
        plan = direct.make_plan(contract, meta, request['simulation'], coordinate)
        trace = direct.read_wave(Path(record['waveform']['path']), (*direct.input_roles(contract), 'Q'))
        artifacts = {key: record[key] for key in ('deck', 'waveform', 'rawMeasurement')}
        raw = Path(record['rawMeasurement']['path']).read_text()
        values, _ = direct.measurement_values('SD_MEAS_BEGIN' + raw + 'SD_MEAS_END')
        rebuilt = direct.measured_record(meta, plan, trace, values, artifacts, item['runId'],
                                         coordinate, None, False)
        if any(record.get(key) != value for key, value in rebuilt.items()):
            raise ValueError('Stored direct measurement differs from waveform')
        roles = {'D': 'v(sd_d)', 'G': 'v(sd_g)'}
        result = SimpleNamespace(time_points=trace['time'], voltages={v: trace[v] for v in roles.values()})
        windows = [{'end_seconds': plan['beforeInterval'][1], 'expected_state': plan['before']},
                   {'start_seconds': plan['afterInterval'][0], 'expected_state': plan['after']}]
        gap = meta['windowPolicy']['maximumSampleGapSeconds']
        passed = rebuilt['passed']
    else:
        work = Path(item['workDir'])
        result = SpiceSimulator(working_dir=str(work))._parse_ngspice_wrdata(str(work/'wave.dat'))
        if not result.success:
            raise ValueError('Independent data waveform could not be read')
        plan = acquisition.build_scenario_deck(**scenario, coordinate_seconds=coordinate)
        windows = plan['observation_windows']
        roles = independent['roleVectors']
        gap = independent['maxGapSeconds']
        outcome = acquisition.classifier.classify_observed_windows(
            result=result, windows=windows, role_vectors=roles, vdd=scenario['vdd'],
            vss=scenario['vss'], max_gap_seconds=gap, minimum_duration_seconds=scenario['observation_seconds'])
        if outcome['status'] not in ('pass', 'physical_failure'):
            raise ValueError('Independent data waveform has no electrical decision')
        passed = outcome['status'] == 'pass'
    transition = acquisition.validate(result, {'observation_windows': windows}, roles,
                                      scenario['vdd'], scenario['vss'], gap, scenario['kind'], coordinate)
    if item['passed'] is not passed or transition != item['transition']:
        raise ValueError('Stored data decision or transition differs from waveform')


def verify_pulse(acquisition, contract, request, meta, independent, item):
    """Reclassify the authenticated waveform using the original capture windows."""
    width = item['coordinateSeconds']
    if item['path'] == 'direct':
        measurement = json.loads(Path(item['measurement']['path']).read_bytes())
        if measurement['coordinateSeconds'] != width:
            raise ValueError('Direct measurement coordinate differs from pulse width')
        direct = acquisition.direct
        trace = direct.read_wave(Path(measurement['waveform']['path']), (*direct.input_roles(contract), 'Q'))
        vectors = [trace[name] for name in ('time', 'v(sd_d)', 'v(sd_g)', 'v(sd_q)')]
        plan = direct.make_plan(contract, meta, request['simulation'], width)
        before, after = plan['beforeInterval'], plan['afterInterval']
        gap = meta['windowPolicy']['maximumSampleGapSeconds']
    else:
        work = Path(item['workDir'])
        plan = acquisition.build(**independent['scenarioArgs'], coordinate_seconds=width)
        from libcharx.spice import SpiceSimulator
        parsed = SpiceSimulator(working_dir=str(work))._parse_ngspice_wrdata(str(work/'wave.dat'))
        if not parsed.success:
            raise ValueError('Independent pulse waveform could not be read')
        volts = {key.lower(): value for key, value in parsed.voltages.items()}
        roles = independent['roleVectors']
        vectors = [parsed.time_points, *(volts[roles[k].lower()] for k in ('D','G','Q'))]
        before, after = [(w['start_seconds'], w['end_seconds']) for w in plan['observation_windows']]
        gap = independent['maxGapSeconds']
    result = acquisition.classify(*vectors, vdd=meta['condition']['vddV'], vss=meta['condition']['vssV'],
                                  before=before, after=after, gap=gap, requested_width=width)
    if (result != item['pulseCheck'] or result['status'] not in ('PASS', 'FAIL')
            or item['passed'] is not (result['status'] == 'PASS')):
        raise ValueError('Stored pulse decision differs from waveform')


def bind_folded_function(request, publication, direct_producer):
    from m02_sample_routed_latch_timing import selected
    from m02_7t_dff_catalog import load
    point=publication.parent.name
    function, _, sweep=selected(point,publication)
    if function['variables']['tx_arrangement'] == 'interdigit':
        physical = load(function['physical'])
        verification = physical['summary']
        source = physical['reference']
        if source != ref(Path(source['path'])) or source['sha256'] != physical['source']['sha256']:
            raise ValueError('Constraint reference differs from the verified schematic')
    else:
        physical = load(load(function['route'])['source'])
        verification = physical['pv']
        source = ref(Path(physical['gds']['path']).with_name('cell.sp'))
    pv = load(verification)
    if (physical['gds']!=sweep['gds'] or pv['pass'] is not True or pv['topcell']!=function['master']
            or pv['source_netlist_hash']!='sha256:'+source['sha256']
            or pv['gds_hash']!='sha256:'+physical['gds']['sha256']):
        raise ValueError('Folded latch layout and reference circuit differ from verification')
    request['circuit']['subckt']=function['master']
    request['extractedNetlist']=function['input']
    request['extractionEvidence']=function['extraction']
    request['models']=dict(entry=function['model'],files=function['models'],sectionsByCorner={'tt':'tt'})
    request['bindings'].update(gds=physical['gds'],source=source,physicalPv=verification,
                               pex=function['extraction'],directProducer=ref(direct_producer))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('arc',choices=sorted(KITS))
    sources=parser.add_mutually_exclusive_group()
    sources.add_argument('--measured-model',type=Path)
    sources.add_argument('--routed-source',type=Path,help='Bind a routed 9T latch extraction and its verified functional model')
    sources.add_argument('--folded-function',type=Path,help='Bind a sampled folded 7T latch and its verified layout')
    parser.add_argument('--check-only',action='store_true')
    parser.add_argument('--resume', action='store_true', help='Verify a completed measurement before reusing it')
    parser.add_argument('--verify-trials', action='store_true', help='Replay every saved bracket decision without running a simulator')
    parser.add_argument('--verify-prefix', action='store_true', help='Replay the available trial history and report the next requested measurement')
    parser.add_argument('--wall-seconds',type=int,default=1200,help='Elapsed-time budget for acquiring the remaining trials of this arc')
    args=parser.parse_args()
    if args.wall_seconds<=0:
        parser.error('--wall-seconds must be positive')
    if args.verify_trials and (not args.resume or args.check_only or args.arc == 'pulse_G_high'):
        parser.error('--verify-trials requires --resume and a bracket arc')
    if args.verify_prefix and (not args.resume or args.check_only or args.verify_trials):
        parser.error('--verify-prefix requires --resume and a measurement arc')
    work,out=args.work.resolve(),args.out.resolve()
    if args.verify_prefix and not (out/'trials.json').is_file():
        raise ValueError('No saved trials for prefix verification')
    if args.folded_function and work!=ROOT:
        parser.error('--folded-function uses the reference constraint kits')
    if args.routed_source and work != ROOT:
        parser.error('--routed-source requires the 9T kits and supplies its own measured model')
    if work != ROOT:
        prerequisite(work)
    name,digest=KITS[args.arc]
    kit=ROOT/name
    lock=kit/'input-manifest.json'
    check_refs({lock:digest})
    check_refs(json.loads(lock.read_text())['files'])
    sys.path[:0]=[str(kit),str(PACKAGE)]
    import acquisition
    from joint_bracket import joint_bracket
    request=json.loads((kit/'request.json').read_text())
    if args.measured_model:
        from m02_7t_latch_measure_v1 import bind_models
        check_refs(bind_models(request,args.measured_model))
    if args.folded_function:
        bind_folded_function(request,args.folded_function.resolve(),Path(acquisition.direct.__file__))
    elif args.routed_source:
        from m02_7t_dff_catalog import read, load, verify
        routed = read(args.routed_source.resolve())
        functional = read(args.routed_source.resolve().parent/'directed-function/receipt.json')
        verify(routed)
        verify(functional)
        if not (routed['master'] == functional['master'] == request['circuit']['subckt']
                and functional['passed'] and functional['input'] == routed['netlist']
                and functional['model'] in functional['models']):
            raise ValueError('Routed extraction differs from functional simulation')
        layout = load(routed['route'])
        if functional.get('variables',{}).get('pin_access_count')==2:
            windows=load(layout['source'])
            if windows['count']!=2 or windows['physicalVerification']!=routed['pv']:
                raise ValueError('Dual contact verification differs from extraction')
            physical,abstract=windows['gds'],windows['lef']
        else:
            physical,abstract=layout['physical'],layout['abstract']
        if physical != routed['gds'] or abstract != routed['lef']:
            raise ValueError('Routed geometry differs from extraction')
        source = ref(Path(routed['pv']['path']).parents[1]/'pv-inputs/cell.sp')
        request['extractedNetlist'] = routed['netlist']
        request['extractionEvidence'] = routed['extraction']
        request['bindings'].update(gds=routed['gds'], source=source, physicalPv=routed['pv'],
                                   pex=routed['extraction'], directProducer=ref(Path(acquisition.direct.__file__)))
        request['models'] = dict(entry=functional['model'], files=functional['models'], sectionsByCorner={'tt':'tt'})
    elif work == ROOT:
        # These six original kits were acquired on the retained 9T latch.
        ev=json.loads(Path(request['extractionEvidence']['path']).read_bytes())
        if (request['circuit']['subckt'] != 'research_hierarchical_latch'
                or ev.get('status') != 'PASS' or ev['gdsSha256'] != request['bindings']['gds']['sha256']
                or ev['extractedNetlistSha256'] != request['extractedNetlist']['sha256']):
            raise ValueError('Invalid 9T latch extraction')
    else:
        pv=json.loads((work/'pv-receipt.json').read_text())
        request['circuit']['subckt']=CELL
        request['extractedNetlist']=ref(work/'pex/output/extracted.rc.spice')
        request['extractionEvidence']=ref(work/'pex/output/extraction-evidence.json')
        request['bindings'].update(gds=pv['candidate'],source=pv['reference'],physicalPv=ref(work/'pv-receipt.json'),
                                   pex=request['extractionEvidence'],directProducer=ref(Path(acquisition.direct.__file__)))
    reuse = args.resume and out.exists()
    if args.verify_trials and not (out/'result.json').is_file():
        raise ValueError('A completed bracket is required for verification')
    if not reuse:
        out.mkdir(parents=True,exist_ok=False)
    if args.measured_model or args.routed_source or args.folded_function:
        closure = out/'model-closure.json'
        if reuse:
            if json.loads(closure.read_bytes()) != request['models']:
                raise ValueError('Stored model closure differs from the requested model')
        else:
            put(closure,request['models'])
        request['bindings']['modelClosure']=ref(closure)
    if reuse:
        if json.loads((out/'request.json').read_bytes()) != request:
            raise ValueError('Stored constraint request differs from current inputs')
    else:
        put(out/'request.json',request)
    acquisition.HERE=out
    _,contract,inventory,meta,independent=acquisition.prepare(args.arc)
    prepared=dict(arc=args.arc,request=ref(out/'request.json'),inputs=inventory)
    if reuse and json.loads((out/'prepared.json').read_bytes()) != prepared:
        raise ValueError('Constraint checkpoint belongs to different inputs')
    completed_high = None
    if reuse and (out/'result.json').exists() and not (args.verify_trials or args.verify_prefix):
        result = json.loads((out/'result.json').read_bytes())
        if result['request'] != prepared['request'] or result['arc'] != args.arc:
            raise ValueError('Constraint checkpoint belongs to different inputs')
        record=ref(out/'result.json')
        if args.arc == 'pulse_G_high':
            from m02_latch_isolation_control import verify_control
            control_ref = verify_control(record)
            _, replay=tested_high_width(record)
            control=Path(control_ref['path'])
            if (ref(control) != result['transparentControl']
                    or json.loads(control.read_bytes())['distinguishesTransparentFault'] is not True):
                raise ValueError('High-pulse checkpoint lacks a discriminating control')
            replay['transparentControl']=ref(control)
        else:
            value,_=bracket_value(record,args.arc,meta['bracketPolicy']['passDirection'])
            replay=dict(arc=args.arc,passingSeconds=value,
                        criterion='post-close-capture-v1' if args.arc=='pulse_G_low' else 'state_only')
        replay_file = out/'replay.json'
        if replay_file.exists() and json.loads(replay_file.read_bytes()) != replay:
            raise ValueError('Stored replay differs from measured trials')
        if args.arc == 'pulse_G_high':
            completed_high = result
            args.verify_prefix = True
        else:
            if not replay_file.exists():
                put(replay_file,replay)
            if args.check_only:
                print('Verified existing constraint:',args.arc,flush=True)
                return
            args.verify_trials = True
    if not reuse:
        put(out/'prepared.json',prepared)
    if args.check_only and completed_high is None:
        return
    deadline=time.monotonic()+args.wall_seconds
    trials=[]
    def guard():
        if len(trials) < 46 and len(trials) > len(saved) and time.monotonic() >= deadline:
            raise SystemExit(RESUMABLE_DEADLINE)
        if time.monotonic()>=deadline or len(trials)>=46:
            raise TimeoutError('constraint acquisition budget reached')
    history = out/'trials.json'
    saved = json.loads(history.read_bytes()) if reuse and history.exists() else []
    acquire = None
    runs = None
    class NextTrial(Exception):
        pass

    def sample(path,x):
        nonlocal acquire, runs
        if len(trials) < len(saved):
            item = saved[len(trials)]
            if (item['path'] != path or item['coordinateSeconds'] != x
                    or (not args.arc.startswith('pulse_G_') and item['transition']['requestedCoordinateSeconds'] != x)):
                raise ValueError('Stored trial differs from the next bracket coordinate')
            origin = Path(item['measurement']['path'] if path == 'direct' else item['workDir']).resolve()
            if not origin.is_relative_to(out):
                raise ValueError('Stored trial belongs to a different measurement directory')
            authenticate_trial(item)
            if args.arc.startswith('pulse_G_'):
                verify_pulse(acquisition, contract, request, meta, independent, item)
            else:
                verify_data_trial(acquisition, contract, request, meta, independent, item)
            trials.append(item)
            return item
        if args.verify_prefix:
            raise NextTrial(path,x)
        if args.verify_trials:
            raise ValueError('Stored bracket lacks a trial')
        if acquire is None:
            runs = out/'runs'
            if runs.exists():
                runs = Path(tempfile.mkdtemp(prefix='continuation-',dir=out))/'runs'
            acquire = acquisition.make_acquirer(args.arc,runs,deadline,guard)
        try:
            item=dict(acquire(path,x),path=path,coordinateSeconds=x)
        except (TimeoutError, ValueError) as exc:
            if clean_deadline(exc,runs,deadline,len(trials)>len(saved),
                              coordinate=x if path == 'direct' else None):
                print(str(exc), file=sys.stderr)
                raise SystemExit(RESUMABLE_DEADLINE) from exc
            raise
        trials.append(item)
        put(out/'trials.json',trials)
        return item
    if args.arc == 'pulse_G_high':
        # All four coordinate-specific transparent controls were distinguishable here.
        width=1.6e-9
        low,high=request['simulation']['constraintRangesSeconds'][args.arc]
        if not low <= width <= high:
            raise ValueError('Tested isolation width outside declared range')
        if len(saved) > 4:
            raise ValueError('High-pulse history exceeds the four planned trials')
        sequence = ('direct','independent','direct','independent')
        if completed_high is not None and (len(saved) != len(sequence) or saved != completed_high['trials']):
            raise ValueError('High-pulse checkpoint differs from its four saved trials')
        for path in sequence[:len(saved)] if args.verify_prefix else sequence:
            sample(path,width)
        verify_distinct_runs(trials)
        if args.verify_prefix:
            acquisition.direct.revalidate(inventory)
            if completed_high is not None:
                if not replay_file.exists():
                    put(replay_file,replay)
                print('Verified four saved high-pulse trials:',args.arc,flush=True)
                return
            next_trial = dict(path=sequence[len(saved)],coordinateSeconds=width) if len(saved)<len(sequence) else None
            print(json.dumps(dict(arc=args.arc,verifiedTrials=len(trials),nextTrial=next_trial,request=prepared['request'])))
            return
        acquisition.direct.revalidate(inventory)
        if work != ROOT:
            prerequisite(work)
        criterion='opaque-high-isolation-at-most-20-percent-and-postcapture-at-least-80-percent-v2'
        passed=all(t['passed'] for t in trials)
        observation=dict(arc=args.arc,criterion=criterion,widthSeconds=width,trials=trials,
            status='TESTED_CONSERVATIVE_WIDTH_ONLY' if passed else 'FAILED_AT_TESTED_WIDTH',
            boundary='UNKNOWN',thresholdAgreement='UNAVAILABLE',eligibleForFlow=False,request=ref(out/'request.json'))
        if not passed:
            observation['criterion']='opaque-isolation-nominal-trial-failed'
            put(out/'result.json',observation)
            put(out/'replay.json',dict(status=observation['status'],boundary='UNKNOWN'))
            return
        predicate=out/'nominal-predicate.json'
        put(predicate,observation)
        # A slow transparent cell can look isolated throughout a short pulse.
        # Exercise the same nominal deck with the physical gate held open.
        from m02_latch_isolation_control import resume_control
        control_result, discriminates = resume_control(out, predicate)
        if discriminates:
            observation['transparentControl']=control_result
            put(out/'result.json',observation)
            _,replay=tested_high_width(ref(out/'result.json'))
            replay['transparentControl']=control_result
        else:
            original=observation
            original.update(status='INCONCLUSIVE_TRANSPARENT_CONTROL_PASSED',
                            criterion='opaque-isolation-unresolved-transparent-control-passed',
                            transparentControl=control_result)
            put(out/'result.json',original)
            replay=dict(arc=args.arc,status=original['status'],widthSeconds=width,boundary='UNKNOWN',
                        transparentControl=control_result)
        put(out/'replay.json',replay)
        return
    low,high=request['simulation']['constraintRangesSeconds'][args.arc]
    policy=meta['bracketPolicy']
    next_trial = None
    try:
        bracket=joint_bracket(sample,low,high,policy['resolutionSeconds'],max_coordinates=20,pass_direction=policy['passDirection'])
    except NextTrial as stop:
        path, coordinate = stop.args
        next_trial = dict(path=path, coordinateSeconds=coordinate)
    if len(trials) < len(saved):
        raise ValueError('Checkpoint extends beyond the measured bracket')
    verify_distinct_runs(trials)
    if args.verify_prefix:
        acquisition.direct.revalidate(inventory)
        print(json.dumps(dict(arc=args.arc,verifiedTrials=len(trials),nextTrial=next_trial,
                              request=prepared['request'])))
        return
    acquisition.direct.revalidate(inventory)
    if work != ROOT:
        prerequisite(work)
    result = dict(arc=args.arc,bracket=bracket,trials=trials,request=ref(out/'request.json'),eligibleForFlow=False)
    if args.verify_trials:
        if result != json.loads((out/'result.json').read_bytes()):
            raise ValueError('Replayed bracket differs from saved result')
        bracket_value(ref(out/'result.json'),args.arc,policy['passDirection'])
        print(f'Verified {len(trials)} trials and complete {args.arc} bracket')
        return
    put(out/'result.json',result)
    value,_=bracket_value(ref(out/'result.json'),args.arc,policy['passDirection'])
    put(out/'replay.json',dict(arc=args.arc,passingSeconds=value,criterion='post-close-capture-v1' if args.arc=='pulse_G_low' else 'state_only'))


if __name__=='__main__':
    main()
