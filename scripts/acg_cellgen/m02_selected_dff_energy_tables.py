"""Replay selected DFF energy, leakage and timing measurements for web qualification."""
import argparse
import json
from research_admission import checked, read_json

class QuietLeakageMismatch(ValueError):
    """A selected static leakage table or its measurement did not replay."""


class ClockWidthMismatch(ValueError):
    """The selected clock pin or its repeated endpoints differ."""


class ReleaseMismatch(ValueError):
    """The asynchronous release constraints differ from the measured boundaries."""


class DataTimingMismatch(ValueError):
    """Published data setup or hold differs from the extracted waveform boundary."""


class ClockOutputMismatch(ValueError):
    """Clock-to-Q delay or output transition differs from the selected measurement."""


def replay_clock_output(request, report, selected_file):
    from m02_dff_clock_producer import verify_clock
    from m02_dff_paired_clock_producer import measurement
    data = request['extractedDataEvidence']
    base = read_json(data['baseRequest'])
    if any(request.get(key) != value for key,value in base.items()):
        raise ValueError('Clock timing belongs to another acquisition')
    if 'pairedClockEvidence' in request:
        if 'extractedClockEvidence' in request:
            raise ValueError('Ambiguous clock timing acquisition')
        rows = measurement(request)
        if rows != report['measurement']['pairedClock']:
            raise ValueError('Published clock timing differs from paired waveform replay')
    else:
        source = dict(base, extractedDataEvidence=data, extractedClockEvidence=request['extractedClockEvidence'])
        rows = verify_clock(source, selected_file, report['measurement']['extractedClock'])['arcs']
    return {edge:dict(delayPs=rows[edge]['measuredDelayPs'],slewPs=rows[edge]['measuredSlewPs'])
            for edge in ('rise','fall')}


def verify_clock_output_table(request, values, text):
    import math
    import re
    from char_bridge import attribute, groups
    from support_role_resolver import lib_groups
    header = text.split('cell (',1)[0]
    if (attribute(header,'time_unit') != '1ns' or any(
            float(attribute(header,'slew_'+bound+'_threshold_pct_'+edge)) != expected
            for edge in ('rise','fall') for bound,expected in [('lower',20),('upper',80)])):
        raise ValueError('Clock timing uses different units or thresholds')
    pin = lib_groups(lib_groups(text,'cell')[request['master']], 'pin')[request['pins']['Q']]
    (args,arc), = [(args,arc) for args,arc in groups(pin,'timing')
                   if attribute(arc,'related_pin') == request['pins']['CLK']
                   and attribute(arc,'timing_type') == 'rising_edge']
    if args:
        raise ValueError('Unexpected clock timing arguments')
    for edge,row in values.items():
        for key,name in [('delayPs','cell_'+edge),('slewPs',edge+'_transition')]:
            (axis,table), = groups(arc,name)
            value, = re.findall(r'values\s*\(\s*"([^"]+)"\s*\)\s*;',table)
            if axis != 'scalar' or not math.isclose(float(value)*1000,row[key],rel_tol=1e-12):
                raise ValueError('Clock output table differs from waveform: '+name)


class AsyncPulseMismatch(ValueError):
    """The active-low asynchronous control pulse differs from its measured bracket."""


def replay_async_pulse(request, report):
    from m02_verify_async_pulse import verify_sweep
    evidence = request['extractedPulseEvidence']
    acquisition = read_json(read_json(evidence)['request'])
    control = request['asyncControl']
    if (any(request.get(key) != value for key,value in acquisition.items())
            or control['activeLevel'] != 'low' or control['pin'] != request['pins']['async']
            or request['conditions']['vddV'] != 1.8 or request['conditions']['temperatureC'] != 25):
        raise ValueError('Different acquisition or unsupported asynchronous pulse stimulus')
    measured = verify_sweep(acquisition, evidence)
    if measured != report['measurement']['extractedPulse']:
        raise ValueError('Published asynchronous pulse differs from waveform replay')
    if 'asyncStateEvidence' in request or 'asyncState' in report['measurement']:
        bounds = measurement_worker('--measure-async-state',dict(request=request,measurement=report['measurement']))
        return dict(measured,**bounds)
    return measured


def native_async_state(request, measurement):
    from m02_async_state_contract import verify
    from m02_async_state_liberty import effective_pulse
    bounds = effective_pulse(request,measurement)
    proof = verify(checked(request['asyncStateEvidence']))
    for entry in proof['paths'].values():
        if (abs(entry['value']*1e12-bounds['passPs'])>.001 or
                abs(entry['bracket']['failCoordinateSeconds']*1e12-bounds['failPs'])>.001):
            raise ValueError('Contract pulse boundary differs from selected proof')
    return dict(**bounds,stateEvidence=request['asyncStateEvidence'],
                repeatedEndpointRuns=sum(len(side['bracket'][key]) for side in proof['paths'].values()
                                         for key in ('failTrials','passTrials')))


