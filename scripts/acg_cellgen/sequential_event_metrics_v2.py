"""Non-authorizing sequential event metric proposal, v2.

Project policy, not an extraction algorithm specified by Liberty. Rise/fall
capacitance is transition input load; see Liberty Reference Manual pp. 152, 167:
https://people.eecs.berkeley.edu/~alanmi/publications/other/liberty07_03.pdf
No simulator, artifact verification, Liberty publication or flow authority.
"""
import hashlib
import bisect
import itertools
import json
import math
import re

from sequential_bridge_contract import power_events
import timestamp_bounds_ulp_v2 as timestamp_bounds

SCHEMA = 'acg.sequential-event-metrics.v2'
SHA = re.compile(r'^[0-9a-f]{64}$')


def _need(ok, text):
    if not ok:
        raise ValueError(text)


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def _canonical(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'), allow_nan=False)


def identity(event, pvt, slew, load):
    return _canonical([event, pvt, slew, load])


def expected_points(kind, active_level, pvts, slews, loads):
    for values, label in ((pvts, 'pvt'), (slews, 'slew'), (loads, 'load')):
        _need(isinstance(values, list) and values, 'empty '+label)
        _need(len({_canonical(x) for x in values}) == len(values), 'duplicate '+label)
    _need(all(isinstance(p, dict) and set(p) == {'vddVolts','vssVolts','temperatureC','corner'} and all(_finite(p[k]) for k in ('vddVolts','vssVolts','temperatureC')) and p['vddVolts'] > p['vssVolts'] and isinstance(p['corner'], str) and bool(p['corner']) for p in pvts), 'invalid pvt')
    _need(all(_finite(x) and x > 0 for x in slews), 'invalid slew')
    _need(all(_finite(x) and x >= 0 for x in loads), 'invalid load')
    return {identity(e, p, s, l): (e, p, s, l)
            for e, p, s, l in itertools.product(power_events(kind, active_level), pvts, slews, loads)}


def _trace(t, values, start, stop, max_gap, timestamp_policy="strict-binary64-v1"):
    _need(isinstance(t, list) and len(t) >= 2 and isinstance(values, list) and len(values) == len(t), 'trace shape')
    _need(all(_finite(x) for x in t + values), 'nonfinite trace')
    _need(all(b > a for a, b in zip(t, t[1:])), 'time not strictly ordered')
    _need(t[0] <= start < stop <= t[-1], 'window outside trace')
    _need(_finite(max_gap) and max_gap > 0, 'invalid max gap')
    _need(timestamp_policy in ('strict-binary64-v1','binary64-half-ulp-v1'), 'timestamp gap policy')
    _need(all(timestamp_bounds.interval_within_limit(a,b,max_gap) if timestamp_policy == 'binary64-half-ulp-v1' else b-a <= max_gap
              for a,b in zip(t,t[1:]) if b > start and a < stop), 'excessive sample gap')


def _at(t, values, x):
    i = min(bisect.bisect_right(t, x)-1, len(t)-2)
    _need(i >= 0 and t[i] <= x <= t[i+1], 'endpoint outside trace')
    f = (x-t[i])/(t[i+1]-t[i])
    return values[i] + f*(values[i+1]-values[i])


def _window_samples(t, values, start, stop):
    lo, hi = bisect.bisect_right(t, start), bisect.bisect_left(t, stop)
    return ([start] + t[lo:hi] + [stop],
            [_at(t, values, start)] + values[lo:hi] + [_at(t, values, stop)])


def _integral(t, values, start, stop):
    ts, ys = _window_samples(t, values, start, stop)
    return sum((b-a)*(u+v)/2 for a,b,u,v in zip(ts, ts[1:], ys, ys[1:]))


def _crossings(t, values, start, stop, midpoint):
    _, ys = _window_samples(t, values, start, stop)
    signs = [(x > midpoint) - (x < midpoint) for x in ys]
    signs = [x for x in signs if x]
    return sum(a != b for a,b in zip(signs, signs[1:]))


def _transition_time(t, values, start, stop, threshold, direction):
    """One intended crossing, permitting analog wiggles within threshold bands."""
    ts, ys = _window_samples(t, values, start, stop)
    signed = [direction*(v-threshold) for v in ys]
    signs = [(v > 0)-(v < 0) for v in signed]
    nonzero = [v for v in signs if v]
    _need(nonzero[0] == -1 and nonzero[-1] == 1 and
          sum(a != b for a,b in zip(nonzero,nonzero[1:])) == 1,
          'repeated or incorrect threshold crossing')
    zero_groups = sum(v == 0 and (i == 0 or signs[i-1] != 0)
                      for i,v in enumerate(signs))
    _need(zero_groups <= 1, 'repeated threshold touch')
    if zero_groups:
        first = signs.index(0)
        last = len(signs)-1-signs[::-1].index(0)
        _need(first > 0 and last < len(signs)-1 and
              all(v == -1 for v in signs[:first]) and
              all(v == 1 for v in signs[last+1:]), 'threshold touch without intended crossing')
    for i,(a,b) in enumerate(zip(signed,signed[1:])):
        if a < 0 <= b:
            return ts[i]+(ts[i+1]-ts[i])*(-a)/(b-a)
    raise ValueError('missing threshold crossing')


def _digest(value):
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _execution_valid(record, refs):
    fields = {'runId','producerSha256','waveformSha256','contextSha256','recordSha256'}
    _need(isinstance(record, dict) and set(record) == fields, 'execution record')
    _need(isinstance(record['runId'], str) and bool(record['runId'].strip()), 'execution run id')
    _need(all(isinstance(record[k], str) and SHA.fullmatch(record[k]) for k in fields - {'runId'}), 'execution hashes')
    _need(record['producerSha256'] == refs['producer'] and record['waveformSha256'] == refs['waveform'], 'execution artifact binding')
    _need(_digest({k:v for k,v in record.items() if k != 'recordSha256'}) == record['recordSha256'], 'execution record hash')


def measure(event, context, trace):
    """Compute signed diagnostics from supplied data; provenance is declared, not verified.

    Input and supply currents use declared ±1 source-current calibration into DUT.
    The VDD source spans VDD−VSS, input sources reference VSS, and VSS bias
    against SPICE ground is excluded from rail energy (bias current diagnostic only).
    Baselines use the same into-DUT convention.
    Settling requires externally supplied plateau evidence plus endpoint checks.
    """
    _need(context.get('schemaVersion') == SCHEMA, 'schema')
    refs = context.get('references')
    required = {'source', 'gds', 'physicalPv', 'pex', 'models', 'configuration', 'simulator', 'producer', 'waveform', 'quietBaselines'}
    _need(isinstance(refs, dict) and set(refs) == required and all(isinstance(x, str) and SHA.fullmatch(x) for x in refs.values()), 'reference hashes')
    execution = context.get('execution')
    _execution_valid(execution, refs)
    _need(execution['contextSha256'] == _digest({'event':event, 'context':{k:v for k,v in context.items() if k != 'execution'}}), 'execution context binding')
    _need(context.get('origin') == 'measured', 'measurement origin declaration')
    _need(context.get('currentDirection') == 'into-dut', 'current sign convention')
    calibration = context.get('sourceCurrentCalibration')
    _need(isinstance(calibration, dict) and set(calibration) == {'input', 'supply'} and all(type(v) is int and v in (-1, 1) for v in calibration.values()), 'source current calibration')
    start, mid, end = (context.get(k) for k in ('startSeconds', 'inputT50Seconds', 'endSeconds'))
    _need(all(_finite(x) for x in (start, mid, end)) and start < mid < end, 'window')
    vdd, vss, load = (context.get(k) for k in ('vddVolts', 'vssVolts', 'loadFarads'))
    _need(all(_finite(x) for x in (vdd, vss, load)) and vdd > vss and load >= 0, 'supply/load')
    _need(context.get('plateauVerified') is True and context.get('initializationOutsideWindow') is True, 'unverified settling/initialization')
    pvt = context.get('pvt')
    _need(isinstance(pvt, dict) and set(pvt) == {'vddVolts','vssVolts','temperatureC','corner'} and _finite(pvt['temperatureC']) and isinstance(pvt['corner'], str) and bool(pvt['corner']) and pvt['vddVolts'] == vdd and pvt['vssVolts'] == vss, 'PVT rails/temperature/corner')
    _need(_finite(context.get('slewSeconds')) and context['slewSeconds'] > 0, 'slew')
    _need(event in power_events(context.get('kind'), context.get('activeLevel')), 'event outside legal domain')
    before, after, pin = event.get('before'), event.get('after'), event.get('input')
    _need(isinstance(before, dict) and isinstance(after, dict) and set(before) == set(after) and 'Q' in before and pin in before and pin != 'Q', 'event states')
    _need(all(type(v) is int and v in (0, 1) for v in list(before.values()) + list(after.values())), 'state values')
    _need(after[pin] == 1-before[pin] and all(before[k] == after[k] for k in before if k not in (pin, 'Q')), 'event is not one input edge')
    _need(event.get('outputToggle') == (before['Q'] != after['Q']), 'output toggle mismatch')
    t = trace['timeSeconds']; signals = trace['signalsVolts']
    _need(isinstance(signals, dict) and set(signals) == set(before), 'signal coverage')
    gap = context.get('maxSampleGapSeconds')
    for values in list(signals.values()) + [trace['inputSourceAmps'], trace['supplySourceAmps']]:
        _trace(t, values, start, end, gap, context.get('timestampGapPolicy','strict-binary64-v1'))
    transition_policy = context.get('transitionPolicy', 'legacy-monotonic-v1')
    _need(transition_policy in ('legacy-monotonic-v1', 'unique-20-50-80-v1'), 'transition policy')
    delta = vdd-vss; tol = .1*delta; threshold = (vdd+vss)/2
    for name, values in signals.items():
        for when, bit in ((start, before[name]), (end, after[name])):
            _need(abs(_at(t, values, when) - (vss + bit*delta)) <= tol, 'endpoint state '+name)
        want = int(before[name] != after[name])
        in_window = [_at(t, values, start)] + [v for tm, v in zip(t, values) if start < tm < end] + [_at(t, values, end)]
        if not want:
            _need(all(abs(v - (vss + before[name]*delta)) <= tol for v in in_window), 'static signal excursion '+name)
        else:
            sign = 1 if after[name] else -1
            if transition_policy == 'legacy-monotonic-v1':
                _need(all(sign*(b-a) >= -1e-9*delta for a,b in zip(in_window, in_window[1:])), 'nonmonotonic transition '+name)
            else:
                fractions = (.2,.5,.8) if sign == 1 else (.8,.5,.2)
                crossing_times = [_transition_time(t, values, start, end, vss+f*delta, sign)
                                  for f in fractions]
                _need(all(a < b for a,b in zip(crossing_times,crossing_times[1:])),
                      'misordered threshold crossings '+name)
        _need(_crossings(t, values, start, end, threshold) == want, 'glitch or missing transition '+name)
    _need(abs(_at(t, signals[pin], mid)-threshold) <= 1e-8*delta, 'input t50 mismatch')
    ib, ia, pb, pa = (context.get(k) for k in ('inputQuietBeforeAmps', 'inputQuietAfterAmps', 'supplyQuietBeforeWatts', 'supplyQuietAfterWatts'))
    _need(all(_finite(x) for x in (ib, ia, pb, pa)), 'quiet baselines')
    inp = [calibration['input']*v for v in trace['inputSourceAmps']]
    sup = [calibration['supply']*v for v in trace['supplySourceAmps']]
    q = _integral(t, inp, start, end) - ib*(mid-start) - ia*(end-mid)
    signed_swing = delta*(after[pin]-before[pin])
    cap = q/signed_swing
    raw_supply = delta*_integral(t, sup, start, end)
    leak = pb*(mid-start)+pa*(end-mid)
    external = load*delta*delta if before['Q'] == 0 and after['Q'] == 1 else 0.0
    energy = raw_supply-leak-external
    _need(all(_finite(x) for x in (cap, energy, q, raw_supply)), 'nonfinite result')
    point = identity(event, pvt, context['slewSeconds'], load)
    shared = {k: refs[k] for k in ('source', 'gds', 'physicalPv', 'pex', 'models', 'configuration', 'simulator')}
    return {'schemaVersion': SCHEMA, 'pointIdentity': point, 'sharedReferences': shared,
            'window': [start, mid, end], 'supplyRails': [vdd, vss],
            'samplingPolicy': {'maxSampleGapSeconds': gap, 'integration': 'clipped-linear-trapezoid', 'baselineSplit': 'input-t50', 'settling': 'external-full-windows-and-endpoint-0.1-0.9', 'transitionPolicy': transition_policy, 'timestampGapPolicy': context.get('timestampGapPolicy','strict-binary64-v1'), 'loadRule': 'clean-rise-c-delta-v-squared'},
            'references': dict(refs), 'execution': dict(execution), 'origin': 'measured', 'convergenceVerified': False,
            'capacitanceFarads': cap, 'correctedInputChargeCoulombs': q,
            'supplyEnergyJoules': raw_supply, 'quietEnergyJoules': leak,
            'conventionalLoadEnergyJoules': external, 'eventEnergyJoules': energy,
            'positiveCapacitanceEligible': cap > 0, 'eligibleForFlow': False,
            'authority': 'unverified-declaration-and-numerical-result-only'}


def _relative(a, b):
    return abs(a-b)/max(abs(a),abs(b)) if a or b else 0.0


def _baseline_policy(context):
    """Frozen estimator/windows are configuration; measured baseline values are not."""
    policy = context.get('quietBaselinePolicy')
    fields = {'schemaVersion', 'estimator', 'baselineSplit', 'beforeWindowSeconds',
              'afterWindowSeconds', 'maximumSampleGapSeconds', 'minimumDurationSeconds',
              'absoluteCurrentToleranceAmps', 'relativeCurrentTolerance'}
    _need(isinstance(policy, dict) and set(policy) == fields, 'quiet baseline policy')
    _need(policy['schemaVersion'] == 'acg.sequential-event-baseline-policy.v1' and
          policy['estimator'] == 'clipped-linear-trapezoid-mean' and
          policy['baselineSplit'] == 'input-t50', 'quiet baseline method')
    _need(_finite(policy['maximumSampleGapSeconds']) and
          policy['maximumSampleGapSeconds'] == context['maxSampleGapSeconds'] and
          _finite(policy['minimumDurationSeconds']) and policy['minimumDurationSeconds'] > 0,
          'quiet baseline sampling')
    _need(_finite(policy['absoluteCurrentToleranceAmps']) and
          policy['absoluteCurrentToleranceAmps'] >= 0 and
          _finite(policy['relativeCurrentTolerance']) and
          0 <= policy['relativeCurrentTolerance'] <= .05, 'quiet baseline plateau tolerance')
    for name in ('beforeWindowSeconds', 'afterWindowSeconds'):
        window = policy[name]
        _need(isinstance(window, list) and len(window) == 2 and
              all(_finite(x) for x in window), 'quiet baseline window')
        if context.get('timestampGapPolicy','strict-binary64-v1') == 'binary64-half-ulp-v1':
            enough = (timestamp_bounds.interval_at_least_minimum(*window,policy['minimumDurationSeconds']) and
                      timestamp_bounds.interval_at_least_minimum(*window,2*policy['maximumSampleGapSeconds']))
        else:
            enough = (window[1]-window[0] >= policy['minimumDurationSeconds'] and
                      0 < policy['maximumSampleGapSeconds'] <= (window[1]-window[0])/2)
        _need(enough, 'quiet baseline window')
    _need(policy['beforeWindowSeconds'][1] <= context['startSeconds'] and
          policy['afterWindowSeconds'][0] >= context['endSeconds'],
          'quiet baselines overlap event')
    return policy


def measure_converged(event, coarse_context, coarse, fine_context, fine, tolerance):
    _need(_finite(tolerance) and 0 <= tolerance <= .05, 'invalid convergence tolerance')
    ca, cb = dict(coarse_context), dict(fine_context)
    pa, pb = _baseline_policy(ca), _baseline_policy(cb)
    _need(pa == pb, 'quiet baseline policy differs')
    ea, eb = ca.pop('execution'), cb.pop('execution')
    _need(ea['runId'] != eb['runId'] and ea['recordSha256'] != eb['recordSha256'],
          'convergence executions must be distinct')
    ra, rb = dict(ca.pop('references')), dict(cb.pop('references'))
    coarse_wave, fine_wave = ra.pop('waveform'), rb.pop('waveform')
    coarse_quiet, fine_quiet = ra.pop('quietBaselines'), rb.pop('quietBaselines')
    # Real independent run baselines may differ; retain and authenticate both.
    # Only these four measured values are excluded from configuration equality.
    for field in ('inputQuietBeforeAmps', 'inputQuietAfterAmps',
                  'supplyQuietBeforeWatts', 'supplyQuietAfterWatts'):
        ca.pop(field)
        cb.pop(field)
    _need(coarse_wave != fine_wave and coarse_quiet != fine_quiet and ra == rb and ca == cb,
          'convergence context or waveform/baseline mismatch')
    a, b = measure(event, coarse_context, coarse), measure(event, fine_context, fine)
    start, end = fine_context['startSeconds'], fine_context['endSeconds']
    def observed_gap(trace):
        t = trace['timeSeconds']
        return max(y-x for x,y in zip(t,t[1:]) if y > start and x < end)
    _need(observed_gap(fine) < observed_gap(coarse), 'fine trace not finer in measurement window')
    for field in ('capacitanceFarads', 'eventEnergyJoules'):
        _need(_relative(a[field], b[field]) <= tolerance, 'timestep convergence '+field)
    b['convergenceVerified'] = True
    b['convergenceEvidence'] = {
        'coarseWaveformSha256': coarse_wave, 'fineWaveformSha256': fine_wave,
        'coarseQuietBaselinesSha256': coarse_quiet, 'fineQuietBaselinesSha256': fine_quiet,
        'baselinePolicySha256': _digest(pa), 'coarseExecution': dict(ea),
        'fineExecution': dict(eb), 'relativeTolerance': tolerance}
    return b


def verify_event_pair(key, pvt, a, b):
    """Check two independently measured records for one declared event point."""
    _need(all(r.get('schemaVersion') == SCHEMA and r.get('origin') == 'measured' and r.get('convergenceVerified') is True for r in (a,b)), 'unverified measurement or convergence')
    _need(a.get('pointIdentity') == key and b.get('pointIdentity') == key, 'point identity')
    for r in (a,b):
        refs = r.get('references'); _need(isinstance(refs, dict) and all(isinstance(v, str) and SHA.fullmatch(v) for v in refs.values()) and {'producer','waveform','source','gds','physicalPv','pex','models','configuration','simulator','quietBaselines'} == set(refs), 'references')
        _need(r.get('sharedReferences') == {k: refs[k] for k in ('source','gds','physicalPv','pex','models','configuration','simulator')}, 'shared reference integrity')
    for r in (a,b): _execution_valid(r.get('execution'), r['references'])
    _need(a['references']['producer'] != b['references']['producer'] and a['execution']['runId'] != b['execution']['runId'] and a['execution']['recordSha256'] != b['execution']['recordSha256'], 'producer or execution not independent')
    _need(a.get('supplyRails') == b.get('supplyRails') == [pvt['vddVolts'], pvt['vssVolts']] and a.get('samplingPolicy') == b.get('samplingPolicy'), 'supply or integration/sampling policy mismatch')
    for r in (a,b):
        c = r.get('convergenceEvidence'); _need(isinstance(c, dict) and set(c) == {'coarseWaveformSha256','fineWaveformSha256','coarseQuietBaselinesSha256','fineQuietBaselinesSha256','baselinePolicySha256','coarseExecution','fineExecution','relativeTolerance'} and c['fineWaveformSha256'] == r['references']['waveform'] and isinstance(c['coarseWaveformSha256'], str) and SHA.fullmatch(c['coarseWaveformSha256']) and c['coarseWaveformSha256'] != c['fineWaveformSha256'] and _finite(c['relativeTolerance']) and 0 <= c['relativeTolerance'] <= .05, 'convergence evidence')
        _need(c['fineQuietBaselinesSha256'] == r['references']['quietBaselines'] and isinstance(c['coarseQuietBaselinesSha256'], str) and SHA.fullmatch(c['coarseQuietBaselinesSha256']) and c['coarseQuietBaselinesSha256'] != c['fineQuietBaselinesSha256'] and isinstance(c['baselinePolicySha256'], str) and SHA.fullmatch(c['baselinePolicySha256']), 'convergence baseline evidence')
        _need(c['fineExecution'] == r['execution'] and isinstance(c['coarseExecution'], dict) and c['coarseExecution'].get('runId') != r['execution']['runId'] and c['coarseExecution'].get('waveformSha256') == c['coarseWaveformSha256'], 'convergence execution binding')
        coarse_refs = dict(r['references'], waveform=c['coarseWaveformSha256'])
        _execution_valid(c['coarseExecution'], coarse_refs)
    _need(a.get('sharedReferences') == b.get('sharedReferences') and a.get('window') == b.get('window'), 'binding mismatch')
    _need(a['convergenceEvidence']['baselinePolicySha256'] == b['convergenceEvidence']['baselinePolicySha256'], 'crosspath baseline policy mismatch')
    for field in ('capacitanceFarads', 'eventEnergyJoules'):
        _need(_finite(a.get(field)) and _finite(b.get(field)), 'missing/nonfinite '+field)
        _need(_relative(a[field], b[field]) <= .05, '5% raw comparison '+field)
    _need(a['capacitanceFarads'] > 0 and b['capacitanceFarads'] > 0, 'nonpositive capacitance')


def compare_and_project(domain, domain_sha256, direct, independent):
    """Require declared-domain completeness and frozen 5% agreement.

    Caller must independently authenticate domain_sha256 against the frozen
    contract; this pure helper cannot establish the supplied domain is official.
    """
    _need(isinstance(domain, dict) and set(domain) == {'kind','activeLevel','pvts','slewsSeconds','loadsFarads'}, 'domain descriptor')
    _need(hashlib.sha256(_canonical(domain).encode()).hexdigest() == domain_sha256, 'domain hash mismatch')
    expected = expected_points(domain['kind'], domain['activeLevel'], domain['pvts'], domain['slewsSeconds'], domain['loadsFarads'])
    _need(set(expected) == set(direct) == set(independent), 'missing/extra coverage')
    maxima = {}
    for key, (event, pvt, slew, load) in expected.items():
        a, b = direct[key], independent[key]
        verify_event_pair(key,pvt,a,b)
        direction = 'rise' if event['after'][event['input']] else 'fall'
        projection_key = _canonical([pvt, event['input'], direction])
        maxima[projection_key] = max(maxima.get(projection_key, 0), a['capacitanceFarads'])
    return {'schemaVersion': SCHEMA, 'domainSha256': domain_sha256, 'projectionPolicy': 'max-legal-event-state-slew-load-by-pvt-pin-direction',
            'capacitanceFarads': maxima, 'eligibleForFlow': False}
