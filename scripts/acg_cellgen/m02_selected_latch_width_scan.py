"""Replay the fixed-width scan for the latch actually selected at each M02 coordinate."""
import argparse
import json
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_latch_reopen_delay import verify_layout
from m02_latch_preconditioned_hold import refined_folder, compare_setup, endpoint_issues, endpoint_status, phase_window_budget, probe_lock, scan_contract_width


def selected_inputs(web, publication, coordinate):
    candidate = read(web)
    latch = load(candidate['latchReadback'])
    plan = load(candidate['plan'])
    receipt = load(candidate['library'])
    assembly = load(receipt['preparation']['assembly']['manifest'])
    cell, = [row for row in assembly['selection']['cells'] if row['masterName'] == latch['master']]
    characterization = load(cell['evidence']['characterization'])
    response = read(publication)
    request = load(response['request'])
    if (candidate['coordinate'] != coordinate or latch['coordinate'] != coordinate
            or receipt['coordinate'] != coordinate or latch['plan'] != candidate['plan']
            or latch['selectedLiberty'] != plan['branches']['treatment']['liberty']
            or cell['workflowId'] != latch['workflow']
            or cell['evidence']['characterization'] != latch['characterization']
            or characterization['request'] != latch['request']
            or checked(latch['request']).read_bytes() != checked(response['request']).read_bytes()
            or request['cellName'] != latch['master']
            or request['sourceProvenance'].get('sourceFrameAudit') != response['geometryAudit']):
        raise ValueError('Width scan inputs differ from the selected web latch: '+coordinate)
    verify_layout(request, response['testedLayout'])
    for binding in (latch['selectedLiberty'], request['extractedNetlist']):
        checked(binding)
    return dict(web=ref(web), candidate=candidate['candidate'], selected=latch['workflow'],
                publishedResponse=ref(publication), request=latch['request'])


COORDINATES = ('h7-v095', 'h7-v105', 'h9-v095', 'h9-v105')


def selected_web(release, coordinate):
    manifest = release/'delivered-web-qualifications.json'
    if not manifest.exists():
        manifest = release/'selected-web-qualifications.json'
    if not manifest.exists():
        return release/'web-selected-event-power-v1'/coordinate/'candidate/web/web-qualification.json'
    selection = read(manifest)
    if set(selection) != set(COORDINATES):
        raise ValueError('Expected one selected qualification per M02 coordinate')
    entry = selection[coordinate]
    path = checked(dict(path=str(release/entry['path']), sha256=entry['sha256']))
    web = read(path)
    if web['coordinate'] != coordinate or web['candidate'] != entry['candidate']:
        raise ValueError('Selected qualification identity differs: '+coordinate)
    return path


def verify_trial_process(trial):
    process = load(trial['nativeProcess'])
    for field in ('runId','simulatorExitCode','timedOut'):
        if type(trial[field]) is not type(process[field]) or trial[field] != process[field]:
            raise ValueError('Pulse trial differs from native process: '+field)
    for field, source in [('deck','deck'),('waveform','waveform'),('rawMeasurement','log')]:
        if trial[field] != process[source]:
            raise ValueError('Pulse trial differs from native process: '+field)
        checked(process[source])
    checked(process['simulator'])
    checked(process['startup'])


def pulse_bracket_report(metric, bounds, records):
    """Assemble measured endpoint repetitions using the bridge's constraint checker."""
    from sequential_bridge_contract import _bracket, digest
    policy = metric['bracketPolicy']
    result = dict(paths={},issues=[],qualifiedMinimumHighPulseSeconds=None)
    seen = set()
    for path in ('direct','independent'):
        bound = bounds[path]
        if not bound['resolved']:
            result['issues'].append(path+': no adjacent measured failure and pass')
            continue
        bracket = dict(passDirection=policy['passDirection'],resolutionSeconds=policy['resolutionSeconds'],converged=True)
        for label, key in [('fail','failedPs'),('pass','passedPs')]:
            width = bound[key]
            indexed = {}
            for measured_width,repeat,export in records:
                if measured_width!=width:
                    continue
                trial = export['paths'][path]
                if 'nativeProcess' not in trial:
                    continue
                verify_trial_process(trial)
                if repeat in indexed:
                    raise ValueError('Duplicate pulse repeat at the same width')
                indexed[repeat] = trial
            if set(indexed)!=set(range(1,policy['repeats']+1)):
                result['issues'].append(f'{path}: incomplete native {label} trials at {width} ps')
                break
            bracket[label+'CoordinateSeconds'] = width/1_000_000_000_000
            bracket[label+'Trials'] = [indexed[k] for k in sorted(indexed)]
        else:
            record = dict(value=bracket['passCoordinateSeconds'],measurementContextSha256=digest(metric),
                          origin='measured',method='transient_measurement',bracket=bracket)
            used = set()
            try:
                _bracket(record,metric,used)
            except ValueError as error:
                result['issues'].append(path+': '+str(error))
                continue
            if not seen.isdisjoint(used):
                raise ValueError('Direct and independent pulse measurements reuse a run')
            seen.update(used)
            result['paths'][path] = record
    if len(result['paths'])==2:
        a,b = [result['paths'][path]['value'] for path in ('direct','independent')]
        result['relativeDifference'] = abs(a-b)/max(a,b)
        if result['relativeDifference']<=.05:
            result['qualifiedMinimumHighPulseSeconds'] = a
        else:
            result['issues'].append('Passing pulse widths differ by more than five percent')
    return result


def verified_high_pulse(request, metric):
    """Rebuild a selected pulse limit from the same extracted cell and repeated native waves."""
    from tempfile import TemporaryDirectory
    from m02_latch_preconditioned_hold import compare_reopening

    bracket = load(request['measuredHighPulse'])
    if not bracket.get('qualifiedMinimumHighPulseSeconds') or bracket.get('issues') != []:
        raise ValueError('No qualified latch pulse bracket')
    web = checked(bracket['web'])
    candidate = read(web)
    prior = load(load(candidate['latchReadback'])['request'])
    if {k:v for k,v in request.items() if k!='measuredHighPulse'} != prior:
        raise ValueError('Pulse bracket belongs to another latch request')
    scan = load(bracket['scan'])
    anchor_phase = load(scan['reference'])
    publication = checked(anchor_phase['publication'])
    release = publication.parents[2]
    anchor_file = checked(anchor_phase['probe'])
    anchor = read(anchor_file)
    physical = load(load(load(read(publication)['response'])['shortSource'])['request'])
    bounds = scan['measuredBrackets']
    repeats = bounds['repeatVerification']
    if not repeats['confirmed'] or len(repeats['trials'])!=len(bracket['endpointWindows']):
        raise ValueError('Latch pulse endpoint repetitions are incomplete')
    records = []
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for trial, item in zip(repeats['trials'],bracket['endpointWindows']):
            if not trial['matched'] or any(trial[k]!=item[k] for k in ('widthPs','repeat')):
                raise ValueError('Latch pulse endpoint repetition differs')
            phase = checked(trial['phase'])
            measurement = read(phase)
            if measurement['widthPs']!=trial['widthPs'] or measurement['publication']!=anchor_phase['publication']:
                raise ValueError('Latch pulse phase or width differs')
            probe = checked(measurement['probe'])
            if trial['widthPs']!=anchor['widthPs']:
                compare_reopening(anchor_file,probe,work/'reopening.json')
            else:
                observed = read(probe)
                for side, cases in anchor['paths'].items():
                    for kind, capture in cases.items():
                        if checked(capture['deck']).read_bytes()!=checked(observed['paths'][side][kind]['deck']).read_bytes():
                            raise ValueError('Repeated reference pulse uses another stimulus')
            fresh = work/'windows.json'
            export_pulse_windows(release,web,candidate['coordinate'],phase,fresh)
            rebuilt, archived = read(fresh), load(item['record'])
            if any(rebuilt[k]!=archived[k] for k in rebuilt if k!='paths'):
                raise ValueError('Pulse export belongs to another candidate or phase')
            for side, current in rebuilt['paths'].items():
                stored = archived['paths'][side]
                for field in ('endpoint','coordinateSeconds','sweepPulse','phaseWindows','beforeWindows','afterWindows'):
                    if current.get(field)!=stored.get(field):
                        raise ValueError('Published pulse windows differ from waveform replay')
                if 'nativeProcess' in stored:
                    verify_trial_process(stored)
                    process = load(stored['nativeProcess'])
                    if process['simulator']!=physical['bindings']['simulator'] or process['startup']!=physical['ngspiceStartup']:
                        raise ValueError('Pulse process uses another simulator or startup')
                    if any(current[k]['sha256']!=stored[k]['sha256'] for k in ('waveform','deck')):
                        raise ValueError('Pulse process uses another waveform or deck')
            records.append((item['widthPs'],item['repeat'],archived))
    proof = pulse_bracket_report(metric,bounds['paths'],records)
    if proof['qualifiedMinimumHighPulseSeconds'] is None or any(proof[k]!=bracket[k] for k in proof):
        raise ValueError('Published pulse bracket differs from measured endpoints')
    values = {side:record['value'] for side,record in proof['paths'].items()}
    return values['direct'],dict(thresholdBoundaryKnown=True,passingSeconds=values,
                                relativeDifference=proof['relativeDifference'],evidence=request['measuredHighPulse'])


