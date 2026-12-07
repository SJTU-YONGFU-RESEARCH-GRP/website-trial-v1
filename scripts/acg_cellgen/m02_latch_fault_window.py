"""Estimate observable latch test windows from archived always-transparent fault waveforms."""
import argparse
import fcntl
import math
from pathlib import Path

from dff_producer import crossings
from m02_7t_dff_catalog import load, read, ref
from m02_latch_reopen_delay import response
from m02_latch_isolation_control import classifier
from m02_latch_narrow_response import capture, challenge_margins
from m02_ibex_finish_from_floorplan import checked, save


def limits(wave, falling, width_ps, path):
    with checked(wave).open() as stream:
        expected = ["time", "v(sd_d)", "v(sd_g)", "v(sd_q)"] if path == "direct" else ["time", "v(d)", "v(gate_n)", "v(q)"]
        if stream.readline().lower().split()[:4] != expected:
            raise ValueError("Unexpected waveform channels")
        rows = [list(map(float, line.split()[:4])) for line in stream]
    first, last = (1.44, .36) if falling else (.36, 1.44)
    start, = crossings(rows, 1, first, not falling)
    end, = crossings(rows, 1, last, not falling)
    output = next(t for t in crossings(rows, 3, first, not falling) if t > start)
    gate_intervals = {}
    for threshold in (.9, 1.44):
        close = crossings(rows, 2, threshold, True)[-1]
        reopen = crossings(rows, 2, threshold, False)[-1]
        gate_intervals[threshold] = (reopen - close) * 1e12
    if abs(gate_intervals[.9] - width_ps) > .1 or not start < end:
        raise ValueError('Sweep width or data transition differs from measured waveform')
    # Best case puts data's first threshold immediately after gate closure at 80%.
    loss = gate_intervals[.9] - gate_intervals[1.44]
    transition = (end - start) * 1e12
    response = (output - start) * 1e12
    return dict(wave=wave, gateEdgeLossPs=loss, dataTransitionPs=transition,
                faultOutputThresholdAfterDataStartPs=response,
                earliestPlacementLowerBoundPs=loss + max(transition, response),
                centeredPlacementLowerBoundPs=loss + max(transition, 2*response-transition))


def verify_fault_deck(pair, path):
    nominal = checked(pair['capture']['deck']).read_text()
    fault = checked(pair['fault']['deck']).read_text()
    instance, gate, ground = ('Xcell', 'sd_g', 'sd_vss') if path == 'direct' else ('XU1', 'GATE_N', 'VSSREF')
    original, = [line for line in nominal.splitlines() if line.startswith(instance+' ')]
    tokens = original.split()
    if tokens.count(gate) != 1:
        raise ValueError('Unexpected latch gate connection')
    tokens[tokens.index(gate)] = ground
    if nominal.replace(original, ' '.join(tokens)) != fault:
        raise ValueError('Fault deck differs beyond the gate tie')


def direct_state_check(item, source, width_ps):
    plan = read(checked(source['deck']).parent/'plan.json')
    with checked(item['wave']).open() as stream:
        next(stream)
        t,d,g,q = zip(*(list(map(float, line.split()[:4])) for line in stream))
    return classifier()(t,d,g,q,vss=0,vdd=1.8,before=plan['plan']['beforeInterval'],
                        after=plan['plan']['afterInterval'],gap=plan['meta']['windowPolicy']['maximumSampleGapSeconds'],
                        requested_width=width_ps*1e-12)['status']


