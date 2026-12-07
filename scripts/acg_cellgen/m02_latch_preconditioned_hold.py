"""Probe an extracted latch after a data write at its published setup boundary."""
import argparse
from contextlib import contextmanager
from bisect import bisect_left, bisect_right
import fcntl
import math
from pathlib import Path

from dff_producer import crossings
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_latch_fault_window import verify_fault_deck
from m02_latch_narrow_response import capture, stimulus, verify_capture_process as verify_refined_process


def check_challenge_separation(hold, gate_ramp, data_ramp):
    # The gate must cross 80% before the opposing data edge crosses 20%.
    if min(gate_ramp, data_ramp) <= 0 or hold <= .3*(gate_ramp+data_ramp):
        raise ValueError('Data challenge overlaps the gate transition')


def prepared_deck(source, path, original_width, width, setup, hold, output, write_only=False, write_high=False, challenge_slew_ps=None):
    original = checked(source['deck']).read_text()
    text = stimulus(original,path,original_width,width)
    gate_name, data_name = ('VIN_G ', 'VIN_D ') if path=='direct' else ('VGATE_N ', 'VD ')
    gate, = [line for line in text.splitlines() if line.startswith(gate_name)]
    gate_values = list(map(float,gate.split('PWL(')[1].rstrip(')').split()))
    close = (gate_values[-10]+gate_values[-8])/2
    line, = [line for line in original.splitlines() if line.startswith(data_name)]
    prefix, points = line.split('PWL(')
    values = list(map(float,points.rstrip(')').split()))
    if values[1::2] != [0,0,1.8,1.8]:
        raise ValueError('Expected the published rising-data bench')
    half_ramp = (values[4]-values[2])/2
    # PWL endpoints span 100% of the supply. Slew is specified from 20% to 80%.
    if challenge_slew_ps is not None and challenge_slew_ps <= 0:
        raise ValueError('Challenge slew must be positive')
    challenge_half = half_ramp if challenge_slew_ps is None else challenge_slew_ps*1e-12/1.2
    check_challenge_separation(hold, gate_values[-8]-gate_values[-10], 2*challenge_half)
    # Write before closure, then drive the opposite state after the measured hold time.
    times = [values[0],close-setup-half_ramp,close-setup+half_ramp,
             close+hold-challenge_half,close+hold+challenge_half,values[-2]]
    if any(a>=b for a,b in zip(times,times[1:])):
        raise ValueError('Overlapping data transitions')
    final = 0 if write_only else 1.8
    levels = [1.8,1.8,0,0,final,final]
    pairs = zip(times,[1.8-v for v in levels] if write_high else levels)
    new = prefix+'PWL('+' '.join(f'{t:.17g} {v:g}' for t,v in pairs)+')'
    deck = original.replace(line,new)
    if output.exists() and output.read_text()!=deck:
        raise ValueError('Existing preconditioned stimulus differs')
    output.write_text(deck)
    return dict(deck=ref(output))


def waveform(binding,path):
    with checked(binding).open() as stream:
        channels=['time','v(sd_d)','v(sd_g)','v(sd_q)'] if path=='direct' else ['time','v(d)','v(gate_n)','v(q)']
        if stream.readline().lower().split()[:4]!=channels:
            raise ValueError('Unexpected probe channels')
        rows=[list(map(float,line.split()[:4])) for line in stream]
    if (not rows or any(len(row)!=4 or not all(map(math.isfinite,row)) for row in rows)
            or any(not 0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:]))):
        raise ValueError('Incomplete wave')
    return rows


def observe(binding,path,width,setup,hold,write_only=False,write_high=False,*,capture_output=False):
    rows=waveform(binding,path)
    if write_high:
        rows=[(t,1.8-d,g,1.8-q) for t,d,g,q in rows]
    close=crossings(rows,2,.9,True)[-1]
    reopen=crossings(rows,2,.9,False)[-1]
    write,=crossings(rows,1,.9,False)
    offsets=[(close-write,setup),(reopen-close,width)]
    if write_only:
        if crossings(rows,1,.36,True):
            raise ValueError('Reference data changed after the write')
    else:
        challenge,=crossings(rows,1,.9,True)
        offsets.append((challenge-close,hold))
    if max(abs(a-b) for a,b in offsets)>1e-12:
        raise ValueError('Measured stimulus offsets differ')
    before=[q for t,_,_,q in rows if write-100e-12<=t<write]
    gate_end=crossings(rows,2,1.44,False)[-1]
    opaque=crossings(rows,2,1.44,True)[-1]
    if not write_only:
        challenge_start,=crossings(rows,1,.36,True)
        challenge_end,=crossings(rows,1,1.44,True)
        if not opaque<challenge_start<challenge_end<gate_end-20e-12:
            raise ValueError('Data challenge overlaps the gate transition or sample window')
    held=[q for t,_,_,q in rows if gate_end-20e-12<=t<=gate_end]
    after=[q for t,_,_,q in rows if reopen+2e-9<t<reopen+3e-9]
    if not before or min(before)<1.44 or not held or not after:
        raise ValueError('Missing pre-write state or reopening observation')
    # The capture output is the measured response; classify it in the full contract window.
    if not capture_output and (max(after)>.36 if write_only else min(after)<1.44):
        raise ValueError('Control post-reopen state not established')
    if write_high:
        held=[1.8-v for v in held]
    return dict(minimumBeforeReopenV=min(held),maximumBeforeReopenV=max(held),
                closedEndState='low' if max(held)<=.36 else 'high' if min(held)>=1.44 else 'intermediate')


def move_reopening(prepared, path, previous, anchor, width, archived, destination):
    """Start from the original authenticated bench and move only the final reopening edge."""
    baseline = stimulus(checked(prepared['deck']).read_text(), path, previous, anchor)
    if baseline != checked(archived['deck']).read_text():
        raise ValueError('Reference bench differs from its published stimulus')
    prefix = 'VIN_G ' if path=='direct' else 'VGATE_N '
    gate, = [line for line in baseline.splitlines() if line.startswith(prefix)]
    head, points = gate.split('PWL(')
    values = points.rstrip(')').split()
    for i in (-6,-4):
        values[i] = format(float(values[i])+width-anchor,'.17g')
    times = list(map(float,values[::2]))
    if any(a >= b for a,b in zip(times,times[1:])) or times[-1]-times[-2] < 3e-9:
        raise ValueError('Reopening overlaps an edge or leaves insufficient observation time')
    text = baseline.replace(gate,head+'PWL('+' '.join(values)+')')
    if destination.exists() and destination.read_text()!=text:
        raise ValueError('Existing reopening stimulus differs')
    destination.write_text(text)
    return dict(deck=ref(destination))


