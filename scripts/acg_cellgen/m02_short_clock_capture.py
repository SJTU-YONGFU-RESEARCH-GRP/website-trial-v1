"""Bracket low-pulse capture below the formal observation floor on a selected DFF."""
import argparse
from pathlib import Path

from dff_producer import crossings, require, verify
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_selected_clock_state_windows import clock_times, measure, report_clock_windows
from sequential_latch_capacitance_v1 import window


def classify(path, width, role, side, supply, ground, gap):
    require(path['formalStatus'] == 'inconclusive' and path['reason'] == 'clock_low_hold window does not fit',
            'Expected a pulse below the formal low-clock observation floor')
    before, after = (path['windows'][key] for key in ('before', 'after'))
    require(all(before['pins'].values()) and all(value for pin, value in after['pins'].items() if pin != 'Q'),
            'Input or initialization windows differ')
    start, after_stop = clock_times(role, 'low', width, side)
    rows = [list(map(float, line.split())) for line in checked(path['waveform']).read_text().splitlines()]
    plateau = window(rows, (start+10)*1e-12, (start+width-10)*1e-12, gap)
    low, high = ground + .2*(supply-ground), ground + .8*(supply-ground)
    # Q must remain at its initial low state until the rising capture edge.
    require(all(q <= low and clk <= low and control >= high and data >= high
                for _, q, clk, control, data in plateau), 'Unexpected low plateau or input polarity')
    qmin, qmax = after['rangesVolts']['Q']
    state = 'captured' if qmin >= high else 'held-low' if qmax <= low else 'unresolved'
    response = window(rows, (start+width-10)*1e-12, after_stop*1e-12, gap)
    middle = (ground+supply)/2
    clock_rises = crossings(response, 2, middle, True)
    require(len(clock_rises) == 1 and abs(clock_rises[0]*1e12 - (start+width)) < .02
            and not crossings(response, 2, middle, False),
            'Additional or missing clock edge before capture readback')
    require(all(row[3] >= high for row in response),
            'Asynchronous control asserted during capture readback')
    require(all(row[4] >= high for row in response),
            'Data changed during rising capture readback')
    rises = crossings(response, 1, middle, True)
    falls = crossings(response, 1, middle, False)
    if falls or (state=='held-low' and rises) or (state=='captured' and
            (len(rises)!=1 or rises[0] < clock_rises[0])):
        state = 'unresolved'
    # Report latency only for an unambiguous rising capture. A held-low
    # result describes the measured interval through the last readback sample.
    return dict(outcome=state, afterQVolts=[qmin,qmax], plateauSamples=len(plateau),
                clockToQPs=(rises[0]-clock_rises[0])*1e12 if state=='captured' else None,
                observedAfterClockPs=(response[-1][0]-clock_rises[0])*1e12,
                waveform=path['waveform'],formalStatus=path['formalStatus'])


def observed_bounds(samples, side):
    failures = [width for width, sample in samples.items() if sample['paths'][side]['outcome']=='held-low']
    captures = [width for width, sample in samples.items() if sample['paths'][side]['outcome']=='captured']
    lo, hi = max(failures,default=None), min(captures,default=None)
    require(lo is None or hi is None or lo<hi, 'Observed capture outcomes are nonmonotonic')
    return dict(heldLowPs=lo,capturedPs=hi)


def expand_endpoints(sample, lower, upper, ceiling):
    """Re-measure the selected seed interval and grow each missing side on the integer grid."""
    step = upper-lower
    def extend(width, limit, outcome, direction):
        stride = step
        while not all(path['outcome']==outcome for path in sample(width).values()) and width!=limit:
            width += direction * min(stride, abs(limit-width))
            stride *= 2
        return width
    return extend(lower,25,'held-low',-1), extend(upper,ceiling,'captured',1)