def scan_suffix(challenge_delay_ps,challenge_slew_ps,setup_margin_ps):
    suffix = '' if challenge_delay_ps is None else f'-challenge-{challenge_delay_ps}ps'
    if challenge_slew_ps is not None:
        if challenge_slew_ps <= 0:
            raise ValueError('Challenge slew must be positive')
        suffix += f'-slew-{challenge_slew_ps}ps'
    if setup_margin_ps < 0:
        raise ValueError('Setup margin must be nonnegative')
    if setup_margin_ps != 2000:
        suffix += f'-setup-{setup_margin_ps}ps'
    return suffix


def replay(release, challenge_delay_ps=None, coordinate=None, setup_margin_ps=2000, candidate_web=None, challenge_slew_ps=None):
    if candidate_web is not None and coordinate not in COORDINATES:
        raise ValueError('An explicit web selection requires one coordinate')
    root = release/'latch-reopen-delay-v1'
    suffix = scan_suffix(challenge_delay_ps,challenge_slew_ps,setup_margin_ps)
    baseline_name = 'preconditioned-hold'+scan_suffix(challenge_delay_ps,challenge_slew_ps,2000)
    results = {}
    coordinates = COORDINATES if coordinate is None else (coordinate,)
    for coordinate in coordinates:
        web = candidate_web or selected_web(release,coordinate)
        publication = root/coordinate/'published-response.json'
        row = selected_inputs(web, publication, coordinate)
        output = publication.parent/('preconditioned-hold'+suffix)
        with probe_lock(output):
            scan_contract_width(publication, output, 2400, setup_margin_ps, challenge_delay_ps, challenge_slew_ps)
            scan = output/f'scan-2400-margin{setup_margin_ps}.json'
            outcome = read(scan)
            row.update(challengeDelayPs=challenge_delay_ps, scan=ref(scan), verdict=outcome['verdict'],
                       qualifiedMinimumHighPulseSeconds=outcome['qualifiedMinimumHighPulseSeconds'])
            if challenge_slew_ps is not None:
                row['challengeSlewPs'] = challenge_slew_ps
            if setup_margin_ps != 2000:
                row['setupMarginPs'] = setup_margin_ps
                baseline = publication.parent/baseline_name/'2400-full-setup-margin2000/verification.json'
                if baseline.is_file():
                    current = output/f'2400-full-setup-margin{setup_margin_ps}/verification.json'
                    first, second = (current, baseline) if setup_margin_ps < 2000 else (baseline, current)
                    comparison = output/'initial-write-comparison.json'
                    compare_setup(first, second, comparison)
                    row['initialWriteComparison'] = ref(comparison)
            for key in ('measuredBrackets', 'lowerGridMeasurements', 'unobservableNextWidth'):
                if key in outcome:
                    row[key] = outcome[key]
            if 'measuredBrackets' in outcome:
                records = []
                for trial in outcome['measuredBrackets']['repeatVerification']['trials']:
                    phase = checked(trial['phase'])
                    name = 'bridge-windows-'+row['web']['sha256']+'.json'
                    record = phase.parent/name
                    export_pulse_windows(release,web,coordinate,phase,record,replay_process=True)
                    records.append(dict(widthPs=trial['widthPs'],repeat=trial['repeat'],record=ref(record)))
                row['bridgeEndpointWindows'] = records
                from sequential_bridge_contract import expected_metrics
                metric, = [m for m in expected_metrics(load(row['request'])['contract']).values()
                           if m.get('identity')=='pulse_G_high']
                bounds = outcome['measuredBrackets']
                bridge = pulse_bracket_report(metric,bounds['paths'],[
                    (item['widthPs'],item['repeat'],load(item['record'])) for item in records])
                destination = output/('pulse-bracket-'+row['web']['sha256']+'.json')
                save(destination,dict(web=row['web'],scan=ref(scan),endpointWindows=records,**bridge))
                row.update(bridgePulseBracket=ref(destination),
                           qualifiedMinimumHighPulseSeconds=bridge['qualifiedMinimumHighPulseSeconds'])
                if bridge['qualifiedMinimumHighPulseSeconds'] is not None:
                    request = dict(load(row['request']),measuredHighPulse=row['bridgePulseBracket'])
                    verified_high_pulse(request,metric)
                    ready = output/('measured-pulse-request-'+row['bridgePulseBracket']['sha256']+'.json')
                    save(ready,request)
                    row['measuredPulseRequest'] = ref(ready)
            if 'selection' in outcome:
                selected = load(outcome['selection'])
                row.update(selection=outcome['selection'], testedPs=selected['testedPs'])
                for key in ('nextLowerPs', 'endpointByPath', 'predictedNextLowerWindowSlackPs'):
                    if key in selected:
                        row[key] = selected[key]
                if 'result' in selected:
                    row['phaseWindowBudget'] = phase_window_budget(checked(selected['result']))
            # The point below the first passing width often explains why the
            # measurement stopped. Keep its actual window alongside the pass.
            lower = outcome.get('lowerGridMeasurements', [])
            if lower:
                last = lower[-1]
                phase_file = checked(last['result'])
                phase = read(phase_file)
                states = {path:endpoint_status(value) for path,value in phase['paths'].items()}
                if phase['widthPs'] != last['widthPs'] or states != last['endpointByPath']:
                    raise ValueError('Lower grid endpoint differs from its phase')
                if any(value['status']=='insufficient observation time' for value in phase['paths'].values()):
                    budget = phase_window_budget(phase_file)
                    row['lowerWindowLimit'] = dict(budget, endpointByPath=states)
            destination = output/'selected-contract-width.json'
            if candidate_web is not None:
                # Bind the candidate-specific result without replacing the original selection.
                destination = output/('selected-contract-width-'+row['web']['sha256']+'.json')
            save(destination, row)
        results[coordinate] = row
    if coordinates == COORDINATES:
        with probe_lock(root):
            save(root/('selected-contract-widths'+suffix+'.json'), results)


def partial_hold_observations(phase_file, phase, probe, path, condition):
    """Inspect the portion of a short pulse in which both inputs are valid."""
    from m02_latch_preconditioned_hold import waveform
    row = phase['paths'][path]
    start, end = row['startSeconds'], row['reopeningSeconds']
    low, high = [condition['vssV'] + ratio*(condition['vddV']-condition['vssV']) for ratio in (.2,.8)]
    observations = {}
    for kind in ('capture','fault','writeOnly'):
        record = probe['paths'][path][kind]
        if row.get('refinedSampling',phase.get('refinedPath')==path):
            record = read(refined_folder(phase_file,row)/path/kind/'raw-capture.json')
        samples = [sample for sample in waveform(record['wave'],path) if start <= sample[0] < end]
        if not samples or any(g<high or (d>low if kind=='writeOnly' else d<high) for _,d,g,_ in samples):
            raise ValueError('Invalid input level during partial opaque observation: '+path+' '+kind)
        opposite = next((t for t,_,_,q in samples if q>=high),None)
        observations[kind] = dict(samples=len(samples),maxOutputVolts=max(q for _,_,_,q in samples),
                                  stayedLow=all(q<=low for _,_,_,q in samples),
                                  firstHighAfterStartSeconds=None if opposite is None else opposite-start,
                                  wave=record['wave'])
    return observations