def run(publication,output,width_ps,write_high=False,setup_margin_ps=0,anchor_file=None,challenge_delay_ps=None,challenge_slew_ps=None):
    meta=read(publication)
    template=load(meta['request'])
    prior=load(meta['response'])
    req=load(load(prior['shortSource'])['request'])
    pub=load(meta['publishedCheck'])
    if (pub['request']!=meta['request']['sha256'] or pub['gds']!=meta['storedGdsSha256']
            or template['testedHighPulse']!=prior['wideSource'] or template['extractedNetlist']!=req['extractedNetlist']
            or template['sourceProvenance']['latchMeasurements']['modelEntry']!=req['models']['entry']):
        raise ValueError('Different published latch')
    for source in [req['extractedNetlist'],*req['models']['files']]:
        checked(source)
    setup=max(load(template['constraints']['setup_D_rise' if write_high else 'setup_D_fall'])['bracket']['passedSeconds'].values())
    if setup_margin_ps < 0:
        raise ValueError('Setup margin must be nonnegative')
    setup += setup_margin_ps*1e-12
    anchor = read(anchor_file) if anchor_file is not None else None
    if anchor is not None:
        if challenge_delay_ps is not None and challenge_delay_ps != anchor.get('challengeDelayPs'):
            raise ValueError('Reopening must preserve the original challenge delay')
        challenge_delay_ps = anchor.get('challengeDelayPs')
        if challenge_slew_ps is not None and challenge_slew_ps != anchor.get('challengeSlewPs'):
            raise ValueError('Reopening must preserve the challenge slew')
        challenge_slew_ps = anchor.get('challengeSlewPs')
    limit = max(load(template['constraints']['hold_D_fall' if write_high else 'hold_D_rise'])['bracket']['passedSeconds'].values())
    hold = max(200e-12, limit) if challenge_delay_ps is None else challenge_delay_ps*1e-12
    if hold < limit or hold <= 0:
        raise ValueError('Challenge delay violates the published hold constraint')
    width=width_ps*1e-12
    if width<=hold+100e-12:
        raise ValueError('Data challenge does not fit before reopening')
    preparation_width = width
    if anchor is not None:
        if (anchor['publication'] != ref(publication) or anchor['widthPs'] == width_ps
                or anchor['setupSeconds'] != setup or anchor['holdSeconds'] != hold
                or anchor.get('writeState','low') != ('high' if write_high else 'low')):
            raise ValueError('Reference width belongs to a different experiment')
        preparation_width = anchor['widthPs']*1e-12
    results={}
    for path in ('direct','independent'):
        source=prior['paths'][path]['short'][0]
        includes=[line.split(maxsplit=1)[1].strip('"') for line in checked(source['deck']).read_text().splitlines()
                  if line.lower().startswith('.include ')]
        if includes!=[str(checked(req['models']['entry'])),str(checked(req['extractedNetlist']))]:
            raise ValueError('Published stimulus uses a different model or extracted circuit')
        prepared=prepared_deck(source,path,prior['assessedSeconds'],preparation_width,setup,hold,output/(path+'.sp'),write_high=write_high,challenge_slew_ps=challenge_slew_ps)
        source_width = prior['assessedSeconds']
        if anchor is not None:
            previous_pair = anchor['paths'][path]
            verify_fault_deck(previous_pair,path)
            check_reference_deck(previous_pair,path,write_high)
            prepared = move_reopening(prepared,path,source_width,preparation_width,width,
                                      previous_pair['capture'],output/(path+'-reopened.sp'))
        capture_width = width if anchor is not None else source_width
        pair={}
        for kind in ('capture','fault'):
            item=capture(prepared,path,req,capture_width,width,output/path/kind,
                         always_open=kind=='fault',raw_wave=True)
            pair[kind]=dict(**item,**observe(item['wave'],path,width,setup,hold,write_high=write_high,capture_output=kind=='capture'))
        verify_fault_deck(pair,path)
        reference=prepared_deck(source,path,prior['assessedSeconds'],preparation_width,setup,hold,output/(path+'-write-only.sp'),write_only=True,write_high=write_high,challenge_slew_ps=challenge_slew_ps)
        if anchor is not None:
            reference = move_reopening(reference,path,source_width,preparation_width,width,
                                       previous_pair['writeOnly'],output/(path+'-write-only-reopened.sp'))
        item=capture(reference,path,req,capture_width,width,output/path/'write-only',raw_wave=True)
        pair['writeOnly']=dict(**item,**observe(item['wave'],path,width,setup,hold,write_only=True,write_high=write_high))
        check_reference_deck(pair,path,write_high)
        results[path]=pair
    target, opposite = ('high','low') if write_high else ('low','high')
    states={}
    for path,pair in results.items():
        if pair['writeOnly']['closedEndState']!=target:
            states[path]='write-reference-unsettled'
        elif pair['fault']['closedEndState']!=opposite:
            states[path]='fault-not-visible'
        else:
            states[path]={target:'held',opposite:'lost','intermediate':'inconclusive'}[pair['capture']['closedEndState']]
    distinguishes=all(state=='held' for state in states.values())
    save(output/'verification.json',dict(publication=ref(publication),setupSeconds=setup,holdSeconds=hold,
         distinguishesTransparentFault=distinguishes,diagnosticByPath=states,
         widthPs=width_ps,paths=results,qualifiedMinimumHighPulseSeconds=None,**(dict(writeState=target) if write_high else {}),
         **(dict(challengeDelayPs=challenge_delay_ps) if challenge_delay_ps is not None else {}),
         **(dict(challengeSlewPs=challenge_slew_ps) if challenge_slew_ps is not None else {}),
         **(dict(reopeningReference=ref(anchor_file)) if anchor is not None else {}),
         **(dict(setupMarginPs=setup_margin_ps) if setup_margin_ps else {})))


def check_reference_deck(pair,path,write_high=False):
    nominal=checked(pair['capture']['deck']).read_text()
    reference=checked(pair['writeOnly']['deck']).read_text()
    prefix='VIN_D ' if path=='direct' else 'VD '
    data,=[line for line in nominal.splitlines() if line.startswith(prefix)]
    fixed,=[line for line in reference.splitlines() if line.startswith(prefix)]
    head,points=data.split('PWL(')
    values=points.rstrip(')').split()
    if list(map(float,values[1::2]))!=([0,0,1.8,1.8,0,0] if write_high else [1.8,1.8,0,0,1.8,1.8]):
        raise ValueError('Unexpected preconditioned data pulse')
    values[-3]=values[-1]='1.8' if write_high else '0'
    if head+'PWL('+' '.join(values)+')'!=fixed or nominal.replace(data,fixed)!=reference:
        raise ValueError('Write-only reference differs outside the data challenge')