def scan(qualification, archive, role, lower, upper, tolerance, replay, *, archived_widths=()):
    discovery = {}
    from m02_clock_state_delivery import clock_observation_floor
    ceiling = clock_observation_floor(role,'low')-1
    if lower is None and upper is None:
        from m02_candidate_clock_widths import verified_clock_bracket
        web = read(qualification)
        release = load(web['releaseReadback'])
        cell, = [row for row in release['cells'].values() if load(row['template'])['asyncControl']['kind']==role]
        request = load(cell['template'])
        source = request['clockWidthEvidence']
        require(cell['clockWidths']['source']==source, 'Clock seed evidence differs from the selected library')
        bracket = verified_clock_bracket(load(source),'low',request['master'],request)
        lower, upper = bracket['failPassPs']
        discovery = dict(seedEvidence=source, selectedSeedsPs=[lower,upper], maximumDiagnosticWidthPs=ceiling)
    require(lower is not None and upper is not None and 25 <= lower < upper <= ceiling and tolerance > 0, 'Invalid sub-floor scan bounds')
    samples = {}
    def sample(width, *, archived=False):
        if width not in samples:
            measurement = measure(qualification,archive,role,'low',[width],False,replay or archived)
            result = read(measurement)
            request = load(result['request'])
            paths = report_clock_windows(measurement,role)['widths'][str(width)]
            conditions = request['conditions']
            samples[width] = dict(measurement=ref(measurement), paths={
                side: classify(paths[side],width,role,side,conditions['vddV'],0,
                               result['windowPolicy']['maximumSampleGapSeconds']) for side in paths})
        return samples[width]['paths']
    for width in archived_widths:
        require(25 <= width <= ceiling, 'Archived width outside diagnostic range')
        sample(width, archived=True)
    prior = [observed_bounds(samples, side) for side in ('direct', 'independent')]
    if discovery and all(b['heldLowPs'] is not None and b['capturedPs'] is not None for b in prior):
        lower = min(b['heldLowPs'] for b in prior)
        upper = max(b['capturedPs'] for b in prior)
    if discovery:
        lower, upper = expand_endpoints(sample,lower,upper,ceiling)
        discovery['testedEndpointsPs'] = [lower,upper]
    lower_states, upper_states = sample(lower), sample(upper)
    bounds = {}
    for side in ('direct','independent'):
        separated = lower_states[side]['outcome']=='held-low' and upper_states[side]['outcome']=='captured'
        if not separated and discovery:
            continue
        require(separated,'Endpoints do not separate a retained low output from a captured high output')
        lo, hi = lower, upper
        if archived_widths:
            bound = observed_bounds(samples,side)
            lo, hi = bound['heldLowPs'], bound['capturedPs']
        while hi-lo > tolerance:
            middle = (lo+hi)//2
            status = sample(middle)[side]['outcome']
            if status=='unresolved':
                break
            if status=='captured':
                hi = middle
            else:
                lo = middle
    # Each stimulus measures both paths, including widths chosen by the other search.
    for side in ('direct','independent'):
        bound = observed_bounds(samples,side)
        lo, hi = bound['heldLowPs'], bound['capturedPs']
        bounds[side] = dict(bound,withinTolerance=lo is not None and hi is not None and hi-lo<=tolerance)
    return dict(**discovery, captureTimingSchemaVersion=1, qualification=ref(qualification), role=role, requestedTolerancePs=tolerance,
                diagnosticBounds=bounds, samples=samples)


def published_width_files(folder, candidate):
    """Index ordinary single- and multi-width measurements, preferring single-width receipts."""
    files = {}
    prefix = candidate+'-'
    for path in sorted(folder.glob(prefix+'*.json'),key=lambda p:(len(p.name),p.name)):
        fields = path.stem[len(prefix):].split('-')
        if all(value.isascii() and value.isdecimal() for value in fields):
            for value in fields:
                files.setdefault(int(value),path)
    return files