def pulse_window(request, measured, clock_level=None):
    from m02_dff_pex_event import read_sources
    from sequential_bridge_contract import expected_metrics
    control = request['asyncControl']['kind']
    source,_ = read_sources({'set':0,'reset':16}[control])
    identity = ('pulse_C_'+clock_level if clock_level is not None else
                'pulse_'+{'set':'S','reset':'R'}[control]+'_active')
    metric, = [row for row in expected_metrics(source['contract']).values() if row['identity']==identity]
    if (metric['condition'] != dict(request['conditions'],vssV=0)
            or not any(phase['insideSweepPulse'] for phase in metric['observationPhases'])):
        raise ValueError('Pulse window policy differs from measurement')
    duration = metric['windowPolicy']['minimumDurationSeconds'] * 1e12
    if clock_level is not None:
        from m02_candidate_clock_widths import observation_floor
        floor = observation_floor(metric)
        return dict(metric=identity,minimumWindowPs=duration,minimumObservableWidthPs=floor,
                    tooShort=[key for key in ('failPs','passPs') if measured[key]<floor])
    # Both endpoint trials require a complete observation strictly inside the pulse.
    return dict(metric=identity,minimumWindowPs=duration,
                tooShort=[key for key in ('failPs','passPs') if measured[key]<=duration])


def async_pulse_window(request, measured):
    return pulse_window(request, measured)


def verify_async_pulse_table(request, measured, text):
    import re
    from decimal import Decimal
    from char_bridge import attribute
    from support_role_resolver import lib_groups
    if attribute(text.split('cell (',1)[0], 'time_unit') != '1ns':
        raise ValueError('Expected nanosecond pulse width')
    pin = lib_groups(lib_groups(text,'cell')[request['master']], 'pin')[request['pins']['async']]
    values = re.findall(r'\bmin_pulse_width_low\s*:\s*([^;]+);',pin)
    if (len(values) != 1 or not re.fullmatch(r'[+]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?',values[0].strip())
            or Decimal(values[0]) != Decimal(measured['passPs'])/1000):
        raise ValueError('Selected asynchronous low pulse differs from passing endpoint')


class AssertionTimingMismatch(ValueError):
    """Asynchronous assertion-to-Q delay or slew failed to replay."""


def replay_assertion(request, report, measured, views):
    import math
    import re
    from char_bridge import attribute, groups
    from m02_plan_dff_measurements import event_request_changed, check_selected_event_decks
    from m02_selected_assertion_timing import measure_side
    from support_role_resolver import lib_groups

    reset = request['asyncControl']['kind'] == 'reset'
    control = 'R' if reset else 'S'
    initial = int(reset)
    event = f'C0,D{initial},Q{initial},{control}1/{control}_fall'
    source = measured['events'][event]['sources']['eventEnergy']
    capture = read_json(source)
    pair = read_json(capture['source'])
    entry = read_json(pair['entry'])
    if (pair['event'] != entry['event'] or entry['event']['id'] != event
            or not entry['event']['outputToggle'] or set(pair['results']) != {'direct','independent'}):
        raise ValueError('Different asynchronous assertion event')
    acquisition = read_json(capture['request'])
    # Some event decks predate the data/clock reports attached to the selected
    # request. Compare all acquisition inputs and regenerate both decks when
    # these reports were added after the original measurement.
    later_timing = (set(request)-set(acquisition)) & {'extractedDataEvidence','extractedClockEvidence'}
    physical = {key:value for key,value in request.items() if key not in later_timing}
    if event_request_changed(acquisition,physical) or later_timing:
        check_selected_event_decks(checked(report['request']),pair)
    fields = ('delayPs','slewPs')
    edge = 'fall' if reset else 'rise'
    key = ('selectedAssertion' if 'selectedAssertionEvidence' in request else
           'wideAssertion' if 'wideAssertionEvidence' in request else 'extractedAssertion')
    published = report['measurement'][key]
    paths = {}
    for side,row in pair['results'].items():
        checked(row['deck'])
        if capture['paths'][side]['waveform'] != row['waveform']:
            raise ValueError('Assertion waveform differs from the recorded event')
        paths[side] = measure_side(row['waveform'],side,control,entry)
        if any(not math.isfinite(published[k]) or published[k]<=0 or
               abs(paths[side][k]-published[k])>.05*published[k] for k in fields):
            raise ValueError('Assertion timing differs from the measured output edge')
    for text in views:
        if attribute(text.split('cell (',1)[0],'time_unit') != '1ns':
            raise ValueError('Expected nanosecond assertion timing')
        q = lib_groups(lib_groups(text,'cell')[request['master']],'pin')[request['pins']['Q']]
        (args,arc), = [(args,arc) for args,arc in groups(q,'timing')
                       if attribute(arc,'related_pin')==request['pins']['async']]
        if (args or attribute(arc,'timing_type') != ('clear' if reset else 'preset')
                or attribute(arc,'timing_sense') != ('positive_unate' if reset else 'negative_unate')):
            raise ValueError('Different asynchronous output arc')
        for field,name in zip(fields,('cell_'+edge, edge+'_transition')):
            (axis,table), = groups(arc,name)
            value, = re.findall(r'values\s*\(\s*"([^"]+)"\s*\)\s*;',table)
            if axis != 'scalar' or not math.isclose(float(value)*1000,published[field],rel_tol=1e-12):
                raise ValueError('Selected asynchronous output table differs: '+field)
    return dict(source=source, event=event, paths=paths, **{k:published[k] for k in fields})