def window_probe(publication,output,short_file,wide_file,write_high=False):
    """Use the wide write-only and fault traces to select one actual shorter-gate experiment."""
    short,wide=(read(f) for f in (short_file,wide_file))
    paths=('direct','independent')
    target,opposite=('high','low') if write_high else ('low','high')
    if (any(r.get('writeState','low')!=target for r in (short,wide)) or not short['widthPs']<wide['widthPs'] or any(a['publication']!=ref(publication) for a in (short,wide))
            or short.get('setupMarginPs',0)!=wide.get('setupMarginPs',0)
            or any(short[k]!=wide[k] for k in ('setupSeconds','holdSeconds'))):
        raise ValueError('Observation windows require the same published latch and data timing')
    usable={}
    step=load(read(publication)['request'])['contract']['bracketPolicies']['pulse_G_high']['resolutionSeconds']*1e12
    if step<=0 or not math.isclose(step,round(step),abs_tol=1e-6) or round(step)<1:
        raise ValueError('Expected a positive integer-picosecond resolution')
    grid=range(short['widthPs']+round(step),wide['widthPs'],round(step))
    for path in paths:
        for label,record in [('short',short),('wide',wide)]:
            pair=record['paths'][path]
            if set(pair)!={'capture','fault','writeOnly'}:
                raise ValueError('Incomplete latch control inventory')
            verify_fault_deck(pair,path)
            check_reference_deck(pair,path,write_high)
            for kind,item in pair.items():
                row=observe(item['wave'],path,record['widthPs']*1e-12,
                            record['setupSeconds'],record['holdSeconds'],kind=='writeOnly',write_high,capture_output=kind=='capture')
                if any(item[k]!=v for k,v in row.items()):
                    raise ValueError('Endpoint differs from its waveform')
            observable = pair['writeOnly']['closedEndState']==target and pair['fault']['closedEndState']==opposite
            if observable != (label=='wide'):
                raise ValueError('Expected inconclusive short controls and observable wide controls')
        for kind in ('writeOnly','fault'):
            rows=waveform(wide['paths'][path][kind]['wave'],path)
            end=crossings(rows,2,1.44,False)[-1]
            expected = target if kind=='writeOnly' else opposite
            allowed=[]
            for width in grid:
                t=end-(wide['widthPs']-width)*1e-12
                window=[q for time,_,_,q in rows if t-20e-12<=time<=t]
                if window and (max(window)<=.36 if expected=='low' else min(window)>=1.44):
                    allowed.append(width)
            usable[path+'/'+kind]=allowed
    common=sorted(set(grid).intersection(*usable.values()))
    plan=dict(publication=ref(publication),short=ref(short_file),wide=ref(wide_file),
              stepPs=round(step),observableOnWideTraces=usable,probeWidthPs=common[0] if common else None)
    marker=output/'window-plan.json'
    if marker.exists() and read(marker)!=plan:
        raise ValueError('Existing observation plan uses different inputs')
    if not marker.exists() and (output/'verification.json').exists():
        raise ValueError('Destination already contains a separate probe')
    save(marker,plan)
    if common:
        run(publication,output,common[0],write_high,wide.get('setupMarginPs',0))


def screen_fixed_close(publication, reference_file, output):
    """Screen archived pre-reopening samples for a fail/pass pair worth simulating."""
    record = read(reference_file)
    if record['publication'] != ref(publication):
        raise ValueError('Fixed-close screen requires the same published latch')
    policy = load(read(publication)['request'])['contract']['bracketPolicies']['pulse_G_high']
    if policy['passDirection'] != 'increasing' or policy['constraintAcceptanceCriterion']['kind'] != 'state_only':
        raise ValueError('Screen requires an increasing state-based pulse contract')
    step_ps = policy['resolutionSeconds'] * 1e12
    if not math.isclose(step_ps, round(step_ps), abs_tol=1e-6) or round(step_ps) < 1:
        raise ValueError('Expected positive integer-picosecond resolution')
    step = round(step_ps)
    high = record.get('writeState', 'low') == 'high'
    target, opposite = ('high', 'low') if high else ('low', 'high')
    width = record['widthPs']
    grid = sorted(range(width, math.floor(record['holdSeconds'] * 1e12 + 100), -step))
    observed = {w: {} for w in grid}
    for path in ('direct', 'independent'):
        pair = record['paths'][path]
        verify_fault_deck(pair, path)
        check_reference_deck(pair, path, high)
        for kind in ('capture', 'fault', 'writeOnly'):
            item = pair[kind]
            actual = observe(item['wave'], path, width * 1e-12, record['setupSeconds'],
                             record['holdSeconds'], kind == 'writeOnly', high,capture_output=kind=='capture')
            if any(item[k] != v for k, v in actual.items()):
                raise ValueError('Stored sample differs from its waveform')
            rows = waveform(item['wave'], path)
            end = crossings(rows, 2, 1.44, False)[-1]
            times = [row[0] for row in rows]
            for w in grid:
                t = end - (width - w) * 1e-12
                window = [row[3] for row in rows[bisect_left(times, t - 20e-12):bisect_right(times, t)]]
                state = 'intermediate'
                if window and min(window) >= 1.44:
                    state = 'high'
                elif window and max(window) <= .36:
                    state = 'low'
                observed[w].setdefault(path, {})[kind] = state
    fail = []
    passed = []
    for w, paths in observed.items():
        if all(x['fault'] == opposite and x['writeOnly'] == target for x in paths.values()):
            if all(x['capture'] == opposite for x in paths.values()):
                fail.append(w)
            elif all(x['capture'] == target for x in paths.values()):
                passed.append(w)
    proposals = [(b-a, a, b) for a in fail for b in passed if a < b]
    bounds = list(min(proposals)[1:]) if proposals else None
    save(output, dict(reference=ref(reference_file), stepPs=step, screenedWidthsPs=grid,
                      observedStates=observed, lostWidthsPs=fail, heldWidthsPs=passed,
                      proposedFailPassPs=bounds, qualifiedMinimumHighPulseSeconds=None))


def refine_phase_samples(publication, record, path, folder, verify_only=False, *, step_ps=2.5):
    from m02_dff_event_refinement import finer_deck
    prior = load(read(publication)['response'])
    req = load(load(prior['shortSource'])['request'])
    template = load(read(publication)['request'])
    if template['extractedNetlist'] != req['extractedNetlist']:
        raise ValueError('Different extracted latch in refinement')
    width = record['widthPs']*1e-12
    result = {}
    for kind, item in record['paths'][path].items():
        work = folder/path/kind
        original = checked(item['deck']).read_text()
        inputs = [line.split(maxsplit=1)[1].strip('"') for line in original.splitlines()
                  if line.lower().startswith('.include ')]
        if inputs!=[str(checked(req['models']['entry'])),str(checked(req['extractedNetlist']))]:
            raise ValueError('Different archived model or circuit')
        fine = work/'refined.sp'
        text = finer_deck(original, step_ps=step_ps)
        if verify_only or (work/'raw-capture.json').is_file():
            archived = read(work/'raw-capture.json')
            expected = {key:ref(work/name) for key,name in
                        [('deck','bench.sp'),('wave','sample.dat'),('log','simulator.log')]}
            if (archived!=expected or fine.read_text()!=text
                    or checked(archived['deck']).read_text()!=stimulus(text,path,width,width)):
                raise ValueError('Archived refined phase evidence differs')
            if step_ps == 1.25:
                verify_refined_process(work, archived, req)
            result[kind] = archived
            continue
        work.mkdir(parents=True,exist_ok=True)
        if fine.exists() and fine.read_text()!=text:
            raise ValueError('Different stored refinement')
        fine.write_text(text)
        result[kind] = capture(dict(deck=ref(fine)),path,req,width,width,work,raw_wave=True)
        if step_ps == 1.25:
            verify_refined_process(work, result[kind], req)
    return result


def phase_windows(rows, start, end, state, policy):
    from sequential_latch_capacitance_v1 import window
    samples = window(rows,start,end,policy['maximumSampleGapSeconds'])
    return {role:dict(expectedLevel=state[role],startSeconds=start,endSeconds=end,
                 maxSampleGapSeconds=policy['maximumSampleGapSeconds'],
                 samples=[[row[0],row[index]] for row in samples])
            for index,role in enumerate(('D','G','Q'),1)}


