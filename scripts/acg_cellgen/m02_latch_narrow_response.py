"""Probe full-swing gate pulses below the original latch sweep at its original input slew."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import re
import subprocess
import uuid

from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_latch_reopen_delay import response
from dff_producer import crossings


def challenge_margins(binding, falling):
    """Time for the full 20%-80% data transition inside the 80%-high gate interval."""
    with checked(binding).open() as stream:
        next(stream)
        rows=[list(map(float,line.split()[:4])) for line in stream]
    first,last=(1.44,.36) if falling else (.36,1.44)
    start,=crossings(rows,1,first,not falling)
    end,=crossings(rows,1,last,not falling)
    # The independent fixture also pulses G while initializing the latch.
    close=crossings(rows,2,1.44,True)[-1]
    reopen=crossings(rows,2,1.44,False)[-1]
    in_gate=[(1.8-q if falling else q) for t,_,_,q in rows if close<=t<=reopen]
    return dict(beforePs=(start-close)*1e12,afterPs=(reopen-end)*1e12,
                fits=close<start<end<reopen,peakSampledOutputChangeV=max(in_gate))


def stimulus(source, path, previous, width):
    prefix = 'VIN_G ' if path == 'direct' else 'VGATE_N '
    gate, = [line for line in source.splitlines() if line.startswith(prefix)]
    head, points = gate.split('PWL(')
    values = list(map(float, points.rstrip(')').split()))
    # Both benches end with the four endpoints of the challenged gate pulse and a quiet tail.
    if values[-9::2] != [0, 1.8, 1.8, 0, 0]:
        raise ValueError('Unexpected final gate pulse')
    start, high, fall, end = values[-10:-2:2]
    if (abs((fall+end-start-high)/2 - previous) > 1e-12 or
            not math.isclose(high-start, end-fall, rel_tol=1e-6)):
        raise ValueError('Unexpected source width or slew')
    shift = (previous-width)/2
    if high+shift > fall-shift:
        raise ValueError('Width cannot reach full swing at this slew')
    for i in (-10,-8):
        values[i] += shift
    for i in (-6,-4):
        values[i] -= shift
    gate_new = head + 'PWL(' + ' '.join(format(x,'.17g') for x in values) + ')'
    body = source.replace(gate,gate_new)
    body,count = re.subn(r'(?m)^wrdata \S+ ', 'wrdata sample.dat ', body)
    if count != 1:
        raise ValueError('Unexpected waveform outputs')
    return body


def verify_capture_process(work, raw, request):
    process = read(work/'capture-process.json')
    if (not process['runId'] or type(process['simulatorExitCode']) is not int or process['simulatorExitCode'] != 0 or process['timedOut'] is not False
            or process['simulator'] != request['bindings']['simulator']
            or process['startup'] != request['ngspiceStartup']):
        raise ValueError('Invalid refined latch simulator receipt')
    for key, raw_key in [('deck', 'deck'), ('waveform', 'wave'), ('log', 'log')]:
        if process[key] != raw[raw_key]:
            raise ValueError('Refined latch process differs from capture: ' + key)
    checked(process['simulator'])
    checked(process['startup'])


def execute_capture(req, deck):
    """Record native process identity only after a successful measured capture."""
    out = deck.parent
    simulator = checked(req['bindings']['simulator'])
    startup = checked(req['ngspiceStartup'])
    log = out/'simulator.log'
    wave = out/'sample.dat'
    previous = wave.stat() if wave.exists() else None
    with log.open('w') as stream:
        result = subprocess.run([simulator,'-b',deck.name],cwd=out,check=True,timeout=180,
                                stdout=stream,stderr=subprocess.STDOUT,env=dict(os.environ,
                                HOME=str(out),SPICE_SCRIPTS=str(startup.parent),OMP_NUM_THREADS='1'))
    current = wave.stat()
    if not current.st_size or (previous and (previous.st_ino,previous.st_mtime_ns)==(current.st_ino,current.st_mtime_ns)):
        raise ValueError('Simulator did not produce a fresh waveform')
    save(out/'capture-process.json',dict(runId=str(uuid.uuid4()),simulator=ref(simulator),startup=ref(startup),
         simulatorExitCode=result.returncode,timedOut=False,deck=ref(deck),waveform=ref(out/'sample.dat'),log=ref(log)))


def capture(source, path, req, previous, width, out, always_open=False, falling_data=False, raw_wave=False, data_advance_ps=0, return_to_low=False, data_width_ps=None):
    out.mkdir(parents=True, exist_ok=True)
    deck, log, wave = [out/name for name in ('bench.sp','simulator.log','sample.dat')]
    text = stimulus(checked(source['deck']).read_text(), path, previous, width)
    if falling_data or data_advance_ps or return_to_low:
        prefix = 'VIN_D ' if path=='direct' else 'VD '
        line, = [row for row in text.splitlines() if row.startswith(prefix)]
        head,points=line.split('PWL(')
        pairs=list(map(float,points.rstrip(')').split()))
        if pairs[1::2]!=[0,0,1.8,1.8]:
            raise ValueError('Expected a single full-swing rising data challenge')
        if data_advance_ps:
            if not math.isfinite(data_advance_ps) or data_advance_ps < 0:
                raise ValueError("Expected a finite positive data advance")
            pairs[2] -= data_advance_ps*1e-12
            pairs[4] -= data_advance_ps*1e-12
            if not pairs[0] < pairs[2] < pairs[4] < pairs[6]:
                raise ValueError("Advanced transition outside stimulus")
        if return_to_low:
            if data_advance_ps:
                raise ValueError('Returning pulse requires the original data timing')
            center = (pairs[2]+pairs[4])/2
            ramp = pairs[4]-pairs[2]
            edges = [center-width/2+ramp, center-width/2+2*ramp,
                     center+width/2-2*ramp, center+width/2-ramp]
            if data_width_ps is not None:
                duration = data_width_ps*1e-12
                if not math.isfinite(duration) or duration<=ramp:
                    raise ValueError('Data pulse too short for two full transitions')
                edges = [center+offset for offset in (-(duration+ramp)/2,(-duration+ramp)/2,
                                                       (duration-ramp)/2,(duration+ramp)/2)]
            if not pairs[0]<edges[0]<edges[1]<edges[2]<edges[3]<pairs[6]:
                raise ValueError('Two full data transitions must fit inside gate closure')
            pairs = [pairs[0],0,edges[0],0,edges[1],1.8,edges[2],1.8,edges[3],0,pairs[6],0]
        if falling_data:
            pairs[1::2]=[1.8-value for value in pairs[1::2]]
        text=text.replace(line,head+'PWL('+' '.join(format(x,'.17g') for x in pairs)+')')
    if always_open:
        instance, gate, ground = ('Xcell','sd_g','sd_vss') if path=='direct' else ('XU1','GATE_N','VSSREF')
        line, = [row for row in text.splitlines() if row.startswith(instance+' ')]
        fields = line.split()
        if fields.count(gate)!=1 or fields[-1]!=req['circuit']['subckt']:
            raise ValueError('Unexpected latch in fault-control fixture')
        fields[fields.index(gate)] = ground
        text = text.replace(line,' '.join(fields))
    if deck.exists() and deck.read_text() != text:
        raise ValueError('Existing deck differs from stimulus')
    if not deck.exists():
        deck.write_text(text)
    record = out/('raw-capture.json' if raw_wave else 'capture.json')
    legacy = out/'capture.json'
    if raw_wave and legacy.is_file():
        archived = read(legacy)
        if any(archived[k] != ref(file) for k,file in [('deck',deck),('wave',wave),('log',log)]):
            raise ValueError('Archived acquisition differs')
    elif not record.exists():
        if (out/'capture-process.json').is_file():
            # The worker may have exited after SPICE completed but before classification.
            verify_capture_process(out,dict(deck=ref(deck),wave=ref(wave),log=ref(log)),req)
        else:
            execute_capture(req,deck)
    observation = dict(wave=ref(wave)) if raw_wave else response(wave,path,width,falling_data)
    item = dict(deck=ref(deck), log=ref(log), **observation)
    if record.exists() and read(record) != item:
        raise ValueError('Archived narrow-pulse capture differs')
    save(record,item)
    return item


def measure(publication, widths, out, falling_data=False):
    origin = read(publication)
    prior = load(origin['response'])
    template = load(origin['request'])
    req = load(load(prior['shortSource'])['request'])
    if (origin['storedLibertySha256'] != load(origin['publishedCheck'])['liberty']
            or req['extractedNetlist'] != template['extractedNetlist']
            or template['testedHighPulse'] != prior['wideSource']
            or not prior['distinguishesAtLowerEndpoint']):
        raise ValueError('Published latch response identity differs')
    for binding in [req['extractedNetlist'],*req['models']['files']]:
        checked(binding)
    previous = prior['assessedSeconds']
    out.mkdir(parents=True,exist_ok=True)
    rows = []
    with (out/'sweep.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        references={path:old['wideReferencePs'] for path,old in prior['paths'].items()}
        if falling_data:
            wide=load(prior['wideSource'])['widthSeconds']
            for path,old in prior['paths'].items():
                baseline=capture(old['short'][0],path,req,previous,wide,out/'wide-falling'/path,falling_data=True)
                references[path]=baseline['reopenToQPs']
        for ps in widths:
            width = ps*1e-12
            if not 0 < width < previous:
                raise ValueError('Expected a pulse below the previous test range')
            runs = {}
            for path,old in prior['paths'].items():
                source = old['short'][0]
                item = capture(source,path,req,previous,width,out/str(ps)/path,falling_data=falling_data)
                ratio = item['reopenToQPs']/references[path]
                fault = capture(source,path,req,previous,width,out/str(ps)/(path+'-always-open'),True,falling_data)
                fault_ratio = fault['reopenToQPs']/references[path]
                runs[path] = dict(capture=item, relativeDelay=ratio, matchesWide=abs(ratio-1)<=.05,
                                  fault=fault, faultRelativeDelay=fault_ratio, faultMatchesWide=abs(fault_ratio-1)<=.05)
            left,right = (runs[p]['capture']['reopenToQPs'] for p in ('direct','independent'))
            rows.append(dict(widthPs=ps, paths=runs, relativeAgreement=abs(left-right)/max(abs(left),abs(right),1e-12)))
        result=dict(publication=ref(publication), originalWidthSeconds=previous, rows=rows,
                    scope='Fixed-slew normal and always-open fault responses; no minimum inferred from a passing endpoint')
        if falling_data:
            result.update(dataEdge='fall',wideReferencePs=references)
        save(out/'sweep.json',result)
        states={}
        for row in rows:
            paths=row['paths'].values()
            if row['relativeAgreement']>.05 or any(v['faultMatchesWide'] for v in paths):
                state='inconclusive'
            elif all(v['matchesWide'] for v in paths):
                state='matches-wide'
            elif all(not v['matchesWide'] for v in paths):
                state='differs-from-wide'
            else:
                state='inconclusive'
            states[str(row['widthPs'])]=state
        save(out/'response-assessment.json',dict(sweep=ref(out/'sweep.json'),
             responseCriterion='reopening-delay-within-five-percent-of-wide',responseAtWidthPs=states,
             dataChallengeMargins={str(row['widthPs']):{p:{kind:challenge_margins(v[kind]['wave'],falling_data)
                                     for kind in ('capture','fault')} for p,v in row['paths'].items()} for row in rows},
             qualificationPolicy=req['contract']['bracketPolicies']['pulse_G_high'],
             qualifiedMinimumHighPulseSeconds=None))


def endpoint_state(publication, sweep_path):
    from m02_latch_fault_window import direct_state_check, verify_fault_deck
    origin = read(publication)
    prior = load(origin['response'])
    sweep = read(sweep_path)
    if sweep['publication'] != ref(publication) or sweep.get('dataEdge','rise') != 'rise':
        raise ValueError('Endpoint sweep belongs to a different stimulus or publication')
    row, = sweep['rows']
    pair = row['paths']['direct']
    verify_fault_deck(pair,'direct')
    source = prior['paths']['direct']['short'][0]
    return {kind:direct_state_check(pair[key],source,row['widthPs'])
            for kind,key in [('nominal','capture'),('alwaysOpen','fault')]}


def bracket_response(publication, output, plan_path):
    """Find adjacent measured grid points across the 5% reopening-delay criterion."""
    plan = read(plan_path)
    grid = sorted(plan['exploratoryWidthsPs'])
    low,high = 0,len(grid)-1
    measurements = {}
    def probe(index):
        width = grid[index]
        # Keep individual captures reusable across a resumed search.
        folder = output if index == 0 else output/'response-search'/str(width)
        measure(publication,[width],folder)
        assessment = folder/'response-assessment.json'
        observed = read(assessment)
        margins = observed['dataChallengeMargins'][str(width)]
        if not all(record['fits'] for side in margins.values() for record in side.values()):
            raise ValueError('Data transition outside the measured gate interval')
        state = observed['responseAtWidthPs'][str(width)]
        measurements[str(width)] = dict(assessment=ref(assessment),state=state,
                                        directStateCheck=endpoint_state(publication,folder/'sweep.json'))
        return state
    lower_state,upper_state = probe(low),probe(high)
    if lower_state == 'differs-from-wide' and upper_state == 'matches-wide':
        while high-low > 1:
            mid = (high+low)//2
            state = probe(mid)
            if state == 'differs-from-wide':
                low = mid
            elif state == 'matches-wide':
                high = mid
            else:
                break
    adjacent = (lower_state == 'differs-from-wide' and upper_state == 'matches-wide'
                and high-low == 1 and math.isclose(grid[high]-grid[low],plan['stepPs']))
    save(output/'response-bracket.json',dict(publication=ref(publication),plan=ref(plan_path),
         measurements=measurements,adjacentBracketPs=[grid[low],grid[high]] if adjacent else None,
         criterion='reopening-delay-within-five-percent-of-wide',qualifiedMinimumHighPulseSeconds=None))


def replay_endpoint(row, references, falling):
    from m02_latch_fault_window import verify_fault_deck
    if set(row['paths']) != {'direct', 'independent'}:
        raise ValueError('Missing endpoint measurement path')
    ratios = {}
    for path, pair in row['paths'].items():
        verify_fault_deck(pair, path)
        for kind, ratio_key in [('capture', 'relativeDelay'), ('fault', 'faultRelativeDelay')]:
            binding = pair[kind]['wave']
            measured = response(checked(binding), path, row['widthPs']*1e-12, falling)
            ratio = measured['reopenToQPs']/references[path]
            if (not math.isclose(ratio, pair[ratio_key], rel_tol=1e-10)
                    or not challenge_margins(binding, falling)['fits']):
                raise ValueError('Waveform differs from the measured response or stimulus')
            if kind == 'capture':
                ratios[path] = ratio
    return ratios


def cross_check_bracket(publication, bracket_file, output):
    """Challenge the two rising-data response endpoints with falling data at the same widths."""
    bracket = read(bracket_file)
    plan = load(bracket['plan'])
    endpoints = bracket['adjacentBracketPs']
    if (bracket['publication']!=ref(publication) or bracket['criterion']!='reopening-delay-within-five-percent-of-wide'
            or plan['publication']!=ref(publication)
            or not endpoints or len(endpoints)!=2 or not math.isclose(endpoints[1]-endpoints[0],plan['stepPs'])
            or any(w not in plan['exploratoryWidthsPs'] for w in endpoints)):
        raise ValueError('Expected an adjacent rising-data bracket for this published latch')
    rows = {}
    for width, expected in zip(endpoints,('differs-from-wide','matches-wide')):
        entry = bracket['measurements'][str(width)]
        assessment = load(entry['assessment'])
        sweep = load(assessment['sweep'])
        row, = sweep['rows']
        if (sweep['publication']!=ref(publication) or sweep.get('dataEdge','rise')!='rise'
                or row['widthPs']!=width or entry['state']!=expected
                or assessment['responseAtWidthPs'][str(width)]!=expected):
            raise ValueError('Rising endpoint differs from recorded sweep')
        references = {p:v['wideReferencePs'] for p,v in load(read(publication)['response'])['paths'].items()}
        rows[width] = dict(rise=entry['assessment'],riseState=expected,
                           riseDelayRatio=replay_endpoint(row, references, False))
    widths = [int(w) if float(w).is_integer() else w for w in endpoints]
    measure(publication,widths,output,falling_data=True)
    assessment = read(output/'response-assessment.json')
    falling = load(assessment['sweep'])
    if falling['dataEdge']!='fall' or falling['publication']!=bracket['publication']:
        raise ValueError('Wrong falling-data publication')
    for row in falling['rows']:
        width = row['widthPs']
        ratios = replay_endpoint(row, falling['wideReferencePs'], True)
        rows[width].update(fallState=assessment['responseAtWidthPs'][str(width)],fallDelayRatio=ratios,
                           fallReopenPs={p:v['capture']['reopenToQPs'] for p,v in row['paths'].items()})
    save(output/'cross-edge-bracket.json',dict(publication=ref(publication),risingBracket=ref(bracket_file),
         fallingAssessment=ref(output/'response-assessment.json'),endpoints=rows,
         bothEdgesBracketed=all(row['fallState']==row['riseState'] for row in rows.values()),
         criterion=bracket['criterion'],qualificationPolicy=assessment['qualificationPolicy'],
         qualifiedMinimumHighPulseSeconds=None))


def centered_probe(publication,output,bracket):
    from m02_latch_lower_endpoint import assess
    output.mkdir(parents=True,exist_ok=True)
    with (output/'centered-search.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        plan = output/'lower-endpoint-plan.json'
        assess(publication,plan,plan_only=True)
        policy = read(plan)
        available = policy['exploratoryWidthsPs']
        if not available:
            raise ValueError('No centered pulse fits below the published lower endpoint')
        width = min(available)
        measure(publication,[width],output)
        result = read(output/'response-assessment.json')
        margins = result['dataChallengeMargins'][str(width)]
        if not all(m['fits'] for path in margins.values() for m in path.values()):
            raise ValueError('Requested challenge does not fit the measured gate interval')
        result.update(lowerEndpointPlan=ref(plan),directStateCheck=endpoint_state(publication,output/'sweep.json'),
                      nativeStimulusSupported=width in policy['independentProtocol']['nativeProbeWidthsPs'])
        save(output/'centered-endpoint.json',result)
        if bracket:
            bracket_response(publication,output,plan)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('publication',type=Path)
    p.add_argument('output',type=Path)
    widths = p.add_mutually_exclusive_group(required=True)
    widths.add_argument('--width-ps',type=int,action='append')
    widths.add_argument('--cross-check-bracket',type=Path,metavar='RISING_BRACKET',
                        help='Check a measured rising-data response bracket with an opposite-polarity challenge')
    widths.add_argument('--shortest-centered',action='store_true',
                        help='Probe the shortest centered rising-data challenge on the published resolution grid')
    p.add_argument('--bracket-response',action='store_true',
                   help='Find adjacent fixed-slew widths across the wide-delay criterion with --shortest-centered')
    p.add_argument('--falling-data',action='store_true',help='Apply falling data with its own wide-pulse baseline')
    args=p.parse_args()
    publication,output = args.publication.resolve(),args.output.resolve()
    if args.bracket_response and not args.shortest_centered:
        p.error('--bracket-response requires --shortest-centered')
    if args.cross_check_bracket:
        if args.falling_data:
            p.error('--cross-check-bracket already measures falling data')
        cross_check_bracket(publication,args.cross_check_bracket.resolve(),output)
    elif args.shortest_centered:
        if args.falling_data:
            p.error('The centered lower endpoint plan requires rising data')
        centered_probe(publication,output,args.bracket_response)
    else:
        measure(publication,sorted(set(args.width_ps)),output,args.falling_data)