class InputLoadMismatch(ValueError):
    """Selected input capacitance differs from event charge measurements."""


def replay_input_loads(request, report, measured, views):
    import math
    import re
    from support_role_resolver import lib_groups

    from sequential_bridge_contract import power_events

    control = request['asyncControl']
    kind = {'set':'rising_set_dff', 'reset':'rising_reset_dff'}[control['kind']]
    active = {'high':1, 'low':0}[control['activeLevel']]
    expected = {event['id']:event for event in power_events(kind, active)}
    pin_map = {'C':request['pins']['CLK'], 'D':request['pins']['D'],
               ('S' if control['kind'] == 'set' else 'R'):request['pins']['async']}
    condition = {**request['conditions'], 'vssV':0}
    if set(measured['events']) != set(expected):
        raise ValueError('Incomplete state-by-input capacitance inventory')
    pins = [request['pins'][role] for role in ('D','CLK','async')]
    if len(set(pins)) != 3:
        raise ValueError('Expected three distinct DFF input pins')
    samples = {side:{pin:{} for pin in pins} for side in ('direct','independent')}
    for event, row in measured['events'].items():
        charge = read_json(row['sources']['capacitance'])
        comparison = read_json(charge['comparison'])
        pin = charge['physicalPin']
        window = read_json(charge['stateWindows'])
        role = expected[event]['input']
        category, identity, operating_point, grid = json.loads(window['metricKey'])
        cap_key = ['capacitance', event.split('/')[0]+'/'+role, condition, grid[:1]]
        if (category != 'eventEnergy' or identity != event or operating_point != condition
                or len(grid) != 2 or not all(math.isfinite(x) and x > 0 for x in grid)
                or json.loads(charge['metricKey']) != cap_key or charge['request'] != window['request']
                or window['physicalPins'][role] != pin_map[role] or pin != pin_map[role]
                or row['pin'] != pin or comparison['event'] != expected[event]
                or charge['stateWindows'] != row['sources']['eventEnergy']
                or window['source'] != charge['comparison']):
            raise ValueError('Input capacitance uses another event or pin')
        for side in samples:
            metric = charge['paths'][side]['metric']
            value = metric['value']
            measurement = comparison['results'][side]['measurement']
            before, after = measurement['measuredInputPlateauVolts']
            delta = after - before
            if (not math.isfinite(delta) or delta == 0 or (delta > 0) != bool(expected[event]['after'][role])
                    or value != measurement['signedChargeIntoCellC'] / delta
                    or metric['unit'] != 'F' or not math.isfinite(value)
                    or value != comparison['results'][side]['measurement']['effectiveCapacitanceF']
                    or value != row['paths'][side]['capacitanceF']):
                raise ValueError('Input capacitance differs from event measurement')
            samples[side][pin][event] = value
        a, b = (groups[pin][event] for groups in samples.values())
        if abs(a-b) > 0.05 * max(abs(a), abs(b)):
            raise ValueError('Two-path state capacitance differs by more than 5%')
    loads = {}
    for side, groups in samples.items():
        loads[side] = {}
        for pin, values in groups.items():
            maximum = max(values.values()) * 1e12
            if measured['views'][side]['pins'][pin] != dict(maximumPf=maximum, events=sorted(values)):
                raise ValueError('Input pin load differs from event maximum')
            loads[side][pin] = maximum
    if report['measurement']['fullEventLoads'] != dict(source=request['fullEventLoadEvidence'],
            openstaPf=measured['views']['direct']['openstaPf']):
        raise ValueError('Input load report belongs to another measurement')
    if len(views) != 3:
        raise ValueError('Expected selected, direct and independent views')
    for text,side in zip(views, ('direct','direct','independent')):
        units = re.findall(r'\bcapacitive_load_unit\s*\(([^()]*)\)\s*;', text)
        if len(units) != 1 or not re.fullmatch(r'\s*1(?:\.0+)?\s*,\s*pf\s*', units[0]):
            raise ValueError('Expected picofarad input loads')
        groups = lib_groups(lib_groups(text,'cell')[request['master']], 'pin')
        for pin, value in loads[side].items():
            scalar, = re.findall(r'\bcapacitance\s*:\s*([^;]+);', groups[pin])
            if float(scalar) != value:
                raise ValueError('Selected DFF pin capacitance differs: '+pin)
    return loads