def replay_selected_windows(release, web, coordinate, destination, setup_margin_ps=2000,
                            challenge_delay_ps=101, challenge_slew_ps=None):
    """Recheck retained two-path captures against the currently selected latch."""
    from m02_latch_preconditioned_hold import waveform
    root = release/'latch-reopen-delay-v1'/coordinate
    publication = root/'published-response.json'
    row = selected_inputs(web, publication, coordinate)
    scan = root/('preconditioned-hold'+scan_suffix(challenge_delay_ps,challenge_slew_ps,setup_margin_ps))
    scan_file = scan/f'scan-2400-margin{setup_margin_ps}.json'
    outcome = read(scan_file)
    selection_file = checked(outcome['selection'])
    selection = read(selection_file)
    if selection['reference']!=outcome['reference']:
        raise ValueError('Selected grid point belongs to another reference pulse')
    reference = checked(selection['reference'])
    first = checked(selection['result']) if 'result' in selection else reference
    widths = [(selection['testedPs'], first)]
    lower = outcome.get('lowerGridMeasurements')
    if lower is None and selection.get('verdict')=='passed at observation floor':
        # Older scans retained the next width in a sibling directory.
        width = selection['nextLowerPs']
        folder = scan/f'measured-next-grid-{width}ps'
        if folder.exists():
            widths.append((width,folder/'opaque-phase.json'))
        else:
            row['unverifiedNextLowerPs'] = width
    else:
        for index, trial in enumerate(lower or [],1):
            width = selection['testedPs']-index*selection['stepPs']
            phase = checked(trial['result'])
            if trial['widthPs']!=width or trial['endpointByPath']!={
                    key:endpoint_status(value) for key,value in read(phase)['paths'].items()}:
                raise ValueError('Lower grid receipt disagrees with measured pulse')
            widths.append((trial['widthPs'],phase))
    reference_phase = read(reference)
    anchor = reference_phase['probe']
    anchor_probe = load(anchor)
    if (reference_phase['publication'] != ref(publication) or anchor_probe['publication'] != ref(publication)
            or anchor_probe['widthPs'] != 2400 or anchor_probe.get('reopeningReference')
            or anchor_probe.get('setupMarginPs',0) != setup_margin_ps
            or anchor_probe.get('challengeDelayPs') != challenge_delay_ps or anchor_probe.get('challengeSlewPs') != challenge_slew_ps):
        raise ValueError('Reference pulse belongs to different measurement conditions')
    phase_window_budget(reference)
    if any(endpoint_status(path) != 'held' for path in reference_phase['paths'].values()):
        raise ValueError('Reference pulse did not establish a hold on both measurement paths')
    from sequential_bridge_contract import expected_metrics
    metric, = [m for m in expected_metrics(load(row['request'])['contract']).values() if m.get('identity')=='pulse_G_high']
    windows = {}
    for width,phase in widths:
        data = read(phase)
        probe = load(data['probe'])
        if (data['publication'] != ref(publication) or data['widthPs'] != width
                or (data['probe'] != anchor if phase == reference else probe.get('reopeningReference') != anchor)
                or probe['widthPs'] != width
                or probe.get('challengeDelayPs') != challenge_delay_ps or probe.get('challengeSlewPs') != challenge_slew_ps
                or probe.get('setupMarginPs',0) != setup_margin_ps
                or set(data['paths']) != {'direct', 'independent'}):
            raise ValueError('Archived pulse differs from the selected measurement conditions')
        window = phase_window_budget(phase)
        window['endpointByPath'] = {name: endpoint_status(path) for name, path in data['paths'].items()}
        for path, result in data['paths'].items():
            if challenge_slew_ps is not None:
                path_budget = window['paths'][path]
                measured = waveform(path_budget['wave'],path)
                path_budget.update(measured_stimulus(measured,path,metric,probe,challenge_slew_ps*1e-12))
            if result['status']=='insufficient observation time':
                window['paths'][path]['partialObservation'] = partial_hold_observations(
                    phase,data,probe,path,metric['condition'])
        windows[str(width)] = window
    if windows[str(selection['testedPs'])]['endpointByPath'] != selection.get('endpointByPath',
            {name:endpoint_status(path) for name,path in reference_phase['paths'].items()}):
        raise ValueError('Archived selection disagrees with the measured endpoints')
    result = dict(row, selection=ref(selection_file), windows=windows)
    if 'unobservableNextWidth' in outcome:
        from m02_latch_preconditioned_hold import unobservable_reopening
        exclusion = outcome['unobservableNextWidth']
        last_width, last_phase = widths[-1]
        if (exclusion['reference'] != ref(last_phase) or exclusion['targetWidthPs'] != last_width-selection['stepPs']
                or exclusion != unobservable_reopening(last_phase, exclusion['targetWidthPs'])):
            raise ValueError('Unobservable next width differs from the selected waveform')
        result['unobservableNextWidth'] = exclusion
    if destination is not None:
        save(destination,result)
    return result


def export_pulse_windows(release, web, coordinate, phase_file, output, replay_process=False):
    """Build the bridge's three state windows from the selected latch's physical capture."""
    import math
    from dff_producer import crossings
    from m02_latch_preconditioned_hold import phase_windows, waveform
    from sequential_bridge_contract import _duration_matches, _measurement, _phase_observations, _windows, digest, expected_metrics
    publication = release/'latch-reopen-delay-v1'/coordinate/'published-response.json'
    receipt = selected_inputs(web,publication,coordinate)
    phase = read(phase_file)
    probe = load(phase['probe'])
    if phase['publication'] != ref(publication) or probe['publication'] != phase['publication'] or phase['widthPs']!=probe['widthPs']:
        raise ValueError('Pulse measurement differs from the selected latch')
    budget = phase_window_budget(phase_file)
    metric, = [m for m in expected_metrics(load(receipt['request'])['contract']).values() if m.get('identity')=='pulse_G_high']
    condition,policy = metric['condition'],metric['windowPolicy']
    duration = policy['minimumDurationSeconds']
    supply = condition['vddV']-condition['vssV']
    low,mid = (condition['vssV']+ratio*supply for ratio in (.2,.5))
    requirement, = metric['observationPhases']
    paths = {}
    for path,row in phase['paths'].items():
        state = endpoint_status(row)
        if state=='inconclusive':
            window = budget['paths'][path]
            paths[path] = dict(endpoint=state, observationStatus=row['status'],
                               issues=endpoint_issues(row), waveform=window['wave'],
                               requiredObservationSeconds=duration,
                               availableSampledSeconds=window['availableSampledSeconds'])
            continue
        record = probe['paths'][path]['capture']
        if row.get('refinedSampling',phase.get('refinedPath')==path):
            record = read(refined_folder(phase_file,row)/path/'capture/raw-capture.json')
        if record['wave']!=budget['paths'][path]['wave']:
            raise ValueError('Pulse window source differs from verified waveform')
        rows = waveform(record['wave'],path)
        measured_stimulus(rows,path,metric,probe,challenge_slew_seconds(publication,path,probe))
        prefix = 'VIN_G ' if path=='direct' else 'VGATE_N '
        line, = [v for v in checked(record['deck']).read_text().splitlines() if v.startswith(prefix)]
        values = list(map(float,line.split('PWL(')[1].rstrip(')').split()))
        close = (values[-10]+values[-8])/2
        reopen = (values[-6]+values[-4])/2
        width = phase['widthPs']/1_000_000_000_000
        if (not _duration_matches(close,reopen,width) or
                any(abs(crossings(rows,2,mid,rising)[-1]-t)>1e-12 for rising,t in ((True,close),(False,reopen)))):
            raise ValueError('Pulse duration differs from deck or waveform')
        edge = crossings(rows,2,low,True)[-1]
        ends = dict(before=next(r[0] for r in reversed(rows) if r[0]<edge),after=rows[-1][0])
        trial = dict(coordinateSeconds=width,sweepPulse=dict(startSeconds=close,endSeconds=reopen),
                     phaseWindows={requirement['id']:phase_windows(rows,row['startSeconds'],row['endSeconds'],requirement['state'],policy)})
        for side,end in ends.items():
            trial[side+'Windows'] = phase_windows(rows,math.nextafter(end-duration,-math.inf),end,metric[side],policy)
        before = _windows(trial['beforeWindows'],metric['before'],condition,policy)
        after = _windows(trial['afterWindows'],metric['after'],condition,policy)
        held = _phase_observations(trial,metric)
        if not before or (after and held)!=(state=='held'):
            raise ValueError('Bridge state windows disagree with the measured endpoint: '+path)
        checked(record['log'])
        paths[path] = dict(endpoint=state,deck=record['deck'],waveform=record['wave'],simulatorLog=record['log'],**trial)
        deck = checked(record['deck'])
        process_file = deck.parent/'capture-process.json'
        request = load(load(load(read(publication)['response'])['shortSource'])['request'])
        if replay_process and not process_file.is_file():
            from m02_latch_narrow_response import execute_capture
            folder = output.parent/(output.stem+'-captures')/path
            with probe_lock(folder):
                copied = folder/'bench.sp'
                if copied.exists() and copied.read_bytes()!=deck.read_bytes():
                    raise ValueError('Replay deck belongs to another pulse')
                process_file = folder/'capture-process.json'
                if not process_file.exists():
                    copied.write_bytes(deck.read_bytes())
                    execute_capture(request,copied)
        if process_file.is_file():
            process = read(process_file)
            for key,name,original in [('deck','bench.sp',record['deck']),('waveform','sample.dat',record['wave']),
                                      ('log','simulator.log',None)]:
                artifact = checked(process[key])
                if artifact != process_file.parent/name or (original and process[key]['sha256']!=original['sha256']):
                    raise ValueError('Native capture differs from the measured pulse: '+key)
            if (process['simulator']!=request['bindings']['simulator'] or process['startup']!=request['ngspiceStartup']
                    or metric['bracketPolicy']['constraintAcceptanceCriterion']!={'kind':'state_only'}):
                raise ValueError('Unexpected simulator or pulse acceptance criterion')
            checked(process['simulator'])
            checked(process['startup'])
            accepted = state=='held'
            trial.update(deck=process['deck'],waveform=process['waveform'],rawMeasurement=process['log'],
                         measurementContextSha256=digest(metric),origin='measured',method='transient_measurement',
                         passed=accepted,failureReason=None if accepted else 'output_state_window',
                         nativeProcess=ref(process_file),**{k:process[k] for k in ('runId','simulatorExitCode','timedOut')})
            post = _measurement(trial,metric,set(),metric['before'],metric['after'],True)
            held = _phase_observations(trial,metric)
            if (post and held)!=accepted:
                raise ValueError('Native measurement contradicts endpoint classification')
            paths[path].update(trial,simulatorLog=process['log'])

    save(output,dict(receipt,phase=ref(phase_file),measurementContextSha256=digest(metric),paths=paths,
                     qualifiedMinimumHighPulseSeconds=None))