def opaque_phase_status(outcomes, fault_end_volts, high_volts):
    # The always-transparent control must have propagated the high data by
    # the end of the same window used to judge the latch.
    if fault_end_volts < high_volts or outcomes['fault']['held'] or not outcomes['writeOnly']['held']:
        return 'inconclusive controls'
    return 'held' if outcomes['capture']['held'] else 'failed to hold'


def refined_folder(phase_file, row):
    if 'reusedPhase' in row:
        source = checked(row['reusedPhase'])
        if phase_file.parent.name!='window-refinement' or source!=phase_file.parent.parent/phase_file.name:
            raise ValueError('Unexpected source of previously refined samples')
        return source.parent/'refined-phase'
    return phase_file.parent/'refined-phase'


def check_opaque_phase(publication, probe, destination, refine=None, verify_only=False):
    """Check the declared data-change phase across the entire minimum observation window."""
    from sequential_bridge_contract import _windows, expected_metrics
    record = read(probe)
    if record['publication'] != ref(publication) or record.get('writeState','low') != 'low':
        raise ValueError('The published pulse_G_high phase requires writing low and challenging high')
    contract = load(read(publication)['request'])['contract']
    metrics = [m for m in expected_metrics(contract).values() if m.get('identity') == 'pulse_G_high']
    meta = metrics[0]
    if any(any(m[k]!=meta[k] for k in ('condition','windowPolicy','observationPhases')) for m in metrics):
        raise ValueError('Ambiguous pulse conditions or phase policies')
    phase, = meta['observationPhases']
    if phase['state'] != dict(D=1,G=1,Q=0) or not phase['insideSweepPulse']:
        raise ValueError('Unexpected opaque phase')
    policy = meta['windowPolicy']
    supply = meta['condition']['vddV']-meta['condition']['vssV']
    high = meta['condition']['vssV']+.8*supply
    results = {}
    if set(record['paths'])!={'direct','independent'}:
        raise ValueError('Both physical measurement paths are required')
    for path, pair in record['paths'].items():
        # Native timestamp precision can put a nominal 5 ps sample just beyond
        # the bridge's exact comparison, even with a valid SPICE exit status.
        needs_finer = path==refine or refine=='quarter-window'
        if refine in ('auto','window'):
            limit = policy['maximumSampleGapSeconds']*(1+1e-12)
            for item in pair.values():
                stamps = [row[0] for row in waveform(item['wave'],path)]
                if any(b-a > limit for a,b in zip(stamps,stamps[1:])):
                    needs_finer = True
                    break
        if refine=='window' and not needs_finer:
            rows = waveform(pair['capture']['wave'],path)
            challenge, = crossings(rows,1,high,True)
            opening = crossings(rows,2,high,False)[-1]
            closed = crossings(rows,2,high,True)[-1]
            threshold = max(challenge,closed)
            sampled = next(row[0] for row in rows if row[0]>threshold)
            duration = policy['minimumDurationSeconds']
            needs_finer = opening-sampled <= duration < opening-threshold
        if needs_finer and refine in ('auto','window'):
            raw = waveform(pair['capture']['wave'],path)
            challenge, = crossings(raw,1,high,True)
            closed = crossings(raw,2,high,True)[-1]
            opening = crossings(raw,2,high,False)[-1]
            # A complete observation cannot fit between the input thresholds.
            # Allow one original sample gap at either edge before ruling it out.
            margin = 2*policy['maximumSampleGapSeconds']
            if opening-max(challenge,closed)+margin < policy['minimumDurationSeconds']:
                # Previously archived runs may already include refined captures.
                needs_finer = verify_only and read(destination)['paths'][path].get('refinedSampling',False)
        reuse = {}
        if needs_finer:
            if refine=='window' and destination.parent.name=='window-refinement':
                base = destination.parent.parent/destination.name
                if verify_only:
                    saved = read(destination)['paths'][path]
                    if 'reusedPhase' in saved:
                        reuse['reusedPhase'] = saved['reusedPhase']
                elif base.is_file() and read(base)['paths'][path].get('refinedSampling'):
                    reuse['reusedPhase'] = ref(base)
                if reuse:
                    original_phase = load(reuse['reusedPhase'])
                    if (original_phase['probe']!=ref(probe) or original_phase['publication']!=ref(publication)
                            or not original_phase['paths'][path].get('refinedSampling')):
                        raise ValueError('Previously refined samples belong to another measurement')
            pair=refine_phase_samples(publication,record,path,refined_folder(destination,reuse),verify_only or bool(reuse),
                                      step_ps=1.25 if refine=='quarter-window' else 2.5)
        verify_fault_deck(pair,path)
        check_reference_deck(pair,path,False)
        rows = waveform(pair['capture']['wave'],path)
        close = crossings(rows,2,high,True)[-1]
        reopen = crossings(rows,2,high,False)[-1]
        challenge, = crossings(rows,1,high,True)
        start = next(row[0] for row in rows if row[0]>max(challenge,close))
        end = math.nextafter(start+policy['minimumDurationSeconds'],math.inf)
        result = dict(startSeconds=start,endSeconds=end,reopeningSeconds=reopen,refinedSampling=needs_finer,**reuse)
        results[path] = result
        if end >= reopen:
            result['status'] = 'insufficient observation time'
            continue
        low = meta['condition']['vssV']+.2*supply
        before_edge = crossings(rows,2,low,True)[-1]
        before_end = next(row[0] for row in reversed(rows) if row[0] < before_edge)
        after_end = rows[-1][0]
        outer = {}
        for name, finish in [('before',before_end),('after',after_end)]:
            begin = math.nextafter(finish-policy['minimumDurationSeconds'],-math.inf)
            state = meta[name]
            observation = phase_windows(rows,begin,finish,state,policy)
            outer[name] = {role:_windows({role:observation[role]},{role:level},meta['condition'],policy)
                           for role,level in state.items()}
        result['outerStates'] = outer
        outcomes = {}
        for kind, item in pair.items():
            state = dict(phase['state'])
            if kind=='writeOnly':
                state['D'] = 0
            observed = phase_windows(waveform(item['wave'],path),start,end,state,policy)
            inputs = {role:state[role] for role in ('D','G')}
            if not _windows({role:observed[role] for role in inputs},inputs,meta['condition'],policy):
                raise ValueError('Stimulus invalid during opaque phase: '+path+' '+kind)
            if kind == 'fault':
                fault_end_volts = observed['Q']['samples'][-1][1]
            outcomes[kind] = dict(held=_windows(observed,state,meta['condition'],policy),
                                  waveform=item['wave'],deck=item['deck'],simulatorLog=item['log'],
                                  samples=len(observed['Q']['samples']))
        result['observations'] = outcomes
        result['status'] = opaque_phase_status(outcomes, fault_end_volts, high)
    report = dict(publication=ref(publication),probe=ref(probe),phase=phase,policy=policy,
                  widthPs=record['widthPs'],paths=results,**(dict(refinedPath=refine) if refine else {}))
    if verify_only:
        stored = read(destination)
        if (refine in (None,'direct','independent') and stored.get('refinedPath')==refine
                and set(stored.get('paths', {}))==set(results)
                and all('refinedSampling' not in row for row in stored['paths'].values())):
            # Early receipts identify the half-step path once at report level.
            for path,row in stored['paths'].items():
                row['refinedSampling'] = path==refine
        if stored!=report:
            raise ValueError('Stored contract phase differs from its measured waveforms')
    else:
        save(destination,report)


