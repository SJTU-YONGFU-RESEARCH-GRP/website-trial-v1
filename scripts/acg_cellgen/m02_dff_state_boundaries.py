"""Locate state-only setup/hold brackets in archived DFF scans selected by the web candidate."""
import argparse
import json
import math
from pathlib import Path

from m02_dff_pex_event import read_sources
from research_admission import checked, read_json
from sequential_bridge_contract import _windows, expected_metrics
from sequential_latch_capacitance_v1 import window


def trial_state(trial, metric, pins, *, traces=None):
    deck = checked(trial['deck']).read_text().lower().splitlines()
    control = next(k for k in metric['before'] if k in ('R','S'))
    kind = metric['arc']['kind']
    release = kind in ('recovery','removal')
    columns = ['Q','C',control,'D'] if release else ['Q','C','D',control]
    vectors = ['v('+pins[role].lower()+')' for role in columns]
    if [line.split() for line in deck if line.startswith('wrdata ')] != [['wrdata','waveform.dat',*vectors]]:
        raise ValueError('Waveform roles differ from the selected circuit')
    rows = [list(map(float,line.split())) for line in checked(trial['waveform']).read_text().splitlines()]
    if any(len(row)!=5 or not all(map(math.isfinite,row)) for row in rows):
        raise ValueError('Invalid waveform')
    from dff_producer import crossings
    midpoint = (metric['condition']['vddV']+metric['condition']['vssV'])/2
    clock = crossings(rows,2,midpoint,True)[-1]
    constrained = crossings(rows,3,midpoint,release or metric['arc']['constrainedEdge']=='rise')[-1]
    offset = (clock-constrained if kind in ('setup','recovery') else constrained-clock)*1e12
    if abs(offset-trial['offsetPs']) > 0.1:
        raise ValueError('Waveform sweep coordinate differs from trial')
    policy = metric['windowPolicy']
    # End before either 20 ps edge starts. The output is judged after settling.
    end_before = min(clock,constrained)-20e-12
    outcomes = {}
    for phase,end in [('before',end_before),('after',rows[-1][0])]:
        start = math.nextafter(end-policy['minimumDurationSeconds'],-math.inf)
        samples = window(rows,start,end,policy['maximumSampleGapSeconds'])
        outcomes[phase] = {}
        if traces is not None:
            traces[phase] = {}
        for i,role in enumerate(columns,1):
            level = metric[phase][role]
            trace = dict(expectedLevel=level,startSeconds=start,endSeconds=end,
                         maxSampleGapSeconds=policy['maximumSampleGapSeconds'],
                         samples=[[row[0],row[i]] for row in samples])
            if traces is not None:
                traces[phase][role] = trace
            outcomes[phase][role] = _windows({role:trace},{role:level},metric['condition'],policy)
    if not all(outcomes['before'].values()) or not all(ok for role,ok in outcomes['after'].items() if role!='Q'):
        return 'inconclusive'
    return 'pass' if outcomes['after']['Q'] else 'fail'


def state_bounds(states, resolution):
    failed = max((k for k,v in states.items() if v=='fail'), default=None)
    passed = min((k for k,v in states.items() if v=='pass'), default=None)
    return dict(stateFailPs=failed, statePassPs=passed,
                withinResolution=failed is not None and passed is not None and 0 < passed-failed <= resolution)


def independent_states(request, arc, source, receipt, metric, pins):
    from m02_dff_data_crosscheck import direct_deck
    root = checked(receipt).parent
    data = read_json(receipt)
    base = request['extractedDataEvidence']['baseRequest']
    identity = dict(request=base, libcharx=source, arc=request['asyncControl']['kind']+'-'+arc)
    if any(data.get(k)!=v for k,v in identity.items()) or json.loads((root/'inputs.json').read_text())!=identity:
        raise ValueError('Independent stimulus uses a different acquisition')
    kind, edge = arc.split('-')
    selected = read_json(base)
    states = {}
    for key, trial in data['trials'].items():
        offset = int(key)
        folder = root/str(offset)
        expected = direct_deck(selected, kind, edge=='rise', offset)
        if any(checked(trial[k])!=folder/name for k,name in [
                ('deck','direct.cir'), ('waveform','waveform.dat'), ('log','ngspice.log')]):
            raise ValueError('Independent trial artifacts belong to another acquisition')
        if (folder/'direct.cir').read_text()!=expected or json.loads((folder/'capture.json').read_text())!=trial:
            raise ValueError('Independent trial differs from recorded stimulus')
        states[offset] = trial_state(dict(trial, offsetPs=offset), metric, pins)
    return states


def refine_bounds(states, resolution, acquire):
    trials = []
    bounds = state_bounds(states, resolution)
    while not bounds['withinResolution']:
        low, high = bounds['stateFailPs'], bounds['statePassPs']
        if low is None or high is None or low>=high:
            break
        unmeasured = (offset for offset in range(low+1,high) if offset not in states)
        offset = min(unmeasured, key=lambda k:abs(2*k-low-high), default=None)
        if offset is None:
            break
        trial = acquire(offset)
        trials.append(trial)
        states[offset] = trial['state']
        bounds = state_bounds(states, resolution)
    return bounds, trials