def repeated_data_bounds(request, report):
    from m02_selected_dff_state_campaign import ARCS, run

    binding = request['stateDataEvidence']
    state = read_json(binding)
    parent = {key:value for key,value in request.items() if key != 'stateDataEvidence'}
    if (read_json(state['request']) != parent or state['master'] != request['master']
            or set(state['repeatedMeasurements']) != set(ARCS)
            or report['measurement'].get('stateData') != dict(source=binding,boundsPs=state['boundsPs'])):
        raise ValueError('Selected state measurements differ from the characterized DFF')
    work = checked(binding).parents[3]
    bounds = {}
    for arc in ARCS:
        receipt = state['repeatedMeasurements'][arc]
        job = read_json(receipt)
        del job['measurement']
        if (job['qualification'] != state['qualification'] or job['master'] != state['master']
                or job['request'] != state['request'] or job['arc'] != arc
                or job['source'] != parent['extractedDataEvidence']['arcs'][arc]):
            raise ValueError('State-data trial belongs to another cell or direction')
        trial = run(job,work,'verify')
        if (trial['status'] != 'verified' or trial['evidence'] != receipt or trial['distinctRuns'] != 8
                or not 0 < trial['passPs'] - trial['failPs'] <= 20):
            raise ValueError('State-data endpoint repeats did not verify')
        bounds[arc] = [trial['failPs'],trial['passPs']]
    if bounds != state['boundsPs']:
        raise ValueError('Published state boundaries differ from raw endpoint trials')
    return bounds