def endpoint_issues(row):
    issues = []
    if row['status'] not in ('held', 'failed to hold'):
        issues.append(row['status'])
    for phase, states in row.get('outerStates', {}).items():
        for role, matched in states.items():
            if not matched and (phase!='after' or role!='Q'):
                issues.append(f'{phase}: {role} outside required level')
    return issues


def phase_window_budget(phase_file):
    """Separate physical time above both thresholds from time lost to sampling."""
    phase = read(phase_file)
    probe_file = checked(phase['probe'])
    probe = read(probe_file)
    publication = checked(phase['publication'])
    check_opaque_phase(publication, probe_file, phase_file, phase.get('refinedPath'), verify_only=True)
    contract = load(read(publication)['request'])['contract']
    from sequential_bridge_contract import expected_metrics
    metric = next(m for m in expected_metrics(contract).values() if m.get('identity') == 'pulse_G_high')
    condition = metric['condition']
    threshold = condition['vssV'] + .8 * (condition['vddV'] - condition['vssV'])
    minimum = phase['policy']['minimumDurationSeconds']
    results = {}
    for path, row in phase['paths'].items():
        capture = probe['paths'][path]['capture']
        if row.get('refinedSampling', phase.get('refinedPath') == path):
            capture = read(refined_folder(phase_file,row)/path/'capture/raw-capture.json')
        wave = waveform(capture['wave'], path)
        data_high, = crossings(wave, 1, threshold, True)
        gate_high = crossings(wave, 2, threshold, True)[-1]
        reopening = crossings(wave, 2, threshold, False)[-1]
        start = max(data_high, gate_high)
        if reopening != row['reopeningSeconds'] or not start <= row['startSeconds'] < reopening:
            raise ValueError('Window timing differs from the verified pulse phase')
        results[path] = dict(wave=capture['wave'], simultaneousHighSeconds=reopening-start,
                             samplingDelaySeconds=row['startSeconds']-start,
                             availableSampledSeconds=reopening-row['startSeconds'],
                             continuousSlackSeconds=reopening-start-minimum)
    return dict(phase=ref(phase_file),widthPs=phase['widthPs'],minimumDurationSeconds=minimum,paths=results)


def scan_phase(publication, probe, phase, *, required_paths=()):
    """Reuse an authenticated phase and refine a recoverable sampling-window miss."""
    exists = phase.is_file()
    mode = read(phase).get('refinedPath') if exists else 'auto'
    check_opaque_phase(publication, probe, phase, mode, verify_only=exists)
    current = phase
    for refinement, folder in (('window','window-refinement'), ('quarter-window','quarter-window')):
        rows = read(current)['paths']
        missing = [path for path,row in rows.items() if row['status']=='insufficient observation time'
                   and (refinement=='quarter-window' or not row.get('refinedSampling', mode==path))]
        if not missing:
            continue
        issues = {path: endpoint_issues(row) for path, row in rows.items()}
        unresolved = [path for path in required_paths if issues[path]]
        sampling_only = ['insufficient observation time']
        targets = [path for path in missing if issues[path] == sampling_only
                   and (not required_paths or path in required_paths)]
        if not targets or any(issues[path] != sampling_only for path in unresolved):
            continue
        budget = phase_window_budget(current)['paths']
        if (any(budget[path]['continuousSlackSeconds'] <= 0 for path in unresolved)
                or not any(budget[path]['continuousSlackSeconds'] > 0 for path in targets)):
            continue
        current = phase.parent/folder/phase.name
        current.parent.mkdir(exist_ok=True)
        check_opaque_phase(publication,probe,current,refinement,verify_only=current.is_file())
    return current


def endpoint_status(row):
    if endpoint_issues(row):
        return 'inconclusive'
    if not row['outerStates']['after']['Q']:
        return 'failed post-state'
    return row['status']


