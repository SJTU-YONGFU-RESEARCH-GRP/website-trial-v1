"""Publish clock measurements for the two selected DFFs as one library and web candidate."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import read, ref, load
from m02_async_state_campaign import bind_coordinate, deliver
from m02_ibex_finish_from_floorplan import checked, save
from m02_stage_clock_state_product import stage


class UnresolvedClockScan(ValueError):
    """A valid measurement finished without a publishable boundary."""


def clock_metric(role, level):
    from m02_dff_pex_event import read_sources
    from sequential_bridge_contract import expected_metrics
    contract = read_sources({'reset':16,'set':0}[role])[0]['contract']
    metric, = [m for m in expected_metrics(contract).values() if m['identity']=='pulse_C_'+level]
    return metric


def clock_observation_floor(role, level):
    from m02_selected_clock_state_windows import observation_floor
    return observation_floor(clock_metric(role, level))


def next_clock_width(proof, floor, upper_widths):
    bracket = proof['bracket']
    if bracket['status']!='unbracketed' and not (
            bracket['status']=='unresolved' and bracket.get('reason')=='disagreement'):
        return None
    probes = {int(w):[row[s]['status'] for s in ('direct','independent')]
              for w,row in proof['probes'].items()}
    if not probes or any(v not in ('fail','pass') for row in probes.values() for v in row):
        return None
    for i in (0,1):
        sequence = [probes[w][i] for w in sorted(probes)]
        if sequence!=sorted(sequence):
            return None
    if ['fail','fail'] not in probes.values():
        # With monotone paths, a pass at the observation floor rules out a common failure above it.
        return floor if min(probes)>floor else None
    if ['pass','pass'] not in probes.values():
        return next((w for w in upper_widths if w>max(probes)),None)
    return None


def measure_high_pair(release, qualification, widths, low_widths=None, *, replay=False, selected_low=False):
    from m02_selected_clock_state_windows import measure
    seeds = sorted(set(widths))
    if len(seeds)<2 or any(w<25 or w>4500 for w in seeds):
        raise ValueError('Supply at least two distinct high clock scan widths between 25 and 4500 ps')
    low_seeds = sorted(set(low_widths or []))
    if low_widths is not None and (len(low_seeds)<2 or any(w<25 or w>2900 for w in low_seeds)):
        raise ValueError('Supply at least two distinct low-pulse scan widths between 25 and 2900 ps')
    web = read(qualification)
    rows = load(web['releaseReadback'])['cells']
    requests = [load(row['template']) for row in rows.values()]
    if (len(requests)!=2 or {r['asyncControl']['kind'] for r in requests}!={'reset','set'}
            or any('asyncStateEvidence' not in r or 'clockStateEvidence' in r or 'releaseStateEvidence' in r for r in requests)
            or any(check['status']=='mismatch' for check in web['checks'])):
        raise ValueError('Expected a qualified pair with measured asynchronous pulses before its first clock update')
    work = release/'web-selected-event-power-v1/clock-state-probes'
    manifests = []
    unresolved = []
    for role in ('reset','set'):
        floor = clock_observation_floor(role,'high')
        widths = sorted({max(seed,floor) for seed in seeds})
        report = measure(qualification,work,role,'high',widths,True,replay,export_if_verified=True)
        proof = read(report)
        while True:
            extra = next_clock_width(proof, floor, (2900, 4500))
            if extra is None:
                break
            widths = sorted([*widths,extra])
            report = measure(qualification,work,role,'high',widths,True,replay,export_if_verified=True)
            proof = read(report)
        if proof['bracket']['status']=='verified':
            manifests.append(report.parent/(report.stem+'-views')/'manifest.json')
        else:
            unresolved.append(f'high clock scan for {role} ({report})')
    if low_seeds or selected_low:
        try:
            manifests.extend(measure_low_pair(qualification,work,None if selected_low else low_seeds,
                                              replay=replay,require_verified=True))
        except UnresolvedClockScan as error:
            unresolved.append(str(error))
    if unresolved:
        raise UnresolvedClockScan('Unresolved clock measurements: '+', '.join(unresolved))
    return manifests


def capture_levels(wave, width, max_sample_gap):
    """Locate the selected low pulse, then retain samples only around its two Q windows."""
    from math import isfinite
    from sequential_latch_capacitance_v1 import window
    from dff_producer import crossings, require
    previous = None
    last_fall = None
    matched_rise = None
    edges = []
    with wave.open() as stream:
        for line in stream:
            row = tuple(map(float,line.split()))
            require(len(row) >= 3 and all(map(isfinite,row)) and (previous is None or previous[0] < row[0]),
                    'Invalid selected capture waveform')
            if previous is not None:
                segment = (previous,row)
                if previous[2] > .9 >= row[2]:
                    last_fall = crossings(segment,2,.9,False)[0]*1e12
                if previous[2] < .9 <= row[2]:
                    rise = crossings(segment,2,.9,True)[0]*1e12
                    if matched_rise is not None:
                        edges.append((matched_rise,rise))
                    matched_rise = rise if last_fall is not None and abs(rise-last_fall-width)<.04 else None
            previous = row
        require(previous is not None,'Invalid selected capture waveform')
        require(len(edges)==1,'Cannot identify the selected capture pulse')
        bounds = [((edge-120)*1e-12,(edge-20)*1e-12) for edge in edges[0]]
        groups = [[],[]]
        previous = None
        stream.seek(0)
        for line in stream:
            row = tuple(map(float,line.split()[:2]))
            if previous is not None:
                for (start,end), group in zip(bounds,groups):
                    if previous[0] <= end and row[0] >= start:
                        if not group:
                            group.append(previous)
                        group.append(row)
            if row[0] > bounds[-1][1]:
                break
            previous = row
    levels = []
    for (start,end), group in zip(bounds,groups):
        require(bool(group),'Actual waveform does not cover capture window')
        samples = window(group,start,end,max_sample_gap)
        low, high = min(r[1] for r in samples), max(r[1] for r in samples)
        require(high <= .36 or low >= 1.44,'Unresolved output level at the selected capture endpoint')
        levels.append(int(low >= 1.44))
    require(levels[0] != levels[1], 'Passing capture did not change the stored bit')
    return tuple(levels)


def capture_transition(bracket, max_sample_gap):
    """Read Q before and after the passing low pulse on both archived paths."""
    from dff_producer import require
    width = bracket['failPassPs'][1]
    repeats = load(bracket['source'])['endpointRepeats'][str(width)]
    observed = set()
    for pair in repeats:
        if 'path' in pair:
            comparison = load(pair)
            trials = (load(comparison['inputs']['trial']), comparison)
        else:
            trials = (load(pair['direct']), load(pair['independent']))
        for trial in trials:
            observed.add(capture_levels(checked(trial['waveform']),width,max_sample_gap))
    require(len(observed) == 1, 'Passing capture directions disagree')
    return list(observed.pop())


def selected_short_capture_summary(qualification, work, role, floor, template, candidate):
    from m02_short_clock_capture import published_width_files, summarize_existing
    folder = work/template['sha256']/'low'
    widths = [w for w in published_width_files(folder,candidate) if 25 <= w < floor]
    if len(widths)>=2:
        return summarize_existing(qualification, work, role, min(widths), max(widths), sorted(widths))
    return None


def selected_short_capture_message(qualification, work, role, floor, template, candidate):
    """Describe measured rising capture when older endpoints used the opposite transition."""
    try:
        snapshot = selected_short_capture_summary(qualification, work, role, floor, template, candidate)
        if snapshot is None:
            return ''
    except (ValueError, OSError, KeyError) as error:
        return f', selected rising-capture diagnostic could not be verified: {error}'
    bounds = snapshot['diagnosticBounds']
    pairs = [(bounds[s]['heldLowPs'],bounds[s]['capturedPs']) for s in ('direct','independent')]
    if any(lo is None or hi is None for lo,hi in pairs):
        return ''
    return (f", selected rising-capture diagnostic held-low/high endpoints "
            f"direct {pairs[0][0]}/{pairs[0][1]} ps, independent {pairs[1][0]}/{pairs[1][1]} ps")


def measure_low_pair(qualification,work,widths,*,replay=False,require_verified=False,diagnostic_tolerance=None,
                     diagnostic_role=None):
    from m02_selected_clock_state_windows import measure
    qualification_ref = ref(qualification)
    web = load(qualification_ref)
    if any(check['status']=='mismatch' for check in web['checks']):
        raise ValueError('Correct the web candidate mismatch before scanning clock pulses')
    templates = {}
    seeds_by_role = {}
    capture_bounds = {}
    for cell in load(web['releaseReadback'])['cells'].values():
        request = load(cell['template'])
        role = request['asyncControl']['kind']
        if role in templates:
            raise ValueError('Ambiguous selected low-clock measurement')
        templates[role] = cell['template']
        if widths is None:
            from m02_candidate_clock_widths import verified_clock_bracket
            if cell['clockWidths']['source'] != request['clockWidthEvidence']:
                raise ValueError('Ambiguous selected low-clock measurement')
            bracket = verified_clock_bracket(load(request['clockWidthEvidence']), 'low', request['master'], request)
            capture_bounds[role] = bracket
            seeds_by_role[role] = bracket['failPassPs']
    if set(templates) != {'reset','set'}:
        raise ValueError('Expected both selected clock roles')

    def scan(role, scan_widths):
        report = ref(measure(qualification,work,role,'low',scan_widths,True,replay,
                             probe_floor=True,export_if_verified=True))
        proof = load(report)
        if (proof['qualification'] != qualification_ref or proof['candidate'] != web['candidate']
                or proof['request'] != templates[role] or proof['level'] != 'low'):
            raise ValueError(f'Low clock report does not match selected {role} request')
        return report,proof

    if widths is None:
        scan_name = 'low-selected-endpoints.json'
        if diagnostic_tolerance is not None:
            scan_name = f"low-selected-{diagnostic_role or 'both'}-diagnostic-{diagnostic_tolerance}ps.json"
        selection = dict(selectedSeedsPs=seeds_by_role)
    else:
        seeds = sorted(set(widths))
        seeds_by_role = dict(reset=seeds,set=seeds)
        scan_name = 'low-'+'-'.join(map(str,seeds))+'.json'
        selection = dict(seedsPs=seeds)
    if any(len(seeds)<2 or any(w<25 or w>2900 for w in seeds) for seeds in seeds_by_role.values()):
        raise ValueError('Supply at least two distinct low-pulse scan widths between 25 and 2900 ps')
    manifests = []
    results = {}
    for role,low_seeds in seeds_by_role.items():
        floor = clock_observation_floor(role,'low')
        scan_widths = sorted({max(width,floor) for width in low_seeds})
        report,proof = scan(role,scan_widths)
        while (extra := next_clock_width(proof, floor, (2900,))) is not None:
            scan_widths = sorted([*scan_widths, extra])
            report,proof = scan(role,scan_widths)
        row = dict(measurement=report,status=proof['bracket']['status'])
        if scan_widths!=low_seeds:
            row['unobservableSeedsPs'] = [width for width in low_seeds if width<floor]
            row['scanSeedsPs'] = scan_widths
        if row['status']=='verified':
            path = checked(report)
            row['export'] = ref(path.parent/(path.stem+'-views')/'manifest.json')
            manifests.append(checked(row['export']))
        elif 'observationLimit' in proof:
            row.update(proof['observationLimit'])
            if role in capture_bounds and capture_bounds[role]['failPassPs'][1] < floor:
                row['captureOnlyBracket'] = capture_bounds[role]
                row['reasonCode'] = 'capture-bracket-below-state-window'
                metric = clock_metric(role, 'low')
                row['captureOutputLevels'] = capture_transition(
                    capture_bounds[role], metric['windowPolicy']['maximumSampleGapSeconds'])
                row['requiredOutputLevels'] = [metric[phase]['Q'] for phase in ('before','after')]
                selected_role = diagnostic_role is None or role == diagnostic_role
                if diagnostic_tolerance is not None and selected_role and row['requiredOutputLevels'] == [0,1]:
                    from m02_short_clock_capture import apply_scan_tolerance, scan as scan_short_capture
                    trial = selected_short_capture_summary(qualification,work,role,floor,templates[role],web['candidate'])
                    if trial is None or not all(
                            b['heldLowPs'] is not None and b['capturedPs'] is not None
                            and b['capturedPs']-b['heldLowPs']<=diagnostic_tolerance
                            for b in trial['diagnosticBounds'].values()):
                        archived_widths = sorted(map(int,trial['samples'])) if trial else ()
                        scan_short_capture(qualification,work,role,None,None,diagnostic_tolerance,replay,
                                           archived_widths=archived_widths)
                        trial = selected_short_capture_summary(qualification,work,role,floor,templates[role],web['candidate'])
                        if trial is None:
                            raise ValueError('No selected diagnostic measurements after scan')
                    apply_scan_tolerance(trial, diagnostic_tolerance)
                    folder = work/web['coordinate']/web['candidate']
                    folder.mkdir(parents=True,exist_ok=True)
                    path = folder/f'{role}-rising-capture-{diagnostic_tolerance}ps.json'
                    with TemporaryDirectory(dir=folder) as directory:
                        staged = Path(directory)/path.name
                        save(staged,trial)
                        checked(qualification_ref)
                        staged.replace(path)
                    row['risingCaptureDiagnostic'] = ref(path)
                    agreed = {'held-low': [], 'captured': []}
                    disagreements = []
                    for width, sample in trial['samples'].items():
                        outcomes = [sample['paths'][side]['outcome'] for side in ('direct','independent')]
                        if outcomes[0] != outcomes[1]:
                            disagreements.append(int(width))
                        elif outcomes[0] in agreed:
                            agreed[outcomes[0]].append(int(width))
                    lo = max(agreed['held-low'], default=None)
                    hi = min(agreed['captured'], default=None)
                    row['commonCaptureDiagnostic'] = dict(heldLowPs=lo, capturedPs=hi,
                        disagreementWidthsPs=sorted(disagreements),
                        withinTolerance=lo is not None and hi is not None and 0 < hi-lo <= diagnostic_tolerance)
                    print(path,flush=True)
        results[role] = row
    summary = work/web['coordinate']/web['candidate']/scan_name
    summary.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=summary.parent) as temp:
        staged = Path(temp)/summary.name
        save(staged,dict(qualification=qualification_ref,**selection,cells=results))
        checked(qualification_ref)
        for row in results.values():
            checked(row['measurement'])
        staged.replace(summary)
    print(summary,flush=True)
    accepted = ('verified',) if require_verified else ('verified','passing-at-observation-floor')
    missing = []
    for role,row in results.items():
        status = row['status']
        if status in accepted:
            continue
        if status == 'passing-at-observation-floor':
            status += f": both paths pass at the shortest observable width ({row['passPs']} ps), no measured failing width"
        if row.get('reasonCode') == 'capture-bracket-below-state-window':
            fail, passed = row['captureOnlyBracket']['failPassPs']
            status += f", capture-only failure/pass at {fail}/{passed} ps"
            if row['captureOutputLevels'] != row['requiredOutputLevels']:
                status += (f", archived capture-only Q transition {row['captureOutputLevels']} differs from "
                           f"the contract transition {row['requiredOutputLevels']} verified at {row['passPs']} ps")
            if row['requiredOutputLevels'] == [0, 1] and (row['captureOutputLevels'] != row['requiredOutputLevels']
                    or 'risingCaptureDiagnostic' in row):
                status += selected_short_capture_message(qualification, work, role, row['passPs'],
                                                         templates[role], web['candidate'])
        missing.append(f"{role} ({status})")
    if missing:
        raise UnresolvedClockScan(f"Unresolved low clock scan for {', '.join(missing)}; inspect {summary}")
    return manifests


def prepare(release, qualification, manifests):
    root = release/'web-selected-event-power-v1'
    web = read(qualification)
    library = load(web['library'])
    if library['coordinate']!=web['coordinate']:
        raise ValueError('Selected library belongs to another coordinate')
    inputs = {'reset':{},'set':{}}
    for manifest in manifests:
        report = load(read(manifest)['measurement'])
        request = load(report['request'])
        role,level = request['asyncControl']['kind'],report['level']
        if role not in inputs or level not in ('high','low') or level in inputs[role]:
            raise ValueError('Unexpected or duplicate clock selection')
        if report['qualification']!=ref(qualification) or report['candidate']!=web['candidate']:
            raise ValueError('Clock measurements must belong to the selected web candidate')
        inputs[role][level] = manifest
    if not all(inputs.values()):
        raise ValueError('Both reset and set clock publications are required')
    from sequential_bridge_contract import digest
    identity = digest({role:{level:ref(path) for level,path in entries.items()} for role,entries in inputs.items()})
    folder = root/'clock-state-platform'/web['coordinate']/identity
    rows = {}
    for role,entries in inputs.items():
        product = folder/'products'/role
        stage([entries[level] for level in sorted(entries)],product)
        rows[role] = dict(status='verified',qualification=ref(qualification),product=ref(product/'producer/manifest.json'))
    from m02_preflight_backend_state_views import verify as verify_backend
    verify_backend(qualification,[checked(rows[role]['product']).parent for role in ('reset','set')],
                   folder/'backend-preflight.json')
    return bind_coordinate(root,web['coordinate'],rows,checked(library['catalog']).parent,folder=folder)


def deliver_release_after_clock(release, binding, *, acquire=True):
    from m02_release_state_delivery import prepare as prepare_release, selected_clock_candidate
    clock_qualification = selected_clock_candidate(release,checked(binding))
    release_binding = prepare_release(release,clock_qualification,acquire=acquire)
    return deliver(release,release_binding,'ibex-inputs')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('clock_exports',type=Path,nargs='*')
    parser.add_argument('--measure-high-ps',type=int,nargs='+',metavar='WIDTH',
                        help='Acquire both high-pulse brackets from the selected cells using these starting widths in ps')
    low = parser.add_mutually_exclusive_group()
    low.add_argument('--measure-selected-low',action='store_true',help='Start each low-clock scan at its web-selected measured endpoints')
    low.add_argument('--measure-low-ps',type=int,nargs='+',metavar='WIDTH',
                        help='Scan both low pulses and record verified bounds or observation limits. Can run on its own.')
    parser.add_argument('--diagnostic-resolution-ps',type=int,
                        help='For a selected low-only scan, bracket rising capture for both selected cells')
    parser.add_argument('--diagnostic-role',choices=['reset','set'],
                        help='Limit the diagnostic scan to the selected cell')
    parser.add_argument('--require-verified', action='store_true',
                        help='For a low-only scan, exit 3 if either selected cell has no verified failure/pass boundary')
    parser.add_argument('--replay-measurements',action='store_true',
                        help='Require existing clock waveforms for every requested measurement')
    parser.add_argument('--through',choices=('catalog','library','web','ibex-inputs','release-ibex-inputs'))
    args = parser.parse_args()
    if args.diagnostic_role and args.diagnostic_resolution_ps is None:
        parser.error('--diagnostic-role requires --diagnostic-resolution-ps')
    if args.diagnostic_resolution_ps is not None and (args.diagnostic_resolution_ps <= 0 or
            not args.measure_selected_low or args.measure_high_ps):
        parser.error('--diagnostic-resolution-ps requires a positive tolerance and --measure-selected-low alone')
    if args.replay_measurements and not (args.measure_low_ps or args.measure_selected_low or args.measure_high_ps):
        parser.error('--replay-measurements requires a clock measurement request')
    if args.require_verified and (args.measure_high_ps or not (args.measure_low_ps or args.measure_selected_low)):
        parser.error('--require-verified applies to a low-only scan')
    release = args.release.resolve()
    if (args.measure_low_ps or args.measure_selected_low) and not args.measure_high_ps:
        if args.clock_exports or args.through is not None:
            parser.error('A low-only scan records measurements without publishing a catalog')
        try:
            measure_low_pair(args.qualification.resolve(), release/'web-selected-event-power-v1/clock-state-probes',
                             args.measure_low_ps, replay=args.replay_measurements, require_verified=args.require_verified,
                             diagnostic_tolerance=args.diagnostic_resolution_ps,diagnostic_role=args.diagnostic_role)
        except UnresolvedClockScan as error:
            if not args.require_verified:
                raise
            parser.exit(3, f'{error}\n')
        raise SystemExit(0)
    if args.through is None:
        args.through = 'ibex-inputs'
    if bool(args.clock_exports)==bool(args.measure_high_ps):
        parser.error('Provide either clock export manifests or --measure-high-ps')
    qualification = args.qualification.resolve()
    manifests = (measure_high_pair(release,qualification,args.measure_high_ps,args.measure_low_ps,replay=args.replay_measurements,selected_low=args.measure_selected_low) if args.measure_high_ps
                 else [p.resolve() for p in args.clock_exports])
    binding = prepare(release,qualification,manifests)
    print(binding,flush=True)
    if args.through=='release-ibex-inputs':
        print(deliver_release_after_clock(release,binding),flush=True)
    elif args.through!='catalog':
        print(deliver(release,binding,args.through),flush=True)