def shortest_observable_width(reference_ps, minimum_seconds, available_seconds):
    """Select a shorter integer pulse with positive observation time to spare on every path."""
    from math import floor
    limiting_seconds = min(available_seconds)
    # One attosecond absorbs rounding when the calculated width is an integer.
    width = max(1, floor(reference_ps + (minimum_seconds - limiting_seconds + 1e-18) * 1e12) + 1)
    if width >= reference_ps:
        raise ValueError('No shorter whole-picosecond pulse has observation time to spare on both paths')
    return width


def retimed_input_window(row, width_ps, delay_ps, slew_ps, hold_limit):
    """Predict available continuous time for the linear input edges emitted by prepared_deck."""
    if min(width_ps, delay_ps, slew_ps) <= 0:
        raise ValueError('Pulse width, challenge delay and slew must be positive')
    delay, slew = delay_ps * 1e-12, slew_ps * 1e-12
    if delay < hold_limit:
        raise ValueError('Challenge delay violates the published hold constraint')
    separation = delay - (row['gateSlewSeconds'] + slew) / 2
    if separation <= 1e-18:
        raise ValueError('Data challenge overlaps the gate transition')
    # The falling gate crosses 80% half a reopening slew before its midpoint.
    # Data crosses 80% half a rising slew after its midpoint.
    available = width_ps * 1e-12 - row['reopeningSlewSeconds'] / 2 - delay - slew / 2
    return dict(maximumObservationSeconds=max(0., available),
                gateToChallengeSeparationSeconds=separation)


def diagnose_window_limit(release, web, coordinate, output, setup_margin_ps, challenge_delay_ps=101, challenge_slew_ps=None):
    """Measure the available opaque interval assuming the earliest non-overlapping data edge."""
    from dff_producer import crossings
    from m02_latch_preconditioned_hold import waveform
    from sequential_bridge_contract import expected_metrics
    selected = replay_selected_windows(release,web,coordinate,None,setup_margin_ps,challenge_delay_ps,challenge_slew_ps)
    request = load(selected['request'])
    metric, = [m for m in expected_metrics(request['contract']).values() if m.get('identity')=='pulse_G_high']
    condition = metric['condition']
    supply = condition['vddV']-condition['vssV']
    low, high = [condition['vssV']+ratio*supply for ratio in (.2,.8)]
    for window in selected['windows'].values():
        for path,row in window['paths'].items():
            samples = waveform(row['wave'],path)
            gate_closed = crossings(samples,2,high,True)[-1]
            gate_reopens = crossings(samples,2,high,False)[-1]
            data_low, = crossings(samples,1,low,True)
            data_high, = crossings(samples,1,high,True)
            if not gate_closed < data_low < data_high < gate_reopens:
                raise ValueError('Expected separate gate and challenge transitions before reopening')
            # Data at 20% must be strictly later than gate closure at 80%.
            # This bound already assumes zero sampling delay and ignores any additional hold constraint.
            row['challengeSeparationSeconds'] = data_low-gate_closed
            row['dataRise20To80Seconds'] = data_high-data_low
            row['exclusiveWindowUpperBoundSeconds'] = gate_reopens-gate_closed-(data_high-data_low)
    if output is not None:
        save(output,selected)
    return selected