def summarize_existing(qualification, archive, role, lower, upper, included=None, *, recorded=None):
    """Inspect only atomically published trials, including those of a live scan."""
    from m02_dff_pex_event import source_case
    from m02_selected_clock_state_windows import acquire, observation_floor
    from sequential_bridge_contract import expected_metrics
    case, _ = source_case({'set':0,'reset':16}[role])
    contract = load(case)['entry']['contract']
    metric, = [m for m in expected_metrics(contract).values() if m['identity']=='pulse_C_low']
    floor = observation_floor(metric)
    require(25 <= lower < upper < floor, 'Requested interval must lie below the observation floor')
    web = read(qualification)
    release = load(web['releaseReadback'])
    require(release['coordinate']==web['coordinate'] and
            release['liberty']==load(web['plan'])['branches']['treatment']['liberty'],
            'Selected library differs')
    cell, = [c for c in release['cells'].values() if load(c['template'])['asyncControl']['kind']==role]
    request = load(cell['template'])
    for field in ('modelEntry','models','extractedNetlist','gds'):
        verify(request[field])
    folder = archive/cell['template']['sha256']/'low'
    samples = {}
    files = published_width_files(folder,web['candidate'])
    widths = range(lower, upper+1) if included is None else included
    for width in widths:
        require(lower <= width <= upper, 'Archived width outside requested interval')
        path = files.get(width)
        if recorded is not None:
            path = checked(recorded[str(width)]['measurement'])
            prefix = web['candidate']+'-'
            fields = path.stem.removeprefix(prefix).split('-')
            require(path.parent == folder and path.suffix == '.json' and path.stem.startswith(prefix)
                    and all(v.isascii() and v.isdecimal() for v in fields) and str(width) in fields,
                    'Archived receipt is outside this selected measurement')
        if path is None:
            require(included is None, 'Published clock measurement is missing')
            continue
        measurement = read(path)
        require(measurement['request']==cell['template'] and measurement['qualification']==ref(qualification)
                and measurement['candidate']==web['candidate'] and measurement['level']=='low'
                and measurement['selectedLiberty']==release['liberty']
                and measurement['windowPolicy']==metric['windowPolicy'],
                'Saved measurement belongs to different clock inputs')
        windows = report_clock_windows(path,role)['widths'][str(width)]
        states = {}
        for side, observed in windows.items():
            rebuilt = acquire(request,metric,'low',width,side,folder/str(width)/'0'/side,True)
            require(rebuilt==measurement['probes'][str(width)][side], 'Trial differs from selected stimulus')
            states[side] = classify(observed,width,role,side,request['conditions']['vddV'],0,
                                    metric['windowPolicy']['maximumSampleGapSeconds'])
        samples[width] = dict(measurement=ref(path),paths=states)
    bounds = {side:observed_bounds(samples,side) for side in ('direct','independent')}
    return dict(captureTimingSchemaVersion=1,qualification=ref(qualification),role=role,requestedRangePs=[lower,upper],contractCase=case,
                stateWindowPolicy=metric['windowPolicy'],shortestObservablePs=floor,
                diagnosticBounds=bounds,samples=samples)


def apply_scan_tolerance(result, tolerance):
    require(type(tolerance) is int and tolerance > 0, 'Invalid capture scan tolerance')
    result['requestedTolerancePs'] = tolerance
    for bound in result['diagnosticBounds'].values():
        lo, hi = bound['heldLowPs'], bound['capturedPs']
        bound['withinTolerance'] = lo is not None and hi is not None and hi-lo <= tolerance


def verify_archived_scan(archived, result):
    import json
    rebuilt = json.loads(json.dumps(result))
    if 'captureTimingSchemaVersion' not in archived:
        # Older scans retained the waveform but omitted the two derived timing fields.
        rebuilt.pop('captureTimingSchemaVersion')
        for sample in rebuilt['samples'].values():
            for path in sample['paths'].values():
                del path['clockToQPs'], path['observedAfterClockPs']
    require(archived==rebuilt, 'Archived diagnostic scan differs')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('archive',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('role',choices=['set','reset'])
    parser.add_argument('lower',type=int,nargs='?',help='Omit both bounds to discover the rising transition from the selected library')
    parser.add_argument('upper',type=int,nargs='?')
    parser.add_argument('--tolerance-ps',type=int,default=8)
    parser.add_argument('--verify-only',action='store_true')
    parser.add_argument('--summarize-existing',action='store_true',help='Read completed widths without starting simulations or waiting on an active scan')
    args = parser.parse_args()
    if (args.lower is None) != (args.upper is None) or (args.summarize_existing and args.lower is None):
        parser.error('supply both bounds for a bounded scan or archive summary')
    if args.summarize_existing:
        archived = read(args.output) if args.verify_only else {}
        recorded = archived.get('samples')
        included = list(map(int,recorded)) if recorded is not None else None
        result = summarize_existing(args.qualification.resolve(),args.archive.resolve(),args.role,
                                    args.lower,args.upper,included,recorded=recorded)
        if 'requestedTolerancePs' in archived:
            apply_scan_tolerance(result,args.tolerance_ps)
    else:
        result = scan(args.qualification.resolve(),args.archive.resolve(),args.role,args.lower,args.upper,
                  args.tolerance_ps,args.verify_only)
    if args.verify_only:
        verify_archived_scan(read(args.output),result)
    else:
        save(args.output,result)
    print(result['diagnosticBounds'])
    if 'testedEndpointsPs' in result and not all(b['withinTolerance'] for b in result['diagnosticBounds'].values()):
        raise SystemExit(3)