def audit(request, independent=None, probe_output=None, refine=False, repeat_arc=None, verify_only=False):
    ctrl = request['asyncControl']['kind']
    source,_ = read_sources({'set':0,'reset':16}[ctrl])
    contract = source['contract']
    metrics = {m['identity']:m for m in expected_metrics(contract).values() if m['category']=='constraint'}
    pins = {'Q':request['pins']['Q'],'C':request['pins']['CLK'],'D':request['pins']['D'],
            ('S' if ctrl=='set' else 'R'):request['pins']['async']}
    result = {}
    for arc,binding in request['extractedDataEvidence']['arcs'].items():
        if repeat_arc is not None and arc!=repeat_arc:
            continue
        scan = read_json(binding)
        metric = metrics[arc.replace('-','_D_')]
        origin = read_json(scan['relaxedSource']) if 'relaxedSource' in scan else scan
        if (origin['extracted']!=request['extractedNetlist'] or origin['model']!=request['modelEntry']
                or any(origin[k]!=scan[k] for k in ('request','kind','direction'))
                or [scan['kind'],scan['direction']]!=arc.split('-')
                or scan['request']!=request['extractedDataEvidence']['baseRequest']
                or metric['condition']!={**request['conditions'],'vssV':0}
                or metric['bracketPolicy']['constraintAcceptanceCriterion']!={'kind':'state_only'}):
            raise ValueError('Data acquisition differs from selected state-only constraint')
        states = {int(k):trial_state(trial,metric,pins) for k,trial in scan['trials'].items() if int(k)==trial['offsetPs']}
        if len(states)!=len(scan['trials']):
            raise ValueError('Trial offset label differs')
        resolution = round(metric['bracketPolicy']['resolutionSeconds']*1e12)
        bounds = state_bounds(states, resolution)
        result[arc] = dict(source=binding, states=states, delayBracketPs=scan['failPassBracketPs'], **bounds)
        if independent is not None:
            receipt = independent[arc]['receipt']
            other = independent_states(request, arc, binding, receipt, metric, pins)
            shared = sorted(states.keys() & other.keys())
            result[arc]['independent'] = dict(source=receipt, states=other, **state_bounds(other, resolution),
                commonOffsetsPs=shared, disagreementsPs=[k for k in shared if states[k]!=other[k]],
                missingFirstPathEndpointsPs=[k for k in (bounds['stateFailPs'], bounds['statePassPs'])
                                             if k is not None and k not in other])
            if probe_output is not None:
                from m02_dff_state_endpoint_probe import probe
                measurements = []
                if refine:
                    first = dict(states)
                    bounds, trials = refine_bounds(first, resolution, lambda k:
                        probe(request, arc, k, probe_output.resolve(), stimulus='libcharx',verify_only=verify_only))
                    result[arc]['refinedFirstPath'] = dict(**bounds,probes=trials)
                for offset in (bounds['stateFailPs'], bounds['statePassPs']):
                    if offset is None or offset in other:
                        continue
                    trial = probe(request, arc, offset, probe_output.resolve(), verify_only=verify_only)
                    measurements.append(trial)
                    other[offset] = trial['state']
                merged = state_bounds(other, resolution)
                result[arc]['supplementedIndependent'] = dict(**merged, probes=measurements,
                    matchingEndpoints=bounds['withinResolution'] and bounds==merged)
                if repeat_arc is not None and bounds['withinResolution'] and merged==bounds:
                    from m02_dff_state_bracket import verify
                    result[arc]['repeatedBracket'] = verify(request,arc,bounds['stateFailPs'],bounds['statePassPs'],
                                                            probe_output.resolve(),1,verify_only=verify_only)
    if repeat_arc is not None and repeat_arc not in result:
        raise ValueError('Selected request does not contain the requested arc')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('--independent-index', type=Path)
    parser.add_argument('--coordinate')
    parser.add_argument('--fill-state-endpoints', type=Path, metavar='DIRECTORY',
                        help='Measure missing first-path endpoints and reuse existing probes in DIRECTORY')
    parser.add_argument('--refine', action='store_true', help='Narrow first-path state brackets before testing independent endpoints')
    parser.add_argument('--repeat-arc',choices=['setup-rise','setup-fall','hold-rise','hold-fall'],
                        help='Verify repeated endpoints for one selected arc when the paths agree')
    args=parser.parse_args()
    if args.repeat_arc and not args.refine:
        parser.error('--repeat-arc requires --refine')
    if args.refine and not args.fill_state_endpoints:
        parser.error('--refine requires --fill-state-endpoints')
    if args.fill_state_endpoints and not args.independent_index:
        parser.error('--fill-state-endpoints requires --independent-index')
    request=json.loads(args.request.read_text())
    independent=None
    if args.independent_index:
        if not args.coordinate:
            parser.error('--independent-index requires --coordinate')
        independent=json.loads(args.independent_index.read_text())[args.coordinate]['cells'][request['cellName']]['independent']
    print(json.dumps(audit(request, independent, args.fill_state_endpoints, args.refine, args.repeat_arc),indent=2))
