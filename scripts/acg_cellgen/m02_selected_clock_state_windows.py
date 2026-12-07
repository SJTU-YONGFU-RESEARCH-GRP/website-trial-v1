"""Measure the contract's high/low clock state windows on the web-selected DFF."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import math
import os
import re
from decimal import Decimal
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory, mkdtemp

from dff_producer import crossings, require, verify
from m02_7t_dff_catalog import load, read, ref
from m02_candidate_clock_widths import observation_floor
from m02_async_pulse_state_windows import refine
from m02_crosscheck_dff_clock_pulse import bench
from m02_dff_pex_event import read_sources
from m02_dff_reverse_capture import challenge
from m02_ibex_finish_from_floorplan import checked, save
from m02_measure_dff_clock_pulse import stimulus
from m02_verify_reverse_capture import reverse_data
from sequential_bridge_contract import _bracket, _measurement, _phase_observations, _windows, digest, expected_metrics
from sequential_latch_capacitance_v1 import window


def inspect(wave, meta, start_ps, width, after_stop, traces=None, *, diagnostics=None):
    rows = [list(map(float,line.split())) for line in wave.read_text().splitlines()]
    require(rows and all(len(r)==5 and all(map(math.isfinite,r)) for r in rows)
            and all(a[0]<b[0] for a,b in zip(rows,rows[1:])), 'Invalid clock waveform')
    level = bool(meta['arc']['level'])
    phase, = meta['observationPhases']
    policy = meta['windowPolicy']
    duration = policy['minimumDurationSeconds']
    if level:
        edge_rows = rows
        edge_start, edge_stop = start_ps-.02, start_ps+width+.02
    else:
        # A second capture edge after the swept low pulse could overwrite a failed capture.
        edge_start, edge_stop = start_ps-20-duration*1e12, after_stop
        edge_rows = window(rows,edge_start*1e-12,edge_stop*1e-12,policy['maximumSampleGapSeconds'])
        # Data and asynchronous control stay fixed during the selected low-pulse stimulus.
        # A transient assertion between state windows can set Q independently of the clock.
        control, = set(meta['before'])-{'C','D','Q'}
        for column,pin in ((3,control),(4,'D')):
            expected = meta['before'][pin]
            if expected == phase['state'][pin] == meta['after'][pin]:
                ground = meta['condition']['vssV']
                swing = meta['condition']['vddV'] - ground
                threshold = ground + (.8 if expected else .2)*swing
                require(all((row[column]>=threshold if expected else row[column]<=threshold)
                            for row in edge_rows), 'Low clock stimulus changed on '+pin)
    midpoint = (meta['condition']['vssV'] + meta['condition']['vddV'])/2
    for target,rising in [(start_ps,level),(start_ps+width,not level)]:
        pulse_edges = [t for t in crossings(edge_rows,2,midpoint,rising)
                       if edge_start <= t*1e12 <= edge_stop]
        require(len(pulse_edges)==1 and abs(pulse_edges[0]*1e12-target)<.02,
                'Measured clock edge differs from requested pulse')
        if rising:
            capture_time = pulse_edges[0]
    intervals = {}
    missing = []
    control, = set(meta['before'])-{'C','D','Q'}
    for key,state,stop_ps in [('before',meta['before'],start_ps-20),
                              (phase['id'],phase['state'],start_ps+width-10),
                              ('after',meta['after'],after_stop)]:
        stop = stop_ps*1e-12
        start = math.nextafter(stop-duration,-math.inf)
        if (key==phase['id'] and start<(start_ps+10)*1e-12
                or key=='after' and start<(start_ps+width+10)*1e-12):
            if diagnostics is None:
                return dict(status='inconclusive',reason=key+' window does not fit')
            missing.append(key)
            continue
        samples = window(rows,start,stop,policy['maximumSampleGapSeconds'])
        pins = {}
        for i,pin in enumerate(('Q','C',control,'D'),1):
            trace = dict(startSeconds=start,endSeconds=stop,expectedLevel=state[pin],
                         maxSampleGapSeconds=policy['maximumSampleGapSeconds'],samples=[[r[0],r[i]] for r in samples])
            if traces is not None:
                traces.setdefault(key,{})[pin] = trace
            pins[pin] = _windows({pin:trace},{pin:state[pin]},meta['condition'],policy)
        intervals[key] = dict(startSeconds=start,endSeconds=stop,pins=pins)
        if diagnostics is not None:
            diagnostics[key] = dict(**intervals[key],rangesVolts={
                pin: [min(row[i] for row in samples), max(row[i] for row in samples)]
                for i,pin in enumerate(('Q','C',control,'D'),1)})
    if missing:
        return dict(status='inconclusive',reason=missing[0]+' window does not fit')
    initialized = all(intervals['before']['pins'].values())
    inputs_ok = all(ok for interval in intervals.values() for pin,ok in interval['pins'].items() if pin!='Q')
    status = 'inconclusive' if not initialized or not inputs_ok else (
        'pass' if all(interval['pins']['Q'] for interval in intervals.values()) else 'fail')
    if (status=='pass' and not level
            and meta['before']['Q']==phase['state']['Q']!=meta['after']['Q']):
        direction = bool(meta['after']['Q'])
        captures = crossings(edge_rows,1,midpoint,direction)
        if (len(captures)!=1 or captures[0]<capture_time
                or crossings(edge_rows,1,midpoint,not direction)):
            return dict(status='inconclusive',reason='Output transition does not match the rising capture edge',
                        windows=intervals)
    return dict(status=status,windows=intervals)


def clock_times(role,level,width,side):
    extension = max(0,width-2900) if level=='high' else 0
    if side=='direct':
        start = 6000 if role=='reset' else 14000
        return start,start+(width if level=='low' else extension)+3980
    start = 11000 if level=='high' else 7500
    return start,start+(width if level=='low' else extension)+4480


def extend_high_pulse(deck, start_ps, extension):
    """Lengthen the high plateau, preserving all subsequent edge spacings."""
    def ps(token):
        if token.endswith('p'):
            return Decimal(token[:-1])
        if token.endswith('n'):
            return Decimal(token[:-1])*1000
        return Decimal(token)*10**12

    boundary = start_ps+2900-10
    lines = deck.splitlines(keepends=True)
    for i,line in enumerate(lines):
        match = re.fullmatch(r'(V[^\n]+? PWL\()([^()]+)(\)\s*)',line)
        if match:
            tokens = match[2].split()
            for n in range(0,len(tokens),2):
                time = ps(tokens[n])
                if time>=boundary:
                    tokens[n] = format(time+extension,'f')+'p'
            lines[i] = match[1]+' '.join(tokens)+match[3]
        elif line.startswith('tran '):
            parts = line.split()
            parts[2] = format(ps(parts[2])+extension,'f')+'p'
            lines[i] = ' '.join(parts)+'\n'
    return ''.join(lines)


def shift_followup_events(deck, width, reset):
    # Only the last data reversal and clock cycle follow the swept pulse.
    # Move those points by position, even when timestamps coincide across signals.
    offset = 0 if reset else 8000
    for source, original in [('Vd',(9990,10010)),('Vc',(12990,13010,14990,15010))]:
        line, = (line for line in deck.splitlines() if line.startswith(source+' '))
        prefix, points = line[:-1].split('PWL(')
        fields = points.split()
        for index, time in enumerate(original,-len(original)):
            time += offset
            require(fields[2*index]==f'{time}p','Unexpected trailing stimulus time')
            fields[2*index] = f'{time+width}p'
        deck = deck.replace(line,prefix+'PWL('+' '.join(fields)+')')
    stop = 20 if reset else 28
    command = f'tran 5p {stop}n 0 5p'
    require(deck.count(command)==1,'Unexpected simulation stop time')
    return deck.replace(command,f'tran 5p {stop*1000+width}p 0 5p')


def acquire(req,meta,level,width,side,folder,replay):
    reset = req['asyncControl']['kind']=='reset'
    cap = load(req['timingEvidence'])['conditions']['loadFarads']
    if side=='direct':
        generator = stimulus if reset else challenge
    else:
        generator = bench if reset else reverse_data
    start,after = clock_times(req['asyncControl']['kind'],level,width,side)
    body = generator(req,level,min(width,2900) if level=='high' else width,cap)
    if level=='high' and width>2900:
        body = extend_high_pulse(body,start,width-2900)
    if side=='direct' and level=='low':
        body = shift_followup_events(body,width,reset)
    folder.mkdir(parents=True,exist_ok=True)
    receipt = folder/'trial.json'
    if receipt.exists():
        record = read(receipt)
    else:
        if replay:
            raise FileNotFoundError(receipt)
        run = Path(mkdtemp(prefix='attempt-',dir=folder))
        deck = run/'test.cir'
        deck.write_text(body)
        log = run/'ngspice.log'
        with log.open('w') as stream:
            subprocess.run([checked(req['ngspice']),'-b',deck.name],cwd=run,stdout=stream,stderr=subprocess.STDOUT,
                           check=True,timeout=150,env=dict(os.environ,HOME=str(run),OMP_NUM_THREADS='1',
                                                         SPICE_SCRIPTS=str(checked(req['spinit']).parent)))
        record = dict(deck=ref(deck),log=ref(log),waveform=ref(run/'waveform.dat'))
    deck = checked(record['deck'])
    require(deck.parent.parent==folder and deck.read_text()==body and checked(record['log'])==deck.parent/'ngspice.log'
            and checked(record['waveform'])==deck.parent/'waveform.dat','Clock acquisition differs from selection')
    result = inspect(checked(record['waveform']),meta,start,width,after)
    if not receipt.exists():
        save(receipt,record)
    return dict(trial=ref(receipt),**result)


def prior_floor_measurement(out, web, template, meta, expected=None):
    # Only reuse a baseline observation at the shortest measurable low pulse.
    # The original trial stays the owner of its simulator run and waveform.
    manifest = out.parent.parent/'selected-web-qualifications.json'
    if expected:
        # Replaying a saved measurement must follow its recorded candidate,
        # even after the coordinate is assigned a newer baseline.
        source = checked(expected)
        require(source.is_relative_to(out), 'Recorded floor measurement is outside the clock archive')
        archived = read(source)
        baseline = archived['qualification']
        candidate = archived['candidate']
    else:
        if not manifest.is_file():
            return None
        selection = read(manifest)[web['coordinate']]
        candidate = selection['candidate']
        baseline = dict(path=str(manifest.parent/selection['path']),sha256=selection['sha256'])
    if candidate==web['candidate']:
        return None
    old_web = load(baseline)
    require(old_web['coordinate']==web['coordinate'] and old_web['candidate']==candidate,
            'Baseline clock selection differs')
    req = load(template)
    role = req['asyncControl']['kind']
    master = req['master']
    cell = load(old_web['releaseReadback'])['cells'].get(master)
    if not cell:
        return None
    original = load(cell['template'])
    inputs = ('pins','master','cellName','function','asyncControl','conditions','modelSection','models',
              'modelEntry','gds','extractionEvidence','extractedNetlist','ngspice','spinit','timingEvidence')
    if any(req[k]!=original[k] for k in inputs):
        return None
    floor = observation_floor(meta)
    folder = out/web['coordinate']/old_web['candidate']
    for summary in sorted(folder.glob('low-*.json')):
        index = read(summary)
        if index['qualification']!=baseline:
            raise ValueError('Low-clock summary belongs to another baseline')
        entry = index['cells'][role]
        if entry['status']!='passing-at-observation-floor':
            continue
        if expected and entry['measurement']!=expected:
            continue
        measurement = load(entry['measurement'])
        if (measurement['request']!=cell['template'] or measurement['qualification']!=baseline
                or measurement['level']!='low' or measurement['candidate']!=old_web['candidate']
                or measurement['windowPolicy']!=meta['windowPolicy']
                or measurement['observationLimit']['passPs']!=floor):
            continue
        samples = measurement['probes'][str(floor)]
        folders = {}
        for side in ('direct','independent'):
            source = checked(samples[side]['trial'])
            trial_folder = out/cell['template']['sha256']/'low'/str(floor)/'0'/side
            require(source==trial_folder/'trial.json' and samples[side]['status']=='pass',
                    'Original floor trial differs from the assigned path')
            folders[side] = trial_folder
        return entry['measurement'],folders
    return None


def probe_pass_floor(probes,sample,meta):
    floor = observation_floor(meta)
    if min(probes)<floor or not all(row[side]['status']=='pass' for row in probes.values()
                                    for side in ('direct','independent')):
        return None
    if floor not in probes:
        probes[floor] = sample(floor,0)
    if not all(row['status']=='pass' for row in probes[floor].values()):
        return None
    return dict(status='passing-at-observation-floor',minimumObservableWidthPs=floor,
                minimumWindowPs=meta['windowPolicy']['minimumDurationSeconds']*1e12,
                transitionGuardPs=10,passPs=floor,failPs=None)


def contract_trial(sample,meta,start,width,after):
    binding = sample['trial']
    record = load(binding)
    traces = {}
    result = inspect(checked(record['waveform']),meta,start,width,after,traces)
    require(result=={k:v for k,v in sample.items() if k!='trial'}
            and result['status'] in ('pass','fail'),'Clock trial does not match its waveform')
    passed = result['status']=='pass'
    coordinate = width*1e-12
    entry = dict(runId=str(checked(record['deck']).parent),method='transient_measurement',origin='measured',
                 simulatorExitCode=0,timedOut=False,measurementContextSha256=digest(meta),coordinateSeconds=coordinate,
                 passed=passed,failureReason=None if passed else 'output_state_window',deck=record['deck'],
                 waveform=record['waveform'],rawMeasurement=binding,beforeWindows=traces.pop('before'),
                 afterWindows=traces.pop('after'),phaseWindows=traces,
                 sweepPulse=dict(startSeconds=start*1e-12,endSeconds=start*1e-12+coordinate))
    post = _measurement(entry,meta,set(),allow_state_failure=True)
    phase = _phase_observations(entry,meta)
    require((post and phase)==passed,'Native contract disagrees with clock observation')
    return entry


def refine_clock(probes, sample, policy):
    result = refine(probes,sample,policy)
    if result.get('reason')!='disagreement' or result['status']!='unresolved':
        return result
    resolution = round(policy['resolutionSeconds']*1e12)
    # Each measurement path can cross its threshold at a different width.
    # Keep all disagreements and require a common, repeated pair of endpoints.
    while True:
        states = {w:tuple(row[s]['status'] for s in ('direct','independent')) for w,row in probes.items()}
        for side in (0,1):
            ordered = [states[w][side] for w in sorted(states)]
            if any(v not in ('pass','fail') for v in ordered):
                return result
            if ordered!=sorted(ordered):
                return dict(status='nonmonotone',reason='Clock response reverses on one measurement path')
        failed = [w for w,v in states.items() if v==('fail','fail')]
        passed = [w for w,v in states.items() if v==('pass','pass')]
        if not failed or not passed:
            return result
        lo,hi = max(failed),min(passed)
        mixed = sorted(w for w,v in states.items() if v[0]!=v[1])
        if hi-lo<=resolution:
            endpoints = refine({lo:probes[lo],hi:probes[hi]},sample,policy)
            return dict(endpoints,disagreementWidthsPs=mixed)
        if mixed[-1]-mixed[0]+2>resolution:
            return dict(status='unresolved',reason='Common clock bracket exceeds resolution',
                        disagreementWidthsPs=mixed,failPs=lo,passPs=hi)
        left,right = max(((lo,mixed[0]),(mixed[-1],hi)),key=lambda pair:pair[1]-pair[0])
        if right-left<2:
            return result
        mid = (left+right)//2
        probes[mid] = sample(mid,0)


def contract_brackets(bracket,meta,role,level):
    paths = {}
    policy = meta['bracketPolicy']
    for side in ('direct','independent'):
        bounds = dict(passDirection=policy['passDirection'],resolutionSeconds=policy['resolutionSeconds'],converged=True)
        for key in ('fail','pass'):
            width = bracket[key+'Ps']
            start,after = clock_times(role,level,width,side)
            bounds[key+'CoordinateSeconds'] = width*1e-12
            bounds[key+'Trials'] = [contract_trial(sample[side],meta,start,width,after)
                                    for sample in bracket['repeats'][width]]
        record = dict(value=bounds['passCoordinateSeconds'],bracket=bounds)
        _bracket(record,meta,set())
        paths[side] = record
    return paths


def export_views(qualification,request,measurement,output):
    from m02_joint_clock_liberty import replace_clock_width
    from m02_dff_clock_width_view import probe

    web = read(qualification)
    report = read(measurement)
    master = request['master']
    level = report['level']
    clocks = report['published']['openstaPs']
    contracts = load(report['contractBrackets'])
    require(contracts['metric']=='pulse_C_'+level and contracts['request']==report['request']
            and report['qualification']==ref(qualification) and web['candidate']==report['candidate']
            and report['bracket']['status']=='verified','Missing verified clock measurement')
    new_width = report['bracket']['passPs']
    require(all(abs(contracts['paths'][side]['value']*1e12-new_width)<.001 for side in ('direct','independent')),
            'Clock contract differs from repeated measurement')
    assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
    cell, = [c for c in assembly['selection']['cells'] if c['masterName']==master]
    evidence = cell['evidence']
    comparison = load(evidence['pathComparison'])
    staged_request = load(evidence['characterization'])['request']
    require(load(staged_request)==request==load(report['request']) and staged_request['sha256']==report['request']['sha256']
            and comparison['requestSha256']==report['request']['sha256']
            and comparison['selectedLibertySha256']==cell['liberty']['sha256'],'Different selected DFF')
    result = dict(measurement=ref(measurement),workflow=cell['workflowId'],views={})
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp)/'views'
        stage.mkdir()
        for side,parent in [('selected',cell['liberty']),('direct',evidence['directLiberty']),
                            ('independent',evidence['independentLiberty'])]:
            if side!='selected':
                require(parent['sha256']==comparison['views'][side]['sha256'],'Different clock measurement library')
            target = stage/side
            target.mkdir()
            lib = target/'candidate.lib'
            lib.write_text(replace_clock_width(checked(parent).read_text(),request,level,clocks[level],new_width))
            values = {key:probe(request,lib,key,new_width if key==level else value,target) for key,value in clocks.items()}
            result['views'][side] = dict(parent=parent,liberty=dict(ref(lib),path=str(output/side/lib.name)),openstaPs=values)
        save(stage/'manifest.json',result)
        if output.exists():
            require(read(output/'manifest.json')==result,'Previous clock export differs')
            for item in result['views'].values():
                checked(item['liberty'])
        else:
            stage.rename(output)
    return ref(output/'manifest.json')


def measure(qualification,out,role,level,widths,refine_bounds,replay,write_views=False,compare_existing=False,probe_floor=False,export_if_verified=False,*,preflight=False):
    web = read(qualification)
    release = load(web['releaseReadback'])
    require(release['liberty']==load(web['plan'])['branches']['treatment']['liberty']
            and release['coordinate']==web['coordinate'],'Selected clock library differs')
    checked(release['liberty'])
    cell, = [row for row in release['cells'].values() if load(row['template'])['asyncControl']['kind']==role]
    req = load(cell['template'])
    contract,_ = read_sources(16 if role=='reset' else 0)
    meta, = [m for m in expected_metrics(contract['contract']).values() if m['identity']=='pulse_C_'+level]
    require(meta['condition']==dict(req['conditions'],vssV=0) and req['modelSection'] is None and
            req['asyncControl']['activeLevel']=='low','Clock contract operating condition differs')
    from m02_candidate_clock_widths import verified_clock_bracket
    source = req['clockWidthEvidence']
    require(cell['clockWidths']['source']==source,'Clock measurement differs from selected library')
    bindings = req.get('clockStateEvidence',{})
    require(bindings==cell['clockWidths'].get('stateEvidence',{}),'Clock state source differs from selected library')
    state_source = bindings.get(level)
    if state_source:
        from m02_clock_state_binding import parent_request
        from m02_release_state_binding import resolve
        from m02_dff_clock_width_view import probe
        measurement = load(cell['characterization'])['measurement']
        clock_request, _ = resolve(req,measurement)
        parent_request(clock_request,measurement)
        manifest = load(state_source)
        state_report = load(manifest['measurement'])
        bounds = state_report['bracket']
        fail,passed = bounds['failPs'],bounds['passPs']
        require(set(manifest['views'])=={'selected','direct','independent'} and
                all(row['openstaPs'][level]==passed for row in manifest['views'].values()),
                'Clock state views disagree with selected endpoint')
        with TemporaryDirectory() as temp:
            require(probe(req,checked(release['liberty']),level,passed,Path(temp))==passed,
                    'Selected Liberty differs from clock state endpoint')
    else:
        archive = verified_clock_bracket(load(source),level,req['master'],req)
        fail,passed = archive['failPassPs']
    require(passed==cell['clockWidths']['openstaPs'][level], 'Clock table and measured endpoint differ')
    published = dict(cell['clockWidths'],failPassPs=[fail,passed],
                     shorterThanRequiredWindowPs=[w for w in (fail,passed)
                         if w*1e-12 <= meta['windowPolicy']['minimumDurationSeconds']])
    timing = load(req['timingEvidence'])['conditions']
    require(timing['fullRampSeconds']==20e-12 and math.isfinite(timing['loadFarads'])
            and timing['loadFarads']>0,'Unexpected clock measurement slew or load')
    for field in ('modelEntry','models','extractedNetlist','gds'):
        verify(req[field])
    if preflight:
        floor = observation_floor(meta)
        from m02_dff_pex_event import source_case
        case, _ = source_case(16 if role=='reset' else 0)
        phase, = meta['observationPhases']
        details = dict(contractCase=case, windowPolicy=meta['windowPolicy'], observationPhase=phase)
        if state_source:
            details.update(selectedStateEvidence=state_source, repeatedEndpointRuns=bounds['distinctRuns'])
        elif level == 'low':
            from m02_clock_state_delivery import capture_transition
            required = [meta['before']['Q'], meta['after']['Q']]
            observed = capture_transition(archive,meta['windowPolicy']['maximumSampleGapSeconds'])
            details.update(requiredCaptureQ=required, observedCaptureQ=observed,
                           matchesRequiredTransition=observed==required)
        return dict(**details,candidate=web['candidate'], coordinate=web['coordinate'], role=role, level=level,
                    qualification=ref(qualification), template=cell['template'], selectedBracketPs=[fail,passed],
                    minimumDurationSeconds=meta['windowPolicy']['minimumDurationSeconds'],
                    minimumObservableWidthPs=floor,
                    widths={str(w):'requires-waveform' if w >= floor else 'insufficient-window'
                            for w in sorted(set(widths) | {fail,passed})})
    folder = out/cell['template']['sha256']/level
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'scan.lock').open('a') as lock, ThreadPoolExecutor(max_workers=2) as executor:
        fcntl.flock(lock,fcntl.LOCK_EX)
        output = folder/(web['candidate']+'-'+'-'.join(map(str,sorted(set(widths))))+('-floor' if probe_floor else '')+('-refined' if refine_bounds else '')+'.json')
        # A waveform replay must agree with any measurement already archived for these seeds.
        compare_existing = compare_existing or (replay and output.is_file())
        previous = read(output).get('replayedFloorMeasurements',{}) if output.is_file() else None
        reused = {}
        def sample(width,repeat):
            root = folder/str(width)/str(repeat)
            sides = ('direct','independent')
            reuse = str(width) in previous if previous is not None else not any((root/s/'trial.json').is_file() for s in sides)
            if level=='low' and repeat==0 and width==observation_floor(meta) and reuse:
                expected = previous.get(str(width)) if previous else None
                prior = prior_floor_measurement(out,web,cell['template'],meta,expected)
                require(not expected or prior,'Previously bound low-clock source is unavailable')
                if prior:
                    binding,folders = prior
                    tasks = {s:executor.submit(acquire,req,meta,level,width,s,folders[s],True) for s in sides}
                    samples = {s:task.result() for s,task in tasks.items()}
                    require(samples==load(binding)['probes'][str(width)],'Replayed floor waveforms differ')
                    reused[str(width)] = binding
                    return samples
            tasks = {s:executor.submit(acquire,req,meta,level,width,s,root/s,replay) for s in sides}
            return {s:task.result() for s,task in tasks.items()}
        probes = {w:sample(w,0) for w in sorted(set(widths))}
        floor_result = probe_pass_floor(probes,sample,meta) if probe_floor else None
        bracket = refine_clock(probes,sample,meta['bracketPolicy']) if refine_bounds else None
        result = dict(qualification=ref(qualification),candidate=web['candidate'],request=cell['template'],level=level,
                      selectedLiberty=release['liberty'],published=published,windowPolicy=meta['windowPolicy'],probes=probes,bracket=bracket)
        if reused:
            result['replayedFloorMeasurements'] = reused
        if floor_result:
            require(bracket['status']=='unbracketed','Observation floor conflicts with measured bracket')
            result['observationLimit'] = floor_result
        if bracket and bracket['status']=='verified':
            contract_file = output.with_name(output.stem+'-contract.json')
            paths = contract_brackets(bracket,meta,role,level)
            contract_result = dict(request=cell['template'],metric=meta['identity'],paths=paths)
            if compare_existing:
                require(read(contract_file)==contract_result,'Archived clock contract differs from raw trials')
            else:
                save(contract_file,contract_result)
            result['contractBrackets'] = ref(contract_file)
        if compare_existing:
            import json
            require(read(output)==json.loads(json.dumps(result)),'Archived clock measurement differs from raw trials')
        else:
            save(output,result)
        if write_views or (export_if_verified and bracket and bracket['status']=='verified'):
            require(bracket and bracket['status']=='verified','Cannot export an unresolved clock limit')
            print(export_views(qualification,req,output,folder/(output.stem+'-views')),flush=True)
        print(output,{w:[r['status'] for r in values.values()] for w,values in probes.items()},flush=True)
        return output


def report_clock_windows(measurement, role):
    report = read(measurement)
    require(load(report['request'])['asyncControl']['kind']==role,'Clock measurement role differs')
    entry,_ = read_sources(16 if role=='reset' else 0)
    level = report['level']
    metric, = [m for m in expected_metrics(entry['contract']).values() if m['identity']=='pulse_C_'+level]
    diagnostics = {}
    for width,paths in report['probes'].items():
        diagnostics[width] = {}
        for side in ('direct','independent'):
            recorded = paths[side]
            waveform = load(recorded['trial'])['waveform']
            start,after = clock_times(role,level,int(width),side)
            windows = {}
            formal = inspect(checked(waveform),metric,start,int(width),after,diagnostics=windows)
            require(dict(trial=recorded['trial'],**formal)==recorded,'Clock result differs from its waveform')
            diagnostics[width][side] = dict(waveform=waveform,formalStatus=formal['status'],
                                            reason=formal.get('reason'),windows=windows)
    return dict(measurement=ref(measurement),widths=diagnostics)


def replay_export(binding):
    manifest = checked(binding)
    proof = read(manifest)
    measurement = checked(proof['measurement'])
    report = read(measurement)
    req = load(report['request'])
    prefix = report['candidate']+'-'
    require(measurement.name.startswith(prefix) and measurement.name.endswith('-refined.json'),
            'Expected a refined measurement from the selected workflow')
    seed_text = measurement.name[len(prefix):-len('-refined.json')]
    probe_floor = seed_text.endswith('-floor')
    widths = list(map(int,seed_text.removesuffix('-floor').split('-')))
    require(len(set(widths))>=2 and all(25<=w<=(4500 if report['level']=='high' else 2900) for w in widths),'Invalid clock scan seeds')
    level = report['level']
    require(level in ('high','low') and measurement.parent.name==level
            and measurement.parent.parent.name==report['request']['sha256']
            and manifest==measurement.parent/(measurement.stem+'-views')/'manifest.json',
            'Clock export path differs from the selected measurement')
    qualification = checked(report['qualification'])
    rebuilt = measure(qualification,measurement.parents[2],req['asyncControl']['kind'],level,widths,
                      True,True,compare_existing=True,probe_floor=probe_floor)
    require(rebuilt==measurement and export_views(qualification,req,rebuilt,manifest.parent)==binding,
            'Replayed clock export differs')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('role',choices=['reset','set'])
    parser.add_argument('level',choices=['high','low'])
    parser.add_argument('widths',type=int,nargs='+')
    parser.add_argument('--refine',action='store_true')
    parser.add_argument('--probe-observation-floor',action='store_true',help='If both paths always pass, test the shortest pulse that fits the observation')
    parser.add_argument('--verify-only',action='store_true')
    parser.add_argument('--export-libraries',action='store_true',help='Export all three measured clock views after verifying the bracket')
    parser.add_argument('--report-windows',action='store_true',
                        help='Print measured voltage ranges for each observable state window, including inconclusive pulses')
    parser.add_argument('--preflight',action='store_true',help='Check requested and selected endpoint widths against the observation window without running a simulator')
    args=parser.parse_args()
    if any(w<25 or w>(4500 if args.level=='high' else 2900) for w in args.widths) or args.refine and len(set(args.widths))<2:
        parser.error('Use widths from 25 to 4500 ps for high pulses or 2900 ps for low pulses and at least two for refinement')
    if args.probe_observation_floor and not args.refine:
        parser.error('--probe-observation-floor requires --refine')
    if args.export_libraries and not args.refine:
        parser.error('--export-libraries requires --refine')
    if args.preflight:
        if args.refine or args.verify_only or args.export_libraries or args.report_windows:
            parser.error('--preflight is a standalone read-only check')
        import json
        print(json.dumps(measure(args.qualification.resolve(),args.output.resolve(),args.role,args.level,
                                 args.widths,False,False,preflight=True),indent=2))
        parser.exit()
    measurement = measure(args.qualification.resolve(),args.output.resolve(),args.role,args.level,args.widths,args.refine,args.verify_only,args.export_libraries,probe_floor=args.probe_observation_floor)
    if args.report_windows:
        import json
        print(json.dumps(report_clock_windows(measurement,args.role),indent=2))