def assess(sweep_path, out, probes=None, auto_probe=False, data_advance_ps=0, published_endpoint=False, probe_range_ps=None, shortest_native=False):
    if data_advance_ps and (not probes or data_advance_ps < 0):
        raise ValueError('A data advance requires an explicit probe width and positive advance')
    if published_endpoint:
        from m02_latch_reopen_delay import compare
        publication = read(sweep_path)
        source = checked(publication['response'])
        prior = read(source)
        prior = compare(checked(prior['shortControl']), checked(prior['wideSource']), source.parent, verify_only=True)
        request = load(load(prior['shortSource'])['request'])
        template = load(publication['request'])
        published = load(publication['publishedCheck'])
        if (published['request'] != publication['request']['sha256'] or published['liberty'] != publication['storedLibertySha256']
                or published['gds'] != publication['storedGdsSha256'] or template['testedHighPulse'] != prior['wideSource']
                or template['extractedNetlist'] != request['extractedNetlist']
                or template['sourceProvenance']['latchMeasurements']['modelEntry'] != request['models']['entry']):
            raise ValueError('Endpoint and published latch differ')
        falling = False
        width = prior['assessedSeconds'] * 1e12
        rows = [dict(widthPs=width, path=path, **limits(pair['alwaysTransparent']['wave'], False, width, path))
                for path, pair in prior['paths'].items()]
    else:
        sweep = read(sweep_path)
        edge = sweep.get('dataEdge', 'rise')
        if edge not in ('rise', 'fall'):
            raise ValueError('Unknown data edge')
        falling = edge == 'fall'
        rows = []
        for row in sweep['rows']:
            for path in ('direct', 'independent'):
                pair = row['paths'][path]
                verify_fault_deck(pair, path)
                result = limits(pair['fault']['wave'], falling, row['widthPs'], path)
                rows.append(dict(widthPs=row['widthPs'], path=path, **result))
        prior = load(load(sweep['publication'])['response'])
        request = load(load(prior['shortSource'])['request'])
    if not rows:
        raise ValueError('Empty pulse sweep')
    centered = max(row['centeredPlacementLowerBoundPs'] for row in rows)
    resolution = request['contract']['bracketPolicies']['pulse_G_high']['resolutionSeconds']*1e12
    if not math.isfinite(resolution) or resolution <= 0:
        raise ValueError('Invalid pulse measurement resolution')
    lower_plan = None
    if shortest_native:
        if not published_endpoint or data_advance_ps or probes or auto_probe or probe_range_ps:
            raise ValueError('Shortest native probe requires an unshifted published endpoint')
        from m02_latch_lower_endpoint import assess as plan_lower
        lower_plan = out.with_name(out.stem+'-plan.json')
        plan_lower(sweep_path, lower_plan, plan_only=True)
        widths = read(lower_plan)['independentProtocol']['nativeProbeWidthsPs']
        if not widths:
            raise ValueError('No native-admissible below-range width for this publication')
        width = min(widths)
        probes = [int(width) if width == int(width) else width]
    if probe_range_ps:
        first, last = probe_range_ps
        if not published_endpoint or data_advance_ps or probes or auto_probe:
            raise ValueError('A range requires an unshifted published-endpoint measurement')
        step = round(resolution)
        if (step <= 0 or abs(step-resolution) > 1e-8 or first <= 0 or last <= first
                or first % step or last % step):
            raise ValueError('Probe endpoints must be positive ordered widths on the contract grid')
        probes = list(range(first, last+1, step))
    if auto_probe:
        probes = [resolution*math.floor(.95*centered/resolution),
                  resolution*math.ceil(1.05*centered/resolution)]
        probes = [int(ps) if ps.is_integer() else ps for ps in probes]
    native = dict(lowerEndpointPlan=ref(lower_plan)) if lower_plan else {}
    by_width = {}
    if published_endpoint and probes and not data_advance_ps:
        from m02_latch_lower_endpoint import native_probes
        native_file = out.with_name(out.stem+'-native.json')
        native_probes(sweep_path, native_file, probes, replay_only=native_file.is_file())
        by_width = {row['widthPs']: row['results'] for row in read(native_file)['probes']}
        native['independentProtocol'] = ref(native_file)
    validations = []
    if probes:
        for binding in [request['extractedNetlist'], *request['models']['files']]:
            checked(binding)
        for width in sorted(set(probes)):
            for path in ('direct', 'independent'):
                observations = {}
                captures = {}
                source = prior['paths'][path]['short'][0]
                if data_advance_ps:
                    margins = challenge_margins(source['wave'], False)
                    gate_shift_ps = (width - prior['assessedSeconds']*1e12)/2
                    if min(margins['beforePs'] + gate_shift_ps - data_advance_ps,
                           margins['afterPs'] + gate_shift_ps + data_advance_ps) <= 1e-6:
                        raise ValueError('Requested advance places data outside the gate interval')
                use_native = path == 'independent' and width in by_width
                for name in ('nominal', 'always-open'):
                    capture_dir = out.parent / (out.stem+'-probes') / str(width) / path / name
                    if use_native:
                        item = load(by_width[width][name]['capture'])
                    else:
                        item = capture(source, path, request,
                                       prior['assessedSeconds'], width*1e-12, capture_dir,
                                       always_open=name=='always-open', falling_data=falling, raw_wave=bool(data_advance_ps),
                                       data_advance_ps=data_advance_ps)
                    captures['capture' if name=='nominal' else 'fault'] = item
                    margins = challenge_margins(item['wave'], falling)
                    observations[name] = dict(wave=item['wave'], **margins)
                    if shortest_native:
                        values = response(checked(item['wave']),path,width*1e-12)
                        reference = prior['paths'][path]['wideReferencePs']
                        observations[name].update(reopenToQPs=values['reopenToQPs'], wideReferencePs=reference,
                            matchesWideDelay=abs(values['reopenToQPs']/reference-1) <= .05)
                    if data_advance_ps:
                        observations[name].update(response(checked(item['wave']),path,width*1e-12,falling,data_advance_ps))
                        if not margins['fits']:
                            raise ValueError('Advanced data transition falls outside the gate interval')
                    if path=='direct' and not falling and not data_advance_ps:
                        observations[name]['protocolStatus'] = direct_state_check(item, prior['paths'][path]['short'][0], width)
                    if use_native:
                        observations[name]['protocolStatus'] = by_width[width][name]['check']['status']
                if not use_native:
                    verify_fault_deck(captures,path)
                validations.append(dict(widthPs=width, path=path, observations=observations,
                    separatesAtSampledThreshold=all(v['fits'] for v in observations.values())
                        and observations['nominal']['peakSampledOutputChangeV'] <= .36
                        < observations['always-open']['peakSampledOutputChangeV']))
    if probe_range_ps:
        outcomes = []
        for width in probes:
            verdicts = {row['path']: [row['observations'][name]['protocolStatus']
                                     for name in ('nominal', 'always-open')]
                        for row in validations if row['widthPs'] == width}
            if set(verdicts) != {'direct', 'independent'}:
                raise ValueError('Both measurement paths are required')
            decision = 'inconclusive'
            if verdicts['direct'] == verdicts['independent']:
                decision = {('PASS', 'FAIL'): 'fault-detected', ('PASS', 'PASS'): 'fault-undetected',
                            ('FAIL', 'FAIL'): 'nominal-failed'}.get(tuple(verdicts['direct']), decision)
            outcomes.append(dict(widthPs=width, verdicts=verdicts, decision=decision))
        native['protocolGrid'] = dict(resolutionPs=step, outcomes=outcomes,
                                      scope='Single paired trials at each width; no minimum pulse width inferred.')
    save(out, dict(**native, **({'dataAdvancePs':data_advance_ps} if data_advance_ps else {}),probes=validations,**({'publication':ref(sweep_path)} if published_endpoint else {'sweep':ref(sweep_path)}), dataEdge='fall' if falling else 'rise', samples=rows,
         nextCenteredProbePs=resolution*(math.floor(centered/resolution)+1),
         scope='Diagnostic lower bounds for observing the always-open fault at 20% output change. '
               'Assumes unchanged slew, load, and fault response under time translation. '
               'A recommended width requires nominal and fault simulation. No cell constraint inferred.'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sweep', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--published-endpoint', action='store_true', help='Use the verified shortest published response as the fault-window reference')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--probe-ps', action='append', type=int)
    mode.add_argument('--probe-range-ps', nargs=2, type=int, metavar=('FIRST', 'LAST'),
                      help='Compare both protocols at every contract-grid width in the closed interval')
    mode.add_argument('--shortest-native', action='store_true', help='Test the shortest below-range pulse supported by this published native protocol')
    mode.add_argument('--auto-probe', action='store_true',
                      help='Simulate nominal and stuck-open cells on both sides of the estimated detection threshold')
    parser.add_argument('--data-advance-ps', type=int, default=0,
                        help='Advance the D edge for an explicit diagnostic probe at the same input slew')
    args = parser.parse_args()
    out = args.output.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.with_suffix(out.suffix+'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assess(args.sweep.resolve(), out, args.probe_ps, args.auto_probe, args.data_advance_ps, args.published_endpoint, args.probe_range_ps, args.shortest_native)