def diagnose_delivered_windows(release, output, setup_margin_ps, *, probe_floor=False):
    import fcntl
    from m02_selected_dff_state_campaign import publish
    snapshot = ref(release/'delivered-web-qualifications.json')
    entries = load(snapshot)
    if set(entries)!=set(COORDINATES):
        raise ValueError('Expected four delivered latch candidates')
    rows = {}
    for coordinate in COORDINATES:
        entry = entries[coordinate]
        web = checked(dict(path=str(release/entry['path']),sha256=entry['sha256']))
        if probe_floor:
            scan = release/'latch-reopen-delay-v1'/coordinate/'preconditioned-hold-challenge-101ps'
            if setup_margin_ps != 2000:
                scan = scan.with_name(scan.name+f'-setup-{setup_margin_ps}ps')
            plan = probe_sampled_floor(release,web,coordinate,scan,setup_margin_ps)
            measured = load(load(plan)['verifiedProbe'])
            window = measured['measurement']
            row = dict(candidate=measured['candidate'],plan=plan,widthPs=window['widthPs'],
                       paths={name:data['endpoint'] for name,data in window['paths'].items()},
                       qualifiedMinimumHighPulseSeconds=measured['qualifiedMinimumHighPulseSeconds'])
        else:
            row = diagnose_window_limit(release,web,coordinate,None,setup_margin_ps)
        if row['candidate']!=entry['candidate']:
            raise ValueError('Latch candidate differs from delivered selection at '+coordinate)
        rows[coordinate] = row
    with (release/'web-selected-event-power-v1/family-readback.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_SH)
        checked(snapshot)
        publish(output,dict(selection=snapshot,setupMarginPs=setup_margin_ps,coordinates=rows))


def probe_sampled_floor(release, web, coordinate, output, margin, challenge_delay_ps=101, challenge_slew_ps=None):
    """Probe the first interior integer width predicted observable on both paths."""
    from math import floor
    from m02_latch_preconditioned_hold import run, compare_reopening, scan_phase
    selected = replay_selected_windows(release, web, coordinate, None, margin, challenge_delay_ps, challenge_slew_ps)
    windows = sorted(selected['windows'].values(), key=lambda window: window['widthPs'])
    for short, wide in zip(windows, windows[1:]):
        if (set(short['endpointByPath'].values()) == {'inconclusive'}
                and set(wide['endpointByPath'].values()) == {'held'}):
            break
    else:
        raise ValueError('No adjacent inconclusive and held widths in the selected scan')
    sampled = min(row['availableSampledSeconds'] for row in wide['paths'].values())
    observation_floor = wide['widthPs'] + (wide['minimumDurationSeconds'] - sampled) * 1e12
    # The complete window must end strictly before the reopening edge.
    width = max(short['widthPs'] + 1, floor(observation_floor + 1e-6) + 1)
    if width >= wide['widthPs']:
        raise ValueError('No interior integer width predicted observable on both paths')
    phase = load(wide['phase'])
    publication = checked(phase['publication'])
    wide_probe = load(phase['probe'])
    anchor = checked(wide_probe.get('reopeningReference') or phase['probe'])
    output = output / f'interior-{width}ps'
    with probe_lock(output):
        probe = output / 'verification.json'
        phase_file = output / 'opaque-phase.json'
        if probe.exists():
            previous = read(probe)
            if previous['widthPs'] != width or previous['reopeningReference'] != ref(anchor):
                raise ValueError('Existing diagnostic belongs to another stimulus')
        else:
            run(publication, output, width, False, margin, anchor)
        compare_reopening(anchor, probe, output / 'reopening-comparison.json')
        phase_file = scan_phase(publication, probe, phase_file)
        verify_challenge_probe(release, web, coordinate, phase_file)
        save(output / 'sampled-floor-plan.json', dict(short=short['phase'], wide=wide['phase'],
             predictedWidthPs=width, verifiedProbe=ref(phase_file.parent / 'selected-challenge-probe.json')))
        return ref(output/'sampled-floor-plan.json')


def challenge_slew_seconds(publication, path, probe):
    if 'challengeSlewPs' in probe:
        return probe['challengeSlewPs'] * 1e-12
    source = load(read(publication)['response'])['paths'][path]['short'][0]
    name = 'VIN_D ' if path == 'direct' else 'VD '
    line, = [s for s in checked(source['deck']).read_text().splitlines() if s.startswith(name)]
    points = list(map(float, line.split('PWL(')[1].rstrip(')').split()))
    if points[1::2] != [0, 0, 1.8, 1.8]:
        raise ValueError('Expected one rising transition in the published data stimulus')
    return 0.6 * (points[4] - points[2])


def measured_stimulus(wave, path, metric, probe, data_slew):
    from dff_producer import crossings
    condition = metric['condition']
    low, high = [condition['vssV'] + r*(condition['vddV']-condition['vssV']) for r in (.2,.8)]
    midpoint = (condition['vddV']+condition['vssV'])/2
    # A low write must precede the high challenge at the setup used by this probe.
    for threshold in (low, midpoint, high):
        falling = crossings(wave,1,threshold,False)
        rising = crossings(wave,1,threshold,True)
        if len(falling)!=1 or len(rising)!=1 or falling[0]>=rising[0]:
            raise ValueError('Expected a single low write followed by one high challenge: '+path)
    row = {}
    for channel,field,expected in [(1,'challengeSlewSeconds',data_slew),
                                   (2,'gateSlewSeconds',metric['coordinates'][0])]:
        row[field] = crossings(wave,channel,high,True)[-1]-crossings(wave,channel,low,True)[-1]
        if abs(row[field]-expected)>1e-12:
            raise ValueError('Measured slew differs from the specified stimulus: '+path+' '+field)
    gate_open_slew = crossings(wave,2,low,False)[-1]-crossings(wave,2,high,False)[-1]
    if abs(gate_open_slew-metric['coordinates'][0])>1e-12:
        raise ValueError('Measured reopening slew differs from the selected contract: '+path)
    # Even an instantaneous data challenge after closure cannot outlast gate-high time.
    high_start = crossings(wave,2,high,True)[-1]
    high_end = crossings(wave,2,high,False)[-1]
    gate_midpoint = crossings(wave,2,midpoint,True)[-1]
    write_midpoint, = crossings(wave,1,midpoint,False)
    if abs(gate_midpoint-write_midpoint-probe['setupSeconds'])>1e-12:
        raise ValueError('Measured write setup differs from the selected latch probe: '+path)
    data_midpoint, = crossings(wave,1,midpoint,True)
    data_start, = crossings(wave,1,low,True)
    row['challengeDelaySeconds'] = data_midpoint-gate_midpoint
    row['gateToChallengeSeparationSeconds'] = data_start-high_start
    if ('challengeDelayPs' in probe and abs(probe['holdSeconds']-probe['challengeDelayPs']*1e-12)>1e-15):
        raise ValueError('Declared challenge delay differs from the probe hold time')
    if abs(row['challengeDelaySeconds']-probe['holdSeconds'])>1e-12:
        raise ValueError('Measured challenge delay differs from the probe: '+path)
    if row['gateToChallengeSeparationSeconds']<=0:
        raise ValueError('Measured challenge overlaps gate closure: '+path)
    gate_width = crossings(wave,2,midpoint,False)[-1]-gate_midpoint
    if abs(gate_width-probe['widthPs']*1e-12)>1e-12:
        raise ValueError('Measured gate width differs from the fixed probe: '+path)
    row['gateHighSeconds'] = high_end-high_start
    row['reopeningSlewSeconds'] = gate_open_slew
    row['gateWidthSeconds'] = gate_width
    return row


def verify_challenge_probe(release, web, coordinate, phase_file, *, persist=True):
    from m02_latch_preconditioned_hold import compare_reopening, waveform
    from sequential_bridge_contract import expected_metrics
    pub = release/'latch-reopen-delay-v1'/coordinate/'published-response.json'
    receipt = selected_inputs(web,pub,coordinate)
    phase = read(phase_file)
    if phase['publication'] != ref(pub):
        raise ValueError('Diagnostic probe belongs to another selected latch')
    probe_file = checked(phase['probe'])
    probe = read(probe_file)
    budget = phase_window_budget(phase_file)
    if probe.get('reopeningReference'):
        from tempfile import TemporaryDirectory
        anchor = checked(probe['reopeningReference'])
        stored_comparison = probe_file.parent/'reopening-comparison.json'
        with TemporaryDirectory() as scratch:
            comparison = Path(scratch)/'comparison.json'
            compare_reopening(anchor,probe_file,comparison)
            if read(comparison) != read(stored_comparison):
                raise ValueError('Reopening comparison differs from the measured decks')
        receipt['reopeningComparison'] = ref(stored_comparison)
    metric, = [m for m in expected_metrics(load(receipt['request'])['contract']).values()
               if m.get('identity')=='pulse_G_high']
    forecast = {}
    for path,row in budget['paths'].items():
        wave = waveform(row['wave'],path)
        data_slew = challenge_slew_seconds(pub,path,probe)
        row.update(measured_stimulus(wave,path,metric,probe,data_slew))
        gate_width = row['gateWidthSeconds']
        row['exclusivePulseFloorAtMeasuredGateSlewSeconds'] = budget['minimumDurationSeconds']+gate_width-row['gateHighSeconds']
        # With the close and challenge fixed, shortening the pulse moves the
        # reopening threshold earlier by exactly the same time in the PWL bench.
        row['fixedStimulusPulseFloorSeconds'] = gate_width - row['continuousSlackSeconds']
        # For an unchanged closing edge and data challenge, the next shorter
        # reopening shifts both gate crossings by one contract grid step.
        step = metric['bracketPolicy']['resolutionSeconds']
        if gate_width > step:
            simultaneous = max(0., row['simultaneousHighSeconds'] - step)
            # Any non-overlapping data challenge must fit entirely inside gate-high.
            # Advancing only the next reopening removes one step from that interval.
            gate_high_limit = max(0., row['gateHighSeconds'] - step)
            forecast[path] = dict(
                maximumWindowAtAnyChallengeSeconds=gate_high_limit,
                insufficientEvenWithInstantaneousChallenge=(
                    gate_high_limit < budget['minimumDurationSeconds'] - 1e-18),
                widthPs=phase['widthPs'] - step*1e12,
                simultaneousHighSeconds=simultaneous,
                continuousSlackSeconds=simultaneous - budget['minimumDurationSeconds'])

        if row['continuousSlackSeconds'] <= 0:
            row['windowLimit'] = 'input waveforms leave insufficient time even before sampling'
        elif row['availableSampledSeconds'] <= budget['minimumDurationSeconds']:
            row['windowLimit'] = 'sample placement leaves insufficient time'
        row['endpoint'] = endpoint_status(phase['paths'][path])
    result = dict(receipt, measurement=budget, qualifiedMinimumHighPulseSeconds=None)
    if not persist:
        return dict(result, condition=metric["condition"], gridCoordinates=metric["coordinates"], nextGridPrediction=forecast)
    selected_probe = phase_file.parent/'selected-challenge-probe.json'
    save(selected_probe,result)
    save(phase_file.parent/'next-grid-window-prediction.json',dict(probe=ref(selected_probe), paths=forecast))


def audit_archived_endpoints(release, output):
    """Recompute recorded pulse endpoints for the four currently selected latch publications."""
    coordinates = {}
    by_publication = {}
    for coordinate in COORDINATES:
        pub = release/'latch-reopen-delay-v1'/coordinate/'published-response.json'
        selected = selected_inputs(selected_web(release,coordinate), pub, coordinate)
        by_publication[pub] = coordinate
        coordinates[coordinate] = dict(candidate=selected['candidate'], web=selected['web'],
                                       publication=ref(pub), probes=[])
    unselected = []
    for file in sorted(release.rglob('opaque-phase.json')):
        phase = read(file)
        coordinate = by_publication.get(Path(phase['publication']['path']))
        if coordinate is None:
            unselected.append(ref(file))
            continue
        receipt = coordinates[coordinate]
        if phase['publication'] != receipt['publication'] or load(phase['probe'])['widthPs'] != phase['widthPs']:
            raise ValueError('Archived pulse differs from the selected publication or width: '+str(file))
        budget = phase_window_budget(file)
        paths = {}
        for path in ('direct','independent'):
            paths[path] = dict(endpoint=endpoint_status(phase['paths'][path]),
                               availableSampledSeconds=budget['paths'][path]['availableSampledSeconds'],
                               waveform=budget['paths'][path]['wave'])
            row = phase['paths'][path]
            if paths[path]['endpoint'] == 'inconclusive':
                paths[path]['issues'] = endpoint_issues(row)
                if row['status'] == 'insufficient observation time':
                    slack = budget['paths'][path]['continuousSlackSeconds']
                    paths[path]['continuousSlackSeconds'] = slack
                    paths[path]['windowLimit'] = 'stimulus' if slack <= 0 else 'sampling'
                    paths[path]['refinedSampling'] = row.get('refinedSampling', phase.get('refinedPath') == path)
        receipt['probes'].append(dict(phase=ref(file), probe=phase['probe'], refinedPath=phase.get('refinedPath'),
                                      widthPs=phase['widthPs'],
                                      minimumDurationSeconds=budget['minimumDurationSeconds'], paths=paths))
    for coordinate in coordinates.values():
        coordinate['observations'] = summarize_archived_probes(coordinate['probes'])
        coordinate['samplingRetries'] = pending_sampling_retries(coordinate['probes'])
    save(output,dict(coordinates=coordinates, unselectedPhases=unselected))


def pending_sampling_retries(probes):
    """Select distinct archived stimuli where finer sampling can resolve both paths."""
    grouped = {}
    for row in probes:
        grouped.setdefault(row['probe']['sha256'], []).append(row)
    pending = []
    for measurements in grouped.values():
        eligible = []
        for row in measurements:
            unresolved = [v for v in row['paths'].values() if v['endpoint'] == 'inconclusive']
            if not unresolved or row['refinedPath'] == 'quarter-window':
                break
            if all(v.get('windowLimit') == 'sampling' and
                   v.get('issues') == ['insufficient observation time'] for v in unresolved):
                eligible.append(row)
        else:
            if eligible:
                best = max(eligible, key=lambda r: min(v['availableSampledSeconds'] for v in r['paths'].values()))
                pending.append(dict(probe=best['probe'], phase=best['phase'], widthPs=best['widthPs']))
    return pending


def summarize_archived_probes(probes):
    """Report observed endpoints across stimuli without pairing unrelated trials."""
    held_widths = []
    failures = []
    inconclusive = 0
    for probe in probes:
        paths = probe['paths']
        states = {side: paths[side]['endpoint'] for side in ('direct', 'independent')}
        if all(state == 'held' for state in states.values()):
            held_widths.append(probe['widthPs'])
        if 'inconclusive' in states.values():
            inconclusive += 1
        for side, state in states.items():
            if state in ('failed to hold', 'failed post-state'):
                failures.append(dict(widthPs=probe['widthPs'], path=side, endpoint=state,
                                     phase=probe['phase']))
    return dict(phaseCount=len(probes), bothPathsHeldCount=len(held_widths),
                shortestBothPathsHeldPs=min(held_widths, default=None),
                phasesWithInconclusivePath=inconclusive, observedFailureEndpoints=failures)


def publish_latch_windows(selected, row, settings):
    """Attach replayed windows to the exact checked candidate in private storage."""
    from m02_selected_dff_state_campaign import publish
    directory = checked(selected['verification']).parent
    candidate = selected['candidate']
    plan = checked(selected['plan'])
    latch = load(selected['latchReadback'])
    if (directory.parent.name != 'qualification' or directory.parent.parent.name != candidate
            or plan.parent != directory.parent.parent/'plans' or row['candidate'] != candidate
            or latch['plan'] != selected['plan'] or latch['selectedLiberty'] != read(plan)['branches']['treatment']['liberty']):
        raise ValueError('Pulse diagnostics differ from selected qualification')
    windows = []
    for width, result in sorted(row['widths'].items()):
        paths = {name:dict(endpoint=p['endpoint'], availablePs=p['availableSampledSeconds']*1e12)
                 for name,p in result['paths'].items()}
        stimulus = {key:settings[width][key] for key in ('challengeDelayPs','challengeSlewPs')
                    if settings[width].get(key) is not None}
        windows.append(dict(widthPs=width, requiredPs=settings[width]['minimumDurationSeconds']*1e12,
                            phaseSha256=result['phase']['sha256'], **stimulus, **paths))
    record = dict(candidate=candidate, check=directory.name, planSha256=selected['plan']['sha256'],
                  master=latch['master'], windows=windows)
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=directory) as scratch:
        staged=Path(scratch)/'windows.json'
        publish(staged,record)
        digest=ref(staged)['sha256']
        destination=directory/'selected-latch-snapshots'/(digest+'.json')
        destination.parent.mkdir(exist_ok=True)
        staged.replace(destination)
        publish(directory/'selected-latch-progress.json',dict(sha256=digest))