@contextmanager
def probe_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory/'probe.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def refine_width_grid(low, high, step, measure):
    """Resolve each path independently; both use the same measured midpoint waveforms."""
    if step <= 0 or low >= high or low % step or high % step:
        raise ValueError('Pulse endpoints must lie on the increasing contract grid')
    measured = {low: measure(low), high: measure(high)}
    paths = ('direct', 'independent')
    failures = {'failed to hold', 'failed post-state'}
    if any(measured[high][path] != 'held' for path in paths):
        raise ValueError('Expected a passing reference on both measurement paths')
    while True:
        endpoints = {}
        candidates = []
        for path in paths:
            passed = min(w for w, states in measured.items() if states[path] == 'held')
            failed = max((w for w, states in measured.items() if states[path] in failures), default=None)
            if failed is not None:
                if failed >= passed:
                    raise ValueError('Measured pulse response contradicts increasing pass direction: '+path)
            # A short pulse can become unobservable before a real failure is
            # classified. Search the untested interval above that observation
            # limit without counting the inconclusive endpoint as a failure.
            # An inconclusive midpoint (for example, a failed control) does
            # not rule out a measurable device failure on either side of it.
            lower = failed if failed is not None else low
            if passed - lower > step:
                midpoint = lower + ((passed - lower) // (2 * step)) * step
                untested = (w for w in range(lower + step, passed, step) if w not in measured)
                candidate = min(untested, key=lambda w: abs(w - midpoint), default=None)
                if candidate is not None:
                    candidates.append(candidate)
            endpoints[path] = dict(failedPs=failed, passedPs=passed,
                                   resolved=failed is not None and passed-failed == step)
        if not candidates:
            return endpoints
        width = candidates[0]
        measured[width] = measure(width)


def repeat_width_bounds(publication, output, anchor, bounds, repeats, margin, challenge):
    """Acquire each resolved endpoint again and classify both paths from the repeat waveforms."""
    if type(repeats) is not int or repeats < 1:
        raise ValueError('Invalid pulse repeat count')
    expected = {}
    for path, bound in bounds.items():
        if bound['resolved']:
            for name, passed in [('failedPs',False), ('passedPs',True)]:
                expected.setdefault(bound[name], {})[path] = passed
    anchor_record = read(anchor)
    anchor_width = anchor_record['widthPs']
    trials = []
    for width, paths in sorted(expected.items()):
        for repeat in range(1,repeats+1):
            directory = output/f'repeated-bounds-{anchor_width}-margin{margin}'/f'{width}ps-{repeat}'
            with probe_lock(directory):
                source = directory/'verification.json'
                phase = directory/'opaque-phase.json'
                reference = anchor if width != anchor_width else None
                run(publication,directory,width,False,margin,reference,challenge,
                    challenge_slew_ps=anchor_record.get('challengeSlewPs'))
                if reference:
                    compare_reopening(anchor,source,directory/'reopening-comparison.json')
                phase = scan_phase(publication,source,phase,required_paths=tuple(paths))
                states = {path:endpoint_status(row) for path,row in read(phase)['paths'].items()}
                matched = all(states[path] == 'held' if passed else states[path] in
                              ('failed to hold','failed post-state') for path,passed in paths.items())
                trials.append(dict(widthPs=width,repeat=repeat,phase=ref(phase),states=states,matched=matched))
    return dict(trials=trials,confirmed=all(b['resolved'] for b in bounds.values())
                and bool(trials) and all(t['matched'] for t in trials))


def unobservable_reopening(phase_file, width):
    """Bound a shorter fixed-stimulus pulse using the continuous input crossings."""
    budget = phase_window_budget(phase_file)
    shift = (budget['widthPs'] - width) * 1e-12
    if width <= 0 or shift <= 0 or set(budget['paths']) != {'direct','independent'}:
        raise ValueError('Expected a shorter pulse and two measured input waveforms')
    available = {path:max(0., row['simultaneousHighSeconds'] - shift)
                 for path,row in budget['paths'].items()}
    # Leave one femtosecond for crossing interpolation. Sample placement alone
    # cannot exclude a width because the solver may choose a different grid.
    if all(value < budget['minimumDurationSeconds'] - 1e-15 for value in available.values()):
        return dict(reference=ref(phase_file), targetWidthPs=width,
                    maximumObservationSeconds=available, requiredSeconds=budget['minimumDurationSeconds'])
    return None


def scan_contract_width(publication, output, width, margin, challenge_delay_ps=None, challenge_slew_ps=None):
    wide = output/f'{width}-full-setup-margin{margin}'
    legacy_wide = output/str(width)
    if not wide.exists() and not margin and (legacy_wide/'verification.json').is_file():
        legacy = read(legacy_wide/'verification.json')
        if (legacy['publication']==ref(publication) and legacy['widthPs']==width and
                legacy.get('challengeSlewPs')==challenge_slew_ps and legacy.get('challengeDelayPs')==challenge_delay_ps and
                not legacy.get('setupMarginPs') and not legacy.get('reopeningReference') and
                legacy.get('writeState','low')=='low'):
            wide = legacy_wide
    phase_file = wide/'opaque-phase.json'
    with probe_lock(wide):
        probe = wide/'verification.json'
        if probe.is_file() or phase_file.exists():
            record = read(probe)
            if (record['publication']!=ref(publication) or record['widthPs']!=width
                    or record.get('setupMarginPs',0)!=margin or record.get('challengeDelayPs')!=challenge_delay_ps
                    or record.get('challengeSlewPs')!=challenge_slew_ps or record.get('reopeningReference')
                    or record.get('writeState','low')!='low'):
                raise ValueError('Stored reference differs from the requested fixed-width scan')
        else:
            run(publication, wide, width, setup_margin_ps=margin, challenge_delay_ps=challenge_delay_ps, challenge_slew_ps=challenge_slew_ps)
        phase_file = scan_phase(publication,probe,phase_file,required_paths=('direct','independent'))
    phase = read(phase_file)
    issues = {path: endpoint_issues(row) for path, row in phase['paths'].items()}
    report = dict(reference=ref(phase_file), referenceIssues=issues, qualifiedMinimumHighPulseSeconds=None)
    if all(endpoint_status(row)=='held' for row in phase['paths'].values()):
        short = output/f'from-{width}-margin{margin}-first-contract-width'
        archived = output/'first-full-contract-width'
        previous = archived/'width-selection.json'
        if previous.is_file() and read(previous)['reference']==ref(phase_file):
            short = archived
        with probe_lock(short):
            first_observable_contract_width(publication, phase_file, short, report_at_floor=True)
        selection = read(short/'width-selection.json')
        report.update(verdict=selection['verdict'], selection=ref(short/'width-selection.json'))
        lower = selection['testedPs']
        endpoint_states = selection.get('endpointByPath', {})
        samples = {width:phase_file}
        if 'result' in selection:
            samples[lower] = checked(selection['result'])
        upper = width
        if 'gridTrials' in selection:
            previous = selection['gridTrials'][-2]
            upper = previous['testedPs']
            samples[upper] = checked(previous['result'])
        if selection['verdict']=='passed at observation floor':
            candidate = selection['nextLowerPs']
            report['lowerGridMeasurements'] = []
            stimulus_floor = read(probe)['holdSeconds']+100e-12
            while candidate*1e-12 > stimulus_floor:
                target = output/f'measured-next-grid-{candidate}ps'
                phase_result = target/'opaque-phase.json'
                with probe_lock(target):
                    trial = target/'verification.json'
                    if not trial.is_file():
                        # Keep partial native attempts resumable under their original inputs.
                        if not any(entry.name != 'probe.lock' for entry in target.iterdir()):
                            excluded = unobservable_reopening(samples[lower], candidate)
                            if excluded is not None:
                                report['unobservableNextWidth'] = excluded
                                break
                        run(publication,target,candidate,False,margin,probe)
                    if read(trial)['widthPs']!=candidate:
                        raise ValueError('Different archived lower grid width')
                    compare_reopening(probe,trial,target/'reopening-comparison.json')
                    phase_result = scan_phase(publication,trial,phase_result)
                upper, lower = lower, candidate
                samples[lower] = phase_result
                endpoint_states = {path:endpoint_status(row) for path,row in read(phase_result)['paths'].items()}
                report['lowerGridMeasurements'].append(
                    dict(widthPs=lower,result=ref(phase_result),endpointByPath=endpoint_states))
                if any(state!='held' for state in endpoint_states.values()):
                    break
                candidate -= int(selection['stepPs'])
        has_failure = any(state in ('failed to hold', 'failed post-state') for state in endpoint_states.values())
        open_interval = 'inconclusive' in endpoint_states.values() and upper-lower > selection['stepPs']
        if has_failure or open_interval:
            policy = load(read(publication)['request'])['contract']['bracketPolicies']['pulse_G_high']
            if policy['passDirection']!='increasing':
                raise ValueError('Unsupported pulse pass direction')

            def measure(candidate):
                if candidate not in samples:
                    target = output/f'from-{width}-margin{margin}-refine-{candidate}'
                    with probe_lock(target):
                        run(publication,target,candidate,False,margin,probe)
                        compare_reopening(probe,target/'verification.json',target/'reopening-comparison.json')
                        phase_result = scan_phase(publication,target/'verification.json',target/'opaque-phase.json')
                    samples[candidate] = phase_result
                return {path:endpoint_status(row) for path,row in read(samples[candidate])['paths'].items()}

            bounds = refine_width_grid(lower, upper, int(selection['stepPs']), measure)
            if open_interval:
                report['verdict'] = ('measured failure above inconclusive endpoint'
                                     if any(b['failedPs'] is not None for b in bounds.values())
                                     else 'no measured failure above inconclusive endpoint')
            elif report.get('lowerGridMeasurements'):
                report['verdict'] = 'measured failure below predicted observation floor'
            report['measuredBrackets'] = dict(paths=bounds, samples={str(w):ref(f) for w,f in samples.items()},
                                               requiredRepeats=policy['repeats'])
            report['measuredBrackets']['repeatVerification'] = repeat_width_bounds(
                publication,output,probe,bounds,policy['repeats'],margin,challenge_delay_ps)
    else:
        report.update(verdict='reference did not establish a full-window pass',
                      referenceStatus={path: endpoint_status(row) for path,row in phase['paths'].items()})
    save(output/f'scan-{width}-margin{margin}.json', report)


def first_observable_contract_width(publication, phase_file, output, report_at_floor=False):
    """Hold the closing edge and data challenge fixed; place reopening on the contract grid."""
    phase = read(phase_file)
    original = checked(phase['probe'])
    record = read(original)
    if (phase['publication'] != ref(publication) or record['publication']!=phase['publication']
            or phase['widthPs']!=record['widthPs'] or set(phase['paths'])!={'direct','independent'}):
        raise ValueError('Phase check belongs to a different probe')
    policy = load(read(publication)['request'])['contract']['bracketPolicies']['pulse_G_high']
    step = policy['resolutionSeconds']*1e12
    if not step.is_integer() or step<=0:
        raise ValueError('Expected an integer ps grid')
    minimum = 0.
    for row in phase['paths'].values():
        if row['status']!='held' or not all(all(v.values()) for v in row['outerStates'].values()):
            raise ValueError('A passing full-window reference is required')
        # Reopening alone shifts in the daughter deck. Both full observed windows
        # must end strictly before the gate drops below the high threshold.
        minimum = max(minimum, record['widthPs']-(row['reopeningSeconds']-row['endSeconds'])*1e12)
    check_opaque_phase(publication,original,phase_file,phase.get('refinedPath'),verify_only=True)
    width = (math.floor(minimum/step)+1)*int(step)
    if width >= record['widthPs'] and report_at_floor:
        # Sampling can shift when the reopening edge moves. Measure the adjacent
        # shorter grid point even when the reference predicts insufficient time.
        width = ((record['widthPs']-1)//int(step))*int(step)
        if width*1e-12 <= record['holdSeconds']+100e-12:
            save(output/'width-selection.json', dict(reference=ref(phase_file), floorPs=minimum,
                 stepPs=step, testedPs=record['widthPs'], verdict='passed at data challenge floor',
                 result=ref(phase_file), endpointByPath={p:endpoint_status(r) for p,r in phase['paths'].items()},
                 qualifiedMinimumHighPulseSeconds=None))
            return
    if not 0 < width < record['widthPs']:
        raise ValueError('No shorter grid point with a complete observation window')
    trials = []
    target = output
    while True:
        target.mkdir(parents=True, exist_ok=True)
        trial = target/'verification.json'
        if not trial.exists():
            run(publication,target,width,False,record.get('setupMarginPs',0),original)
        elif read(trial)['widthPs'] != width:
            raise ValueError('Archived reopening trial has a different pulse width')
        compare_reopening(original,trial,target/'reopening-comparison.json')
        result = target/'opaque-phase.json'
        result = scan_phase(publication,target/'verification.json',result)
        measured = read(result)
        next_lower = width-int(step)
        lower_slack = {path:(row['reopeningSeconds']-row['endSeconds'])*1e12 - step
                       for path,row in measured['paths'].items()}
        outcomes = {path:endpoint_status(row) for path,row in measured['paths'].items()}
        trials.append(dict(testedPs=width,result=ref(result)))
        if all(state=='held' for state in outcomes.values()):
            if min(lower_slack.values())<=0:
                verdict = 'passed at observation floor'
            elif next_lower*1e-12 <= record['holdSeconds']+100e-12:
                verdict = 'passed at data challenge floor'
            else:
                width = next_lower
                target = output/f'grid-{width}ps'
                continue
        elif all(state in ('failed to hold','failed post-state') for state in outcomes.values()):
            verdict = 'failing endpoint below passing reference'
        elif any(state in ('failed to hold', 'failed post-state') for state in outcomes.values()):
            verdict = 'failing endpoint on one measurement path'
        else:
            verdict = 'inconclusive'
        selection = dict(reference=ref(phase_file),floorPs=minimum,stepPs=step,
             **trials[-1],endpointByPath=outcomes,verdict=verdict,nextLowerPs=next_lower,
             predictedNextLowerWindowSlackPs=lower_slack,qualifiedMinimumHighPulseSeconds=None)
        if len(trials)>1:
            selection['gridTrials'] = trials
        save(output/'width-selection.json',selection)
        return


def compare_reopening(anchor_file, current_file, output):
    anchor,current = (read(f) for f in (anchor_file,current_file))
    if (current['reopeningReference'] != ref(anchor_file) or anchor['widthPs'] == current['widthPs']
            or any(anchor.get(k)!=current.get(k) for k in ('publication','setupSeconds','holdSeconds','writeState','setupMarginPs','challengeSlewPs','challengeDelayPs'))):
        raise ValueError('Comparison requires the same published latch and data timing')
    write_high = current.get('writeState','low') == 'high'
    shift = (current['widthPs']-anchor['widthPs'])*1e-12
    states = {}
    for path,prefix in [('direct','VIN_G '),('independent','VGATE_N ')]:
        observed = []
        for item in (anchor,current):
            pair = item['paths'][path]
            verify_fault_deck(pair,path)
            check_reference_deck(pair,path,write_high)
            for kind,v in pair.items():
                row = observe(v['wave'],path,item['widthPs']*1e-12,item['setupSeconds'],item['holdSeconds'],
                              kind=='writeOnly',write_high,capture_output=kind=='capture')
                if any(row[k]!=v[k] for k in row):
                    raise ValueError('Stored sample differs from the waveform')
            observed.append({k:v['closedEndState'] for k,v in pair.items()})
        for kind in ('writeOnly','capture','fault'):
            before,after = [checked(item['paths'][path][kind]['deck']).read_text() for item in (anchor,current)]
            old,new = [next(line for line in text.splitlines() if line.startswith(prefix)) for text in (before,after)]
            if before.replace(old,new) != after:
                raise ValueError('Only the gate reopening may move')
            def points(line):
                return list(map(float,line.split('PWL(')[1].rstrip(')').split()))
            values = points(old)
            for i in (-6,-4):
                values[i] += shift
            new_values = points(new)
            if len(values)!=len(new_values) or any(abs(x-y)>1e-18 for x,y in zip(values,new_values)):
                raise ValueError('Gate changed outside the reopening edge')
        states[path] = observed
    wide = 1 if shift>0 else 0
    target,opposite = ('high','low') if write_high else ('low','high')
    wide_lost = all(pair[wide]==dict(capture=opposite,writeOnly=target,fault=opposite) for pair in states.values())
    save(output,dict(reference=ref(anchor_file),current=ref(current_file),widthsPs=[anchor['widthPs'],current['widthPs']],
         states=states,widerEndpointLostOnBothPaths=wide_lost,qualifiedMinimumHighPulseSeconds=None))


def compare_setup(first_file,second_file,output):
    """Check that only the time of the initial write changes between the two runs."""
    first,second=(read(path) for path in (first_file,second_file))
    first_margin,second_margin=(item.get('setupMarginPs',0) for item in (first,second))
    shift=(second_margin-first_margin)*1e-12
    if (shift<=0 or abs(second['setupSeconds']-first['setupSeconds']-shift)>1e-15
            or any(first[k]!=second[k] for k in ('publication','holdSeconds','widthPs'))
            or first.get('writeState','low')!=second.get('writeState','low')):
        raise ValueError('Comparison requires the same latch, pulse, polarity and hold with a later setup margin')
    write_high=first.get('writeState')=='high'
    rows={}
    for path,prefix in [('direct','VIN_D '),('independent','VD ')]:
        rows[path]={}
        for item in (first,second):
            pair=item['paths'][path]
            verify_fault_deck(pair,path)
            check_reference_deck(pair,path,write_high)
        for kind in ('capture','fault','writeOnly'):
            layouts=[]
            observations=[]
            for item in (first,second):
                sample=item['paths'][path][kind]
                deck=checked(sample['deck']).read_text()
                line,=[line for line in deck.splitlines() if line.startswith(prefix)]
                points=list(map(float,line.split('PWL(')[1].rstrip(')').split()))
                layouts.append((deck.replace(line,'DATA_STIMULUS'),points))
                row=observe(sample['wave'],path,item['widthPs']*1e-12,item['setupSeconds'],item['holdSeconds'],
                            kind=='writeOnly',write_high,capture_output=kind=='capture')
                if any(sample[key]!=value for key,value in row.items()):
                    raise ValueError('Stored state differs from sampled window')
                observations.append(row)
            base,updated=layouts
            expected=base[1].copy()
            if len(expected)!=12:
                raise ValueError('Expected a write and a challenge in the data stimulus')
            for i in (2,4):
                expected[i]-=shift
            if (base[0]!=updated[0] or len(updated[1])!=12
                    or any(abs(a-b)>1e-15 for a,b in zip(expected,updated[1]))):
                raise ValueError('Latch decks differ beyond the initial write time')
            rows[path][kind]=observations
    save(output,dict(first=ref(first_file),second=ref(second_file),advancePs=second_margin-first_margin,
                     observations=rows))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('publication',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('width_ps',type=int,nargs='?')
    p.add_argument('--challenge-slew-ps',type=int,help='20–80 percent slew of the opposing data transition for a fixed diagnostic probe')
    p.add_argument('--challenge-delay-ps',type=int,help='Delay from gate closure to the opposing transition for a fixed diagnostic probe')
    p.add_argument('--reopen-from',type=Path,help='Change only the reopening time of this fixed-width experiment')
    p.add_argument('--window-from',nargs=2,type=Path,metavar=('SHORT','WIDE'),help='Select one shorter probe from two archived control experiments')
    p.add_argument('--write-high',action='store_true',help='Write one before closure and challenge with zero')
    p.add_argument('--setup-margin-ps',type=int,default=0,help='Advance the initial write relative to its measured setup boundary')
    p.add_argument('--screen-fixed-close', type=Path, help='Screen an archived waveform for candidate fail and pass widths at fixed write timing')
    p.add_argument('--refine-phase-path',choices=['direct','independent','auto','window','quarter-window'],help='Refine the phase sampling (quarter-window uses 1.25 ps on both paths)')
    p.add_argument('--scan-contract-width',action='store_true',help='Measure a wide reference and automatically test the first observable grid width if it passes')
    p.add_argument('--measure-opaque-phase',action='store_true',help='Verify the contract phase after a fixed-width probe, refining sampling if required')
    p.add_argument('--first-contract-width-from',type=Path,help='Test the shortest observable grid width, or measure the adjacent shorter width when the reference is at the observation floor')
    p.add_argument('--check-opaque-phase',type=Path,help='Check the full published opaque-state window in a measured probe')
    p.add_argument('--compare-setup',nargs=2,type=Path,metavar=('FIRST','SECOND'),help='Verify two fixed-width experiments with different write times')
    a=p.parse_args()
    if a.challenge_delay_ps is not None or a.challenge_slew_ps is not None:
        if (a.width_ps is None or a.reopen_from
                or any(v is not None and v<=0 for v in (a.challenge_delay_ps,a.challenge_slew_ps))):
            p.error('Explicit challenge timing requires a fixed probe or contract scan and positive values')
    if a.scan_contract_width and (a.width_ps is None or a.write_high or a.reopen_from or a.measure_opaque_phase):
        p.error('A contract scan requires a fixed reference width and a low initial write')
    if a.measure_opaque_phase and (a.width_ps is None or a.write_high):
        p.error('Measuring the contract phase requires a fixed width and a low initial write')
    if a.refine_phase_path and not a.check_opaque_phase:
        p.error('Phase refinement requires --check-opaque-phase')
    if a.setup_margin_ps<0 or (a.window_from and a.setup_margin_ps):
        p.error('Use a nonnegative setup margin for fixed probes. Window selection inherits the archived margin.')
    if sum((a.width_ps is not None,bool(a.window_from),bool(a.compare_setup),bool(a.screen_fixed_close),bool(a.check_opaque_phase),bool(a.first_contract_width_from)))!=1:
        p.error('Select one fixed width, window selection, setup comparison, or fixed-close screen')
    if a.reopen_from and (a.width_ps is None or a.write_high or a.setup_margin_ps):
        p.error('Reopening requires a width and inherits the original write timing and polarity')
    with probe_lock(a.output):
        if a.scan_contract_width:
            scan_contract_width(a.publication.resolve(),a.output.resolve(),a.width_ps,a.setup_margin_ps,
                                a.challenge_delay_ps,a.challenge_slew_ps)
        elif a.first_contract_width_from:
            if a.write_high or a.setup_margin_ps:
                p.error('The shorter probe inherits the reference polarity and timing')
            first_observable_contract_width(a.publication.resolve(),a.first_contract_width_from.resolve(),
                                            a.output.resolve(),report_at_floor=True)
        elif a.check_opaque_phase:
            if a.write_high or a.setup_margin_ps:
                p.error('Opaque-phase verification inherits the archived stimulus')
            check_opaque_phase(a.publication.resolve(),a.check_opaque_phase.resolve(),a.output.resolve()/'opaque-phase.json',a.refine_phase_path)
        elif a.screen_fixed_close:
            if a.write_high or a.setup_margin_ps:
                p.error('Screening inherits the archived write timing and polarity')
            screen_fixed_close(a.publication.resolve(), a.screen_fixed_close.resolve(),
                               a.output.resolve() / 'fixed-close-screen.json')
        elif a.compare_setup:
            first,second=(f.resolve() for f in a.compare_setup)
            if (any(read(f)['publication']!=ref(a.publication.resolve()) for f in (first,second))
                    or a.write_high or a.setup_margin_ps):
                p.error('Setup comparison uses the supplied publication and inherits the recorded stimuli')
            compare_setup(first,second,a.output/'setup-comparison.json')
        elif a.window_from:
            window_probe(a.publication.resolve(),a.output.resolve(),*(f.resolve() for f in a.window_from),write_high=a.write_high)
        elif a.reopen_from:
            source = a.reopen_from.resolve()
            reference = read(source)
            run(a.publication.resolve(),a.output.resolve(),a.width_ps,reference.get('writeState','low')=='high',
                reference.get('setupMarginPs',0),source)
            compare_reopening(source,a.output.resolve()/'verification.json',a.output.resolve()/'reopening-comparison.json')
        else:
            run(a.publication.resolve(),a.output.resolve(),a.width_ps,a.write_high,a.setup_margin_ps,
                challenge_delay_ps=a.challenge_delay_ps,challenge_slew_ps=a.challenge_slew_ps)
        if a.measure_opaque_phase:
            check_opaque_phase(a.publication.resolve(),a.output.resolve()/'verification.json',
                               a.output.resolve()/'opaque-phase.json','auto')