def replay_data_tables(request, report, views):
    import re
    from decimal import Decimal
    from char_bridge import attribute, groups
    from m02_dff_data_producer import data_proof
    from support_role_resolver import lib_groups
    evidence = request['extractedDataEvidence']
    base = read_json(evidence['baseRequest'])
    if any(request.get(key) != value for key, value in base.items()):
        raise ValueError('Data timing belongs to a different acquisition')
    proof = data_proof(dict(base, extractedDataEvidence=evidence))
    if proof != report['measurement']['extractedData']:
        raise ValueError('Published data timing differs from waveform replay')
    bounds = {arc: row['failPassBracketPs'] for arc,row in proof.items()}
    if 'stateDataEvidence' in request or 'stateData' in report['measurement']:
        bounds = repeated_data_bounds(request,report)
    for view in views:
        if attribute(view.split('cell (', 1)[0], 'time_unit') != '1ns':
            raise ValueError('Expected nanosecond data timing')
        pin = lib_groups(lib_groups(view, 'cell')[request['master']], 'pin')[request['pins']['D']]
        for kind in ('setup', 'hold'):
            (args, group), = [(args, group) for args, group in groups(pin, 'timing')
                              if attribute(group, 'timing_type') == kind + '_rising']
            if args or attribute(group, 'related_pin') != request['pins']['CLK']:
                raise ValueError('Different data constraint clock')
            for edge in ('rise', 'fall'):
                (axis, table), = groups(group, edge + '_constraint')
                value, = re.findall(r'values\s*\(\s*"([^"]+)"\s*\)\s*;', table)
                passing = bounds[kind + '-' + edge][1]
                if (axis != 'scalar' or not re.fullmatch(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?', value)
                        or Decimal(value) != Decimal(str(passing)) / 1000):
                    raise ValueError('Data pin constraint differs from measured boundary')
    return bounds


def measurement_worker(mode, payload):
    import os
    from pathlib import Path
    import pwd
    import subprocess

    default_python = Path(pwd.getpwuid(os.getuid()).pw_dir)/'LibCharX/.venv/bin/python'
    interpreter = os.environ.get('M02_LIBCHARX_PYTHON') or str(default_python)
    try:
        worker = subprocess.run([interpreter, str(Path(__file__).resolve()), mode],
                                input=json.dumps(payload), capture_output=True, text=True, timeout=60, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError('Unable to run the LibCharX verifier '+mode) from exc
    response = json.loads(worker.stdout)
    if 'mismatch' in response:
        raise ValueError(response['mismatch'])
    return response['measurement']


def replay_release_tables(request, report, views, publication=None):
    from m02_selected_assertion_timing import read_release_table
    result = measurement_worker('--measure-release',request)
    if result != report['measurement']['extractedRelease']:
        raise ValueError('Published release measurement differs from the waveform replay')
    intervals = result['intervalsPs']
    limits = {kind:max(path[kind][1] for path in intervals.values()) for kind in ('recovery','removal')}
    response = dict(passingPs=limits,intervalsPs=intervals,sources=result['evidence'])
    if publication is not None:
        state = measurement_worker('--measure-release-state',dict(request=publication,measurement=report['measurement']))
        for engine,arcs in state['intervals'].items():
            intervals[engine].update(arcs)
        for kind in state['kinds']:
            limits[kind] = max(path[kind][1] for path in intervals.values())
        response['stateEvidence'] = publication['releaseStateEvidence']
        response['stateRuns'] = state['repeatedEndpointRuns']
    for side,view in zip(('selected','direct','independent'),views):
        expected = dict(result['passSeconds'])
        if publication is not None:
            for kind in state['kinds']:
                value = limits[kind] if side=='selected' else intervals['libcharx' if side=='independent' else 'direct'][kind][1]
                expected[kind] = value/1e12
        read_release_table(request,view,dict(passSeconds=expected))
    return response


def native_release_state(request, measurement):
    from m02_release_state_binding import resolve
    from m02_release_state_bracket import verify
    parent,record = resolve(request,measurement)
    proof = read_json(record['source'])
    paths = {'direct':{},'libcharx':{}}
    counts = {}
    for kind,binding in proof['measurements'].items():
        bracket = checked(binding)
        actual = verify(checked(proof['qualification']),parent['asyncControl']['kind'],kind,bracket.parents[2],True)
        if actual!=bracket:
            raise ValueError('Unexpected release-state measurement location')
        data = read_json(binding)
        counts[kind] = sum(len(path['bracket'][key]) for path in data['paths'].values()
                           for key in ('failTrials','passTrials'))
        for engine,side in [('direct','direct'),('libcharx','independent')]:
            bounds = data['paths'][side]['bracket']
            paths[engine][kind] = [round(bounds[k+'CoordinateSeconds']*1e12) for k in ('fail','pass')]
    return dict(intervals=paths,kinds=sorted(proof['measurements']),repeatedEndpointRuns=counts)


def native_clock_state(request, measurement):
    from contextlib import redirect_stdout
    import sys
    from m02_selected_clock_state_windows import replay_export
    if 'releaseStateEvidence' in request:
        from m02_release_state_binding import resolve
        request, _ = resolve(request, measurement)
    bindings = request['clockStateEvidence']
    if not bindings or set(bindings)-{'high','low'} or set(bindings)!=set(measurement['clockState']):
        raise ValueError('Different selected clock polarities')
    parent = {k:v for k,v in request.items() if k!='clockStateEvidence'}
    results = {}
    for level,binding in bindings.items():
        with redirect_stdout(sys.stderr):
            report = replay_export(binding)
        bracket = report['bracket']
        bounds = [bracket['failPs'],bracket['passPs']]
        if (read_json(report['request'])!=parent or report['level']!=level
                or measurement['clockState'][level]!=dict(source=binding,boundsPs=bounds)):
            raise ValueError('Clock measurement differs from the selected request or published endpoints')
        counts = {len(bracket['repeats'][str(width)]) for width in bounds}
        repeats, = counts
        results[level] = dict(source=binding,failPassPs=bounds,repeats=repeats)
    return results


def replay_clock_widths(request, report, pair, views):
    import re
    from decimal import Decimal
    from m02_candidate_clock_widths import verified_clock_bracket
    from support_role_resolver import lib_groups

    source = request['clockWidthEvidence']
    proof = read_json(source)
    master = request['master']
    parent = read_json(proof['request'])
    identity = ('master', 'function', 'pins', 'conditions', 'extractedNetlist', 'models', 'modelSection', 'gds')
    widths = {level: row['openstaPs'] for level, row in proof['bounds'].items()}
    binding = dict(source=source, openstaPs=widths)
    if (not widths or set(widths) - {'high','low'} or proof['master'] != master
            or any(parent[k] != request[k] for k in identity)
            or report['measurement']['clockWidths'] != binding or ('clockWidths' in pair and pair['clockWidths'] != binding)):
        raise ValueError('Clock-width measurement belongs to a different selection')
    brackets = {level: verified_clock_bracket(proof, level, master, request) for level in widths}
    if 'clockStateEvidence' in request or 'clockState' in report['measurement']:
        updated = measurement_worker('--measure-clock-state',dict(request=request,measurement=report['measurement']))
        for level,row in updated.items():
            if level not in brackets:
                raise ValueError('Missing original clock measurement')
            brackets[level] = row
            widths[level] = row['failPassPs'][1]
    for level,bracket in brackets.items():
        fail,passed = bracket['failPassPs']
        bracket['observationWindow'] = pulse_window(request,dict(failPs=fail,passPs=passed),level)
    for view in views:
        if re.findall(r'\btime_unit\s*:\s*"([^"]+)"\s*;', view) != ['1ns']:
            raise ValueError('Clock-width time unit differs')
        clock = lib_groups(lib_groups(view, 'cell')[master], 'pin')[request['pins']['CLK']]
        for level in ('high','low'):
            values = re.findall(r'\bmin_pulse_width_' + level + r'\s*:\s*([^;]+);', clock)
            if level in widths and len(values) == 1 and re.fullmatch(r'[+\-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?', values[0].strip()):
                if Decimal(values[0].strip()) == Decimal(str(widths[level])) / 1000:
                    continue
            if level in widths or values:
                raise ValueError('Published clock width differs from the repeated passing endpoint')
    return brackets


def replay_quiet_tables(request, evidence, selected):
    from dff_producer import require
    from m02_7t_dff_catalog import load
    from m02_read_selected_dff_leakage import selected_tables
    from m02_verify_dff_quiet_leakage import integrated_power
    from m02_selected_dff_quiet_views import measured_rows
    from m02_plan_dff_measurements import event_request_changed
    from m02_dff_quiet_leakage import bench, observed, quiet_states, state_id
    measured = load(request['selectedQuietEvidence'])
    watts = {'direct':{}, 'independent':{}}
    if 'progress' in measured:
        progress = load(measured['progress'])
        identity = load(progress['inputs'])
        parent = load(identity['request'])
        event_loads = load(request['fullEventLoadEvidence'])
        timing = load(event_loads['timingRequest'])
        expected = dict(timing, fullEventLoadEvidence=request['fullEventLoadEvidence'],
                        selectedQuietEvidence=request['selectedQuietEvidence'])
        if 'clockWidthEvidence' in event_loads:
            expected['clockWidthEvidence'] = event_loads['clockWidthEvidence']
        additions = {'extractedDataEvidence','extractedClockEvidence','extractedAssertionEvidence'}
        require(request==expected and parent=={k:v for k,v in timing.items() if k not in additions},
                'Different selected timing or leakage acquisition request')
        states = {state_id(s):s for s in quiet_states('rising_'+request['asyncControl']['kind']+'_dff',0)}
        require(identity['physical']==request['extractedNetlist'] and states.keys()==measured['states'].keys()
                and measured['states']==progress['states'] and not progress['errors'] and not progress['pending'],
                'Incomplete selected leakage measurement')
        for key,state in states.items():
            row = measured['states'][key]
            require(state==row['state'],'Different quiet-state assignment')
            for side,stimulus,field in [('direct','direct','watts'),('independent','alternate','alternateWatts')]:
                capture = load(row[stimulus])
                obs = capture['observation']
                deck = checked(obs['deck'])
                require(deck.read_text()==bench(parent,state,stimulus=='alternate') and observed(parent,state,deck.parent)==obs,
                        'Different quiet-state stimulus or waveform')
                value = integrated_power(checked(obs['wave']),parent['conditions']['vddV'])
                require(value==row[field]==capture['integratedWatts'] and abs(obs['watts']-value)<=.001*value,
                        'Quiet-state power differs from integrated current')
                watts[side][key] = value
    else:
        inventory = load(measured['inputs'])
        cell = inventory['cells'][request['function']]
        parent = load(cell['request'])
        event_request_changed(parent,request)
        release = load(load(inventory['qualification'])['releaseReadback'])
        require(cell['master']==request['master'] and release['cells'][request['master']]['template']==cell['request'],
                'Different released DFF leakage request')
        for side,stimulus in [('direct','direct'),('independent','alternate')]:
            rows = measured_rows(parent,measured['cells'][request['function']],stimulus)
            watts[side] = {key:value for key,(_,value) in rows.items()}
    comparison = load(evidence['pathComparison'])
    require(comparison['selectedQuiet']==dict(source=request['selectedQuietEvidence'],watts=watts),
            'Published quiet-state measurements differ from the waveform replay')
    for side in ('direct','independent'):
        view = evidence[side+'Liberty']
        require(view['sha256']==comparison['views'][side]['sha256'],'Different published leakage view')
        selected_tables(request,checked(view),watts[side])
    selected_tables(request,checked(selected),watts['direct'])
    differences = {state:abs(value-watts['independent'][state])/max(value,watts['independent'][state])
                   if max(value,watts['independent'][state]) else 0.
                   for state,value in watts['direct'].items()}
    require(len(differences)==12 and all(value<=.05 for value in differences.values()),
            'Incomplete or inconsistent selected DFF quiet measurements')
    return watts,differences


def selected_dff_energy(workflow_inputs, ids, selected_ref, condition):
    """Replay event-table values on both published paths for the selected work point."""
    from m02_dff_full_power_view import extend
    from m02_ibex_dff_power import verify_independent_energy
    from m02_read_selected_dff_events import table_values

    cells = {cell['workflowId']: cell for cell in read_json(workflow_inputs)['cells']}
    if not isinstance(ids, list) or not ids or len(set(ids)) != len(ids) or not set(ids) <= cells.keys():
        raise ValueError('Invalid DFF event-power workflow selection')
    selected = checked(selected_ref).read_text()
    proofs = []
    for key in ids:
        cell = cells[key]
        master, evidence = cell['masterName'], cell['evidence']
        report = read_json(evidence['characterization'])
        request = read_json(report['request'])
        pair = read_json(evidence['pathComparison'])
        source = request['fullEventLoadEvidence']
        if (cell.get('pairedEventPower') is not True or report['master'] != master or request['master'] != master
                or pair['master'] != master or pair['requestSha256'] != report['request']['sha256']
                or pair['loadEvidenceSha256'] != source['sha256']
                or report['measurement'].get('selectedEventPower') != dict(source=source, events=36, path='direct')
                or pair['views']['direct']['sha256'] != evidence['directLiberty']['sha256']
                or pair['views']['independent']['sha256'] != evidence['independentLiberty']['sha256']
                or request['conditions']['corner'] != condition['processCorner']
                or request['conditions']['vddV'] != condition['vddV'] or condition['vssV'] != 0
                or request['conditions']['temperatureC'] != condition['temperatureC']):
            raise ValueError('DFF event-power workflow or operating point differs')
        publication = request if 'releaseStateEvidence' in request else None
        from m02_release_state_binding import resolve
        request,_ = resolve(request,report['measurement'])
        clock_request = request
        pulse_request = {key:value for key,value in request.items() if key!='clockStateEvidence'}
        data_request = {key:value for key,value in pulse_request.items() if key != 'asyncStateEvidence'}
        request = {key:value for key,value in data_request.items() if key != 'stateDataEvidence'}
        data = json.loads(checked(source).read_text())['cells'][master]
        direct = checked(evidence['directLiberty']).read_text()
        rendered, _, _, ledger = extend(direct, request, data, 'direct')
        expected = table_values(rendered, request, paired=False)
        if (len(ledger) != 36 or {event: row['joules'] for event,row in ledger.items()} != pair['pathRecords']['direct']
                or table_values(selected, request, paired=False) != expected
                or table_values(direct, request, paired=False) != expected):
            raise ValueError('Selected DFF energy table differs from measured events')
        independent = checked(evidence['independentLiberty']).read_text()
        verify_independent_energy(independent, request, data, pair, ledger)
        quiet = {}
        if request.get('selectedQuietEvidence'):
            try:
                watts, differences = replay_quiet_tables(request,evidence,selected_ref)
            except (KeyError, ValueError, TypeError, OSError) as exc:
                raise QuietLeakageMismatch(str(exc)) from exc
            quiet = dict(states=len(differences),maximumWatts=max(watts['direct'].values()),
                         maxRelativeDifference=max(differences.values()),source=request['selectedQuietEvidence'])
        timing = {}
        try:
            timing['inputLoadsPf'] = replay_input_loads(request, report, data, (selected, direct, independent))
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise InputLoadMismatch(str(exc)) from exc
        if any(key in request for key in ('selectedAssertionEvidence','wideAssertionEvidence','extractedAssertionEvidence')):
            try:
                timing['asyncAssertion'] = replay_assertion(request, report, data, (selected, direct, independent))
            except (KeyError, ValueError, TypeError, OSError) as exc:
                raise AssertionTimingMismatch(str(exc)) from exc
        if request.get('extractedDataEvidence'):
            try:
                timing['dataSetupHoldPs'] = replay_data_tables(data_request, report, (selected, direct, independent))
            except (KeyError, ValueError, TypeError, OSError) as exc:
                raise DataTimingMismatch(str(exc)) from exc
        if request.get('pairedClockEvidence') or request.get('extractedClockEvidence'):
            try:
                clock = replay_clock_output(request, report, checked(selected_ref))
                for view in (selected, direct, independent):
                    verify_clock_output_table(request, clock, view)
                timing['clockOutput'] = clock
            except (KeyError, ValueError, TypeError, OSError) as exc:
                raise ClockOutputMismatch(str(exc)) from exc
        if request.get('extractedPulseEvidence'):
            try:
                pulse = replay_async_pulse(pulse_request, report)
                for view in (selected, direct, independent):
                    verify_async_pulse_table(request, pulse, view)
                timing['asyncLowPulse'] = dict(pulse,observationWindow=pulse_window(request,pulse))
            except (KeyError, ValueError, TypeError, OSError) as exc:
                raise AsyncPulseMismatch(str(exc)) from exc
        if request.get('clockWidthEvidence'):
            try:
                timing['clockPulseWidths'] = replay_clock_widths(clock_request, report, pair, (selected, direct, independent))
            except (KeyError, ValueError, TypeError, OSError) as exc:
                raise ClockWidthMismatch(str(exc)) from exc
        if set(request.get('releaseEvidence', {})) == {'direct','libcharx'}:
            try:
                timing['asyncRelease'] = replay_release_tables(request, report, (selected, direct, independent),publication)
            except (KeyError, ValueError, TypeError, OSError) as exc:
                raise ReleaseMismatch(str(exc)) from exc
        proofs.append(dict(master=master, workflow=key, events=len(ledger), comparison=evidence['pathComparison'],
                           maxRelativeDifference=max(pair['relativeDifferences'].values()), selectedLiberty=selected_ref, **timing, **(dict(quietLeakage=quiet) if quiet else {})))
    return proofs


if __name__ == '__main__':
    import sys
    if sys.argv[1:] in (['--measure-async-state'],['--measure-clock-state'],['--measure-release-state']):
        payload = json.load(sys.stdin)
        try:
            verify = {'--measure-clock-state':native_clock_state,'--measure-async-state':native_async_state,
                      '--measure-release-state':native_release_state}[sys.argv[1]]
            response = dict(measurement=verify(payload['request'],payload['measurement']))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            response = dict(mismatch=str(exc))
        print(json.dumps(response))
        sys.exit(0)
    if sys.argv[1:] == ['--measure-release']:
        from m02_selected_assertion_timing import measured_release
        try:
            response = dict(measurement=measured_release(json.load(sys.stdin)))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            response = dict(mismatch=str(exc))
        print(json.dumps(response))
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('registry','admission','plan'):
        parser.add_argument(name, type=json.loads)
    args = parser.parse_args()
    registry = read_json(args.registry)
    admission = read_json(args.admission)
    plan = read_json(args.plan)
    if admission['plan'] != args.plan:
        raise ValueError('Event-power admission selects a different plan')
    selected = plan['branches']['treatment']['liberty']
    if admission['branches']['treatment']['liberty'] != selected:
        raise ValueError('Event-power library differs from admission')
    inputs = registry.get('workflowInputs')
    ids = []
    if inputs:
        for cell in read_json(inputs)['cells']:
            if cell.get('pairedEventPower') and read_json(cell['evidence']['characterization'])['measurement'].get('selectedEventPower'):
                ids.append(cell['workflowId'])
    try:
        proofs = selected_dff_energy(inputs, ids, selected, admission['scope']['condition']) if ids else []
    except ClockOutputMismatch as exc:
        print(json.dumps(dict(status='mismatch', measurement='clockOutput', reason=str(exc))))
    except AsyncPulseMismatch as exc:
        print(json.dumps(dict(status='mismatch', measurement='asyncLowPulse', reason=str(exc))))
    except AssertionTimingMismatch as exc:
        print(json.dumps(dict(status='mismatch', measurement='asyncAssertion', reason=str(exc))))
    except InputLoadMismatch as exc:
        print(json.dumps(dict(status='mismatch', measurement='inputLoad', reason=str(exc))))
    except DataTimingMismatch as exc:
        print(json.dumps(dict(status='mismatch', measurement='dataSetupHold', reason=str(exc))))
    except ReleaseMismatch as exc:
        print(json.dumps(dict(status='mismatch', measurement='asyncRelease', reason=str(exc))))
    except ClockWidthMismatch as exc:
        print(json.dumps(dict(status='mismatch', measurement='clockPulseWidth', reason=str(exc))))
    except QuietLeakageMismatch as exc:
        print(json.dumps(dict(status='mismatch', measurement='staticLeakage', reason=str(exc))))
    except (KeyError, ValueError, TypeError, OSError) as exc:
        print(json.dumps(dict(status='mismatch', measurement='eventEnergy', reason=str(exc))))
    else:
        print(json.dumps(dict(status='checked', proofs=proofs)))