def compare_delivered_probes(release, index, output, *, require_common_stimulus=False, publish_web=False):
    """Replay a common set of pulse widths from archived phases for the four web candidates."""
    import fcntl
    from m02_selected_dff_state_campaign import publish
    snapshot = ref(release/'delivered-web-qualifications.json')
    entries = load(snapshot)
    source = ref(index)
    phases = load(source)
    if set(phases) != set(COORDINATES) or set(entries) != set(COORDINATES):
        raise ValueError('A comparison requires exactly four delivered coordinates')
    common = None
    rows = {}
    for coordinate in COORDINATES:
        entry = entries[coordinate]
        web = checked(dict(path=str(release/entry['path']), sha256=entry['sha256']))
        widths = {}
        settings = {}
        anchor = None
        for relative in phases[coordinate]:
            phase = (release/relative).resolve()
            receipt = verify_challenge_probe(release, web, coordinate, phase, persist=False)
            data = read(phase)
            probe = load(data['probe'])
            measurement = receipt['measurement']
            width = data['widthPs']
            if width in widths or set(measurement['paths']) != {'direct','independent'}:
                raise ValueError('Duplicate width or incomplete measurement at '+coordinate)
            if receipt['candidate'] != entry['candidate']:
                raise ValueError('Probe candidate differs from the delivered selection')
            settings[width] = dict(condition=receipt['condition'], gridCoordinates=receipt['gridCoordinates'],
                                   challengeDelayPs=probe.get('challengeDelayPs'), challengeSlewPs=probe.get('challengeSlewPs'),
                                   setupMarginPs=probe.get('setupMarginPs'), minimumDurationSeconds=measurement['minimumDurationSeconds'])
            stimulus = probe.get('reopeningReference') or data['probe']
            if require_common_stimulus and anchor is not None and (anchor != stimulus or settings[width] != next(iter(settings.values()))):
                raise ValueError('Pulse widths must share the same stimulus and reopening reference at '+coordinate)
            anchor = stimulus
            widths[width] = dict(phase=ref(phase), nextGridPrediction=receipt['nextGridPrediction'], paths={
                name:dict(endpoint=row['endpoint'], availableSampledSeconds=row['availableSampledSeconds'],
                          continuousSlackSeconds=row['continuousSlackSeconds'],
                          fixedStimulusPulseFloorSeconds=row['fixedStimulusPulseFloorSeconds'])
                for name,row in measurement['paths'].items()})
        if not widths or (common is not None and common != settings):
            raise ValueError('Pulse widths or test conditions differ across coordinates')
        common = settings
        rows[coordinate] = dict(candidate=entry['candidate'], widths=widths)
    with (release/'web-selected-event-power-v1/family-readback.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if publish_web else fcntl.LOCK_SH)
        checked(snapshot)
        checked(source)
        publish(output, dict(selection=snapshot, index=source, settingsByWidth=common, coordinates=rows))
        if publish_web:
            for coordinate,row in rows.items():
                entry=entries[coordinate]
                selected=load(dict(path=str(release/entry['path']),sha256=entry['sha256']))
                publish_latch_windows(selected,row,common)


def compare_challenges(release, index, output):
    """Compare two data challenges at one gate width for the delivered latches."""
    from m02_selected_dff_state_campaign import publish
    selection = ref(release/'delivered-web-qualifications.json')
    source = ref(index)
    phases = load(source)
    if set(phases) != set(COORDINATES):
        raise ValueError('Challenge comparison requires all four coordinates')
    common = None
    selection_rows = load(selection)
    rows = {}
    for coordinate in COORDINATES:
        entry = selection_rows[coordinate]
        web = checked(dict(path=str(release/entry['path']),sha256=entry['sha256']))
        trials = []
        stimuli = []
        controls = None
        for relative in phases[coordinate]:
            path = (release/relative).resolve(strict=True)
            phase = read(path)
            probe = load(phase['probe'])
            replay = verify_challenge_probe(release,web,coordinate,path,persist=False)
            if replay['candidate'] != entry['candidate']:
                raise ValueError('Probe candidate differs from the delivered selection')
            measurement = replay['measurement']
            fixed = dict(widthPs=phase['widthPs'], setupSeconds=probe['setupSeconds'], condition=replay['condition'],
                         grid=replay['gridCoordinates'], minimumDurationSeconds=measurement['minimumDurationSeconds'])
            if controls is not None and fixed != controls:
                raise ValueError('Pulse width or fixed measurement conditions differ at '+coordinate)
            controls = fixed
            stimulus = (probe['challengeDelayPs'],probe['challengeSlewPs'])
            if stimulus in stimuli:
                raise ValueError('Repeated data challenge at '+coordinate)
            stimuli.append(stimulus)
            trials.append(dict(delayPs=stimulus[0],slewPs=stimulus[1],phase=ref(path),
                               paths={side:{k:v[k] for k in ('wave','endpoint','availableSampledSeconds','continuousSlackSeconds')}
                                      for side,v in measurement['paths'].items()}))
        if len(stimuli) != 2:
            raise ValueError('Expected two distinct challenge settings at '+coordinate)
        family = (controls['widthPs'],controls['grid'],controls['condition'],controls['minimumDurationSeconds'],sorted(stimuli))
        if common is not None and common != family:
            raise ValueError('Challenge settings differ across coordinates')
        common = family
        rows[coordinate] = dict(candidate=entry['candidate'],controls=controls,trials=trials)
    checked(selection)
    checked(source)
    publish(output,dict(selection=selection,index=source,coordinates=rows))


def measure_reopening(publication, anchor, width, out):
    from m02_latch_preconditioned_hold import run, compare_reopening, scan_phase
    original = checked(anchor)
    probe = read(original)
    if (probe['publication']!=ref(publication) or probe.get('reopeningReference')
            or probe.get('writeState','low')!='low' or not 0<width<probe['widthPs']):
        raise ValueError('Expected a shorter pulse from a fixed low-write reference')
    with probe_lock(out):
        measured = out/'verification.json'
        if measured.exists():
            data = read(measured)
            if (data['publication']!=probe['publication'] or data['widthPs']!=width
                    or data.get('reopeningReference')!=anchor):
                raise ValueError('Existing probe differs from the selected reference or width')
        else:
            run(publication,out,width,False,probe.get('setupMarginPs',0),original,
                probe.get('challengeDelayPs'),probe.get('challengeSlewPs'))
        compare_reopening(original,measured,out/'reopening-comparison.json')
        return scan_phase(publication,measured,out/'opaque-phase.json')


def probe_common_interior(release, index, directory):
    """Measure one common interior pulse under the archived stimulus of each selected latch."""
    import math
    from tempfile import TemporaryDirectory
    from m02_latch_preconditioned_hold import scan_phase
    from m02_selected_dff_state_campaign import publish
    directory.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=directory) as scratch:
        family = Path(scratch)/'family.json'
        compare_delivered_probes(release,index,family,require_common_stimulus=True)
        source = read(family)
    widths = sorted(map(int,source['settingsByWidth']))
    if len(widths)!=2:
        raise ValueError('Expected a short and a long archived pulse')
    short,wide=map(str,widths)
    duration=source['settingsByWidth'][wide]['minimumDurationSeconds']
    available={}
    for coordinate,row in source['coordinates'].items():
        low,high=(row['widths'][w]['paths'] for w in (short,wide))
        if any(p['endpoint']!='inconclusive' or p['availableSampledSeconds']>=duration for p in low.values()) or any(
                p['endpoint']!='held' or p['availableSampledSeconds']<duration for p in high.values()):
            raise ValueError('Expected insufficient short windows and a complete held long pulse')
        available[coordinate]={path:p['availableSampledSeconds'] for path,p in high.items()}
    shortest=min(seconds for paths in available.values() for seconds in paths.values())
    width=max(widths[0]+1,math.floor(widths[1]+(duration-shortest)*1e12+1e-6)+1)
    if width>=widths[1]:
        raise ValueError('No common interior integer width predicted observable')
    publish(directory/'width-selection.json',dict(selection=source['selection'],index=source['index'],
            shortPs=widths[0],widePs=widths[1],availableAtWideSeconds=available,
            minimumObservationSeconds=duration,selectedInteriorPs=width))
    updated=load(source['index'])
    for coordinate,row in source['coordinates'].items():
        phase=load(row['widths'][wide]['phase'])
        probe=load(phase['probe'])
        anchor=probe.get('reopeningReference') or phase['probe']
        # Single-coordinate scans may already have measured this exact stimulus.
        archived=checked(row['widths'][wide]['phase']).parent.parent/f'interior-{width}ps'/'opaque-phase.json'
        if archived.is_file():
            prior_phase=read(archived)
            prior_probe=load(prior_phase['probe'])
            if (prior_phase['publication']==phase['publication'] and prior_probe.get('reopeningReference')==anchor
                    and prior_phase['widthPs']==width and prior_probe['widthPs']==width):
                reused=scan_phase(checked(phase['publication']),checked(prior_phase['probe']),archived)
                updated[coordinate].append(str(reused.relative_to(release)))
                continue
        out=directory/coordinate/anchor['sha256']/f'{width}ps'
        phase_file=measure_reopening(checked(phase['publication']),anchor,width,out)
        updated[coordinate].append(str(phase_file.resolve().relative_to(release)))
    checked(source['index'])
    checked(source['selection'])
    new_index=directory/'interior-family-index.json'
    publish(new_index,updated)
    compare_delivered_probes(release,new_index,directory/'interior-family-readback.json',require_common_stimulus=True,publish_web=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('--challenge-delay-ps', type=int, help='Fixed delay from closure to the data challenge, in ps')
    parser.add_argument('--challenge-slew-ps', type=int, help='20–80 percent rise time of the opposing data edge, in ps')
    parser.add_argument('--coordinate', choices=COORDINATES, help='Measure one selected latch and save its individual receipt')
    parser.add_argument('--setup-margin-ps', type=int, default=2000,
                        help='Advance data relative to its measured setup boundary, in ps')
    parser.add_argument('--candidate-web',type=Path,help='Exact web qualification for a single-coordinate scan or diagnosis')
    replay_mode = parser.add_mutually_exclusive_group()
    replay_mode.add_argument('--audit-archived-endpoints',type=Path,metavar='OUTPUT',
                             help='Read back archived held, failed and inconclusive endpoints for the four selected candidates')
    replay_mode.add_argument('--measure-reopening',nargs=3,metavar=('REFERENCE_PHASE','WIDTH_PS_OR_AUTO','DIRECTORY'),
                             help='Measure or resume a shorter pulse and export its state windows. Use auto for the shortest integer ps that leaves positive observation time to spare on both paths.')
    replay_mode.add_argument('--probe-sampled-floor', type=Path, metavar='DIRECTORY',
                             help='Probe one selected latch, or reuse the four delivered scans and write sampled-floor-family.json to DIRECTORY')
    replay_mode.add_argument('--read-windows',type=Path,metavar='OUTPUT',help='Read the selected hold windows and short-pulse controls from existing waveforms')
    replay_mode.add_argument('--diagnose-window-limit',type=Path,metavar='OUTPUT',help='Recompute the earliest-challenge bound from retained waveforms for one coordinate or the four delivered candidates')
    replay_mode.add_argument('--verify-challenge-probe',type=Path,metavar='PHASE',help='Replay a fixed diagnostic probe against the selected web latch')
    replay_mode.add_argument('--export-pulse-windows',type=Path,nargs=2,metavar=('PHASE','OUTPUT'),
                             help='Export verified before, opaque and after windows for one measured pulse')
    replay_mode.add_argument('--compare-archived-probes', type=Path, nargs=2, metavar=('INDEX','OUTPUT'),
                             help='Compare matched archived pulse widths for all four delivered candidates')
    replay_mode.add_argument('--compare-challenges',type=Path,nargs=2,metavar=('INDEX','OUTPUT'),
                             help='Compare two data challenges at one fixed gate width for all four selected candidates')
    replay_mode.add_argument('--probe-common-interior',type=Path,nargs=2,metavar=('INDEX','DIRECTORY'),
                             help='Measure one common interior width for all four indexed latch candidates')
    parser.add_argument('--replay-missing-process',action='store_true',
                        help='Reacquire a classifiable archived pulse lacking native process metadata')
    parser.add_argument('--preflight',action='store_true',
                        help='With --measure-reopening, predict whether both input waveforms leave enough observation time without starting a simulation')
    parser.add_argument('--publish-windows', action='store_true',
                        help='Publish the verified family comparison to the selected web qualifications')
    args = parser.parse_args()
    if args.publish_windows and not args.compare_archived_probes:
        parser.error('--publish-windows requires --compare-archived-probes')
    if args.preflight and not args.measure_reopening:
        parser.error('--preflight requires --measure-reopening')
    if args.audit_archived_endpoints:
        if (args.coordinate or args.candidate_web or args.replay_missing_process or args.challenge_delay_ps is not None
                or args.challenge_slew_ps is not None or args.setup_margin_ps!=2000):
            parser.error('Endpoint audit reads all four selected candidates at their recorded conditions')
        audit_archived_endpoints(args.release.resolve(),args.audit_archived_endpoints)
        parser.exit()
    if args.measure_reopening:
        retimed = args.challenge_delay_ps is not None or args.challenge_slew_ps is not None
        if (not args.coordinate or args.replay_missing_process or args.setup_margin_ps!=2000):
            parser.error('Reopening requires one coordinate and inherits the reference setup')
        if retimed and (args.challenge_delay_ps is None or args.challenge_slew_ps is None):
            parser.error('A changed stimulus requires both challenge delay and slew')
        reference, width_text, directory = args.measure_reopening
        if width_text != 'auto' and (not width_text.isdecimal() or int(width_text)<=0):
            parser.error('Expected auto or a positive integer pulse width in ps')
        release = args.release.resolve()
        web = (args.candidate_web or selected_web(release,args.coordinate)).resolve()
        reference = Path(reference).resolve(strict=True)
        receipt = verify_challenge_probe(release,web,args.coordinate,reference,persist=False)
        if any(row['endpoint']!='held' for row in receipt['measurement']['paths'].values()):
            parser.error('Reference must establish a full-window hold on both paths')
        dest = Path(directory).resolve()
        measured_reference = read(reference)['probe']
        previous = load(measured_reference)
        budget = receipt['measurement']
        predictions = {}
        if retimed:
            template = load(read(checked(receipt['publishedResponse']))['request'])
            hold_limit = max(load(template['constraints']['hold_D_rise'])['bracket']['passedSeconds'].values())
        if width_text == 'auto':
            available = [
                retimed_input_window(row,previous['widthPs'],args.challenge_delay_ps,args.challenge_slew_ps,
                                     hold_limit)['maximumObservationSeconds'] if retimed else row['simultaneousHighSeconds']
                for row in budget['paths'].values()
            ]
            try:
                width = shortest_observable_width(previous['widthPs'],budget['minimumDurationSeconds'],available)
            except ValueError as error:
                parser.error(str(error))
        else:
            width = int(width_text)
        if width >= previous['widthPs']:
            parser.error('The next pulse must be shorter than the selected reference')
        shift = (budget['widthPs'] - width) * 1e-12
        for path, row in budget['paths'].items():
            if retimed:
                prediction = retimed_input_window(row,width,args.challenge_delay_ps,args.challenge_slew_ps,hold_limit)
                slack = prediction['maximumObservationSeconds'] - budget['minimumDurationSeconds']
                predictions[path] = dict(prediction, wave=row['wave'], challengeDelayPs=args.challenge_delay_ps,
                                         challengeSlewPs=args.challenge_slew_ps, samplingDelayBudgetSeconds=max(0.,slack),
                                         belowRequiredDuration=slack <= 1e-18)
                continue
            available = max(0., row['simultaneousHighSeconds'] - shift)
            # Moving only the reopening edge preserves the stimulus before the
            # first usable sample. A new solver grid can still shift that sample.
            sampled = max(0., available - row['samplingDelaySeconds'])
            initial_wave = previous['paths'][path]['capture']['wave']
            initial_delay = row['samplingDelaySeconds']
            if initial_wave != row['wave']:
                from m02_latch_preconditioned_hold import crossings, waveform
                samples = waveform(initial_wave, path)
                condition = receipt['condition']
                high = condition['vssV'] + .8 * (condition['vddV'] - condition['vssV'])
                threshold = max(crossings(samples, 1, high, True)[-1], crossings(samples, 2, high, True)[-1])
                initial_delay = next(sample[0] for sample in samples if sample[0] > threshold) - threshold
            predictions[path] = dict(initialWave=initial_wave,
                                     estimatedInitialSampledObservationSeconds=max(0., available-initial_delay),
                                     wave=row['wave'], maximumObservationSeconds=available,
                                     referenceSamplingDelaySeconds=row['samplingDelaySeconds'],
                                     estimatedSampledObservationSeconds=sampled,
                                     samplingDelayBudgetSeconds=max(0., available-budget['minimumDurationSeconds']),
                                     belowRequiredDuration=available < budget['minimumDurationSeconds'] - 1e-18)
        insufficient = any(row['belowRequiredDuration'] for row in predictions.values())
        plan = dict(candidate=receipt['candidate'], referencePhase=ref(reference),
                    referenceWidthPs=previous['widthPs'], targetWidthPs=width,
                    minimumDurationSeconds=budget['minimumDurationSeconds'], paths=predictions,
                    status='insufficient-input-window' if insufficient else 'requires-measurement')
        if args.preflight:
            print(json.dumps(plan, indent=2))
            parser.exit()
        if plan['status'] != 'requires-measurement':
            parser.exit(2, json.dumps(plan, indent=2) + '\n')
        publication = checked(receipt['publishedResponse'])
        if retimed:
            from m02_latch_preconditioned_hold import run, scan_phase
            with probe_lock(dest):
                measured = dest/'verification.json'
                margin = previous.get('setupMarginPs', 0)
                if measured.exists():
                    data = read(measured)
                    expected = dict(publication=ref(publication), widthPs=width,
                                    challengeDelayPs=args.challenge_delay_ps, challengeSlewPs=args.challenge_slew_ps)
                    if (any(data.get(k) != v for k, v in expected.items()) or data.get('reopeningReference')
                            or data.get('writeState','low') != 'low' or data.get('setupMarginPs',0) != margin):
                        raise ValueError('Existing retimed measurement has different conditions')
                else:
                    run(publication,dest,width,False,margin,None,args.challenge_delay_ps,args.challenge_slew_ps)
                phase = scan_phase(publication,measured,dest/'opaque-phase.json')
        else:
            anchor = previous.get('reopeningReference') or measured_reference
            phase = measure_reopening(publication,anchor,width,dest)
        verify_challenge_probe(release,web,args.coordinate,phase)
        export_pulse_windows(release,web,args.coordinate,phase,dest/'bridge-pulse-windows.json')
        parser.exit()
    if args.replay_missing_process and not args.export_pulse_windows:
        parser.error('--replay-missing-process requires --export-pulse-windows')
    if args.compare_archived_probes or args.probe_common_interior or args.compare_challenges:
        if (args.coordinate or args.candidate_web or args.challenge_delay_ps is not None
                or args.challenge_slew_ps is not None or args.setup_margin_ps != 2000):
            parser.error('Archived family comparisons use conditions from the indexed phase records')
        if args.compare_challenges:
            index, output = args.compare_challenges
            compare_challenges(args.release.resolve(), index.resolve(), output.resolve())
            parser.exit()
        index, output = args.compare_archived_probes or args.probe_common_interior
        if args.probe_common_interior:
            if args.release.resolve() not in output.resolve().parents:
                parser.error('The archived interior probe directory must be inside the release')
            probe_common_interior(args.release.resolve(),index.resolve(),output.resolve())
        else:
            compare_delivered_probes(args.release.resolve(), index.resolve(), output.resolve(), publish_web=args.publish_windows)
        parser.exit()
    reading = args.probe_sampled_floor or args.export_pulse_windows or args.verify_challenge_probe or args.read_windows or args.diagnose_window_limit
    if args.challenge_slew_ps is not None and ((reading and not (args.read_windows or args.probe_sampled_floor or args.diagnose_window_limit)) or args.challenge_slew_ps <= 0):
        parser.error('A positive challenge slew is available for scans, window replay and sampled-floor probes')
    if reading and args.coordinate and args.candidate_web is None:
        args.candidate_web = selected_web(args.release.resolve(), args.coordinate)
    if args.export_pulse_windows:
        if not args.candidate_web or not args.coordinate or args.challenge_delay_ps is not None:
            parser.error('Pulse window export requires its web candidate and coordinate')
        phase,output = args.export_pulse_windows
        export_pulse_windows(args.release.resolve(),args.candidate_web.resolve(),args.coordinate,phase.resolve(),output.resolve(),args.replay_missing_process)
        parser.exit()
    if args.verify_challenge_probe:
        if not args.candidate_web or not args.coordinate or args.diagnose_window_limit or args.challenge_delay_ps is not None:
            parser.error('Probe verification requires its web candidate and coordinate')
        verify_challenge_probe(args.release.resolve(),args.candidate_web.resolve(),args.coordinate,args.verify_challenge_probe.resolve())
        parser.exit()
    if args.setup_margin_ps < 0:
        parser.error('Setup margin must be nonnegative')
    if args.challenge_delay_ps is not None and args.challenge_delay_ps <= 0:
        parser.error('The challenge delay must be positive')
    replay_delay = 101 if args.challenge_delay_ps is None and args.challenge_slew_ps is None else args.challenge_delay_ps
    if args.probe_sampled_floor:
        if not args.coordinate and (args.candidate_web or args.challenge_delay_ps is not None or args.challenge_slew_ps is not None):
            parser.error('A selected candidate or custom challenge requires one coordinate')
        if args.coordinate:
            probe_sampled_floor(args.release.resolve(), args.candidate_web.resolve(), args.coordinate,
                                args.probe_sampled_floor.resolve(), args.setup_margin_ps, replay_delay, args.challenge_slew_ps)
        else:
            diagnose_delivered_windows(args.release.resolve(),args.probe_sampled_floor.resolve()/'sampled-floor-family.json',
                                       args.setup_margin_ps,probe_floor=True)
        parser.exit()
    if args.read_windows:
        if not args.candidate_web or not args.coordinate:
            parser.error('Window replay requires a selected web candidate and coordinate')
        replay_selected_windows(args.release.resolve(),args.candidate_web.resolve(),args.coordinate,
                                args.read_windows.resolve(),args.setup_margin_ps,replay_delay,args.challenge_slew_ps)
        parser.exit()
    if args.diagnose_window_limit:
        if not args.coordinate and (args.candidate_web or args.challenge_delay_ps is not None or args.challenge_slew_ps is not None):
            parser.error('A custom challenge or candidate requires its coordinate')
        if args.coordinate:
            diagnose_window_limit(args.release.resolve(),args.candidate_web.resolve(),args.coordinate,
                                  args.diagnose_window_limit.resolve(),args.setup_margin_ps,replay_delay,args.challenge_slew_ps)
        else:
            diagnose_delivered_windows(args.release.resolve(),args.diagnose_window_limit.resolve(),args.setup_margin_ps)
        parser.exit()
    if args.candidate_web and not args.coordinate:
        parser.error('--candidate-web requires one coordinate')
    replay(args.release.resolve(), args.challenge_delay_ps, args.coordinate, args.setup_margin_ps,
           args.candidate_web.resolve() if args.candidate_web else None, args.challenge_slew_ps)
