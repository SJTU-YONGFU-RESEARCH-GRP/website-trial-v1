"""Measure missing clock pulse widths for both DFFs selected by an M02 web candidate."""
import argparse
import fcntl
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from support_role_resolver import lib_groups


def observation_floor(meta):
    from decimal import Decimal, ROUND_FLOOR
    # inspect() reserves 10 ps at each edge and expands the observation by one ULP.
    duration = Decimal(str(meta['windowPolicy']['minimumDurationSeconds']))*Decimal(10)**12
    return int((duration+20).to_integral_value(rounding=ROUND_FLOOR))+1


def verified_clock_bracket(proof, level, master, selected_request=None):
    parent = load(proof['request'])
    selected = parent if selected_request is None else selected_request
    fields = ('master','cellName','function','pins','asyncControl','conditions','modelEntry','modelSection',
              'models','gds','extractedNetlist','timingEvidence','ngspice','spinit')
    def check_inputs(request):
        require(request['master']==master and all(request[k]==selected[k] for k in fields),
                'Clock endpoint uses a different physical or measurement input')
    check_inputs(parent)
    row = proof['bounds'][level]
    bounds = load(row['source'])
    lo, hi = row['failPassPs']
    policy = bounds['policy']
    require(bounds['master']==master and bounds['candidate']==proof['candidate']
            and bounds.get('metric', 'pulse_C_'+str(bounds.get('level')))=='pulse_C_'+level
            and bounds['endpointsPs']==[lo, hi] and row['openstaPs']==hi and 0<lo<hi
            and (hi-lo)*1e-12<=policy['resolutionSeconds'] and policy['passDirection']=='increasing'
            and policy['repeats']>=2 and bounds['repeatedStatesAgree'] is True,
            'Clock endpoint identity or bracket differs')
    for width, state in [(lo,'failed-state-sequence'), (hi,'captured-held-recaptured')]:
        repeats = bounds['endpointRepeats'][str(width)]
        for side in ('direct','independent'):
            paths = set()
            for item in repeats:
                if 'path' in item:
                    comparison = load(item)
                    require(comparison['agrees'] is True and comparison[side]==state
                            and comparison['widthPs']==width, 'Different paired clock endpoint')
                    trial = load(comparison['inputs']['trial'])
                    check_inputs(load(trial['inputs']['request']))
                    require(trial['widthPs']==width and trial['inputs']['level']==level
                            and trial['state']==state,
                            'Different clock trial')
                    record = trial if side=='direct' else comparison
                else:
                    record = load(item[side])
                    inputs = record['inputs']
                    if 'screen' in inputs:
                        screen = load(inputs['screen'])['inputs']
                        require(side=='direct' and screen['level']==level, 'Different direct clock screen')
                        request = screen['request']
                    else:
                        require(inputs['side']==side, 'Different clock measurement side')
                        request = inputs['request']
                    check_inputs(load(request))
                    require(level=='low' and inputs['widthPs']==width
                            and record['state']==state,
                            'Different edge-relative clock endpoint')
                paths.add(checked(record['waveform']))
            require(len(paths)==len(repeats)==policy['repeats'], 'Missing independent clock repetitions')
    return dict(source=row['source'], failPassPs=[lo,hi], repeats=policy['repeats'])


def inspect(release):
    delivery = read(release/'delivery.json')
    web = load(delivery['qualification'])
    inputs = load(delivery['inputs'])
    require(delivery['candidate']==web['candidate'] and web['coordinate']==inputs['coordinate'],
            'Candidate or delivery coordinate differs')
    return inspect_web(checked(delivery['qualification']),inputs['pair'],include_brackets=False)


def inspect_web(qualification, pair=None, *, include_brackets=True):
    from m02_dff_clock_width_view import probe
    web = read(qualification)
    selected = load(web['plan'])['branches']['treatment']['liberty']
    library = checked(selected)
    readback = load(web['releaseReadback'])
    require(readback['liberty']==selected and readback['coordinate']==web['coordinate'],
            'Different selected clock library')
    if pair is None:
        pair = readback['cells']
    require(len(pair)==2,'Expected two selected DFF publications')
    cells = lib_groups(library.read_text(),'cell')
    inventory = {}
    for master, item in pair.items():
        request = load(item['template'])
        require(readback['cells'][master]['template']==item['template'] and request['master']==master,
                'Different clock-width template')
        body = lib_groups(cells[master],'pin')[request['pins']['CLK']]
        measured = readback['cells'][master].get('clockWidths',{})
        require(measured.get('source')==request.get('clockWidthEvidence'),'Different published clock-width source')
        widths = measured.get('openstaPs',{})
        require(set(widths)<= {'high','low'} and bool(widths)==bool(request.get('clockWidthEvidence')),
                'Published clock-width inventory differs from its measurement')
        if widths:
            proof=load(request['clockWidthEvidence'])
            from m02_clock_state_binding import effective_widths
            from m02_web_candidate_from_release import parent_characterization
            from m02_selected_dff_energy_tables import measurement_worker
            measurement = load(readback['cells'][master]['characterization'])['measurement']
            states = request.get('clockStateEvidence',{})
            require(states==measured.get('stateEvidence',{}),'Different clock state publication')
            updated = measurement_worker('--measure-clock-state',dict(request=request,measurement=measurement)) if states else {}
            require(proof['master']==master and widths==effective_widths(parent_characterization(request),measurement)
                    and measurement['clockWidths']['openstaPs']=={k:r['openstaPs'] for k,r in proof['bounds'].items()},
                    'Selected widths differ from their measurement')
        brackets = {}
        levels = {}
        with TemporaryDirectory() as temp:
            for level in ('high','low'):
                attributes = re.findall(r'\bmin_pulse_width_'+level+r'\s*:', body)
                if level in widths:
                    require(len(attributes)==1,'Missing or duplicate published clock-width attribute')
                    brackets[level]=updated[level] if level in updated else verified_clock_bracket(proof,level,master,request)
                    levels[level]=probe(request,library,level,widths[level],Path(temp))
                else:
                    require(not attributes,'Selected clock width lacks a measurement binding')
                    levels[level]=None
        inventory[request['function']]=dict(master=master,template=item['template'],publishedPs=levels)
        if include_brackets:
            inventory[request['function']]['brackets']=brackets
    require(set(inventory)=={'DFF_RESET','DFF_SET'},'Expected both selected DFF roles')
    return dict(candidate=web['candidate'],coordinate=web['coordinate'],qualification=ref(qualification),
                selectedLiberty=selected,cells=inventory)


def backend_quiet_states(web, library, liberty, cells, output):
    from m02_dff_quiet_leakage import quiet_states, state_id
    from m02_dff_quiet_leakage_view import probe as probe_leakage
    from m02_read_selected_dff_leakage import selected_tables
    members = {row['masterName']: row for row in read(library/'export/library-manifest.json')['selection']['cells']}
    references = web.get('dffSelectedQuiet', {})
    readings = {}
    counts = {}
    for cell in cells.values():
        request = load(cell['template'])
        master = cell['master']
        if 'selectedQuietEvidence' in request:
            record = load(references[master])
            require(record['source'] == request['selectedQuietEvidence']
                    and record['selectedLibrary'] == load(web['plan'])['branches']['treatment']['liberty']
                    and record['workflow'] == members[master]['workflowId']
                    and record['comparison'] == members[master]['evidence']['pathComparison'],
                    'Ibex quiet-state comparison belongs to a different selection')
            watts = record['watts']['direct']
            require(len(watts) == 12, 'Expected twelve measured static states')
            selected_tables(request, liberty, watts)
            states = {state_id(s): s for s in quiet_states('rising_'+request['asyncControl']['kind']+'_dff', 0)}
            require(states.keys() == watts.keys(), 'Effective library has unexpected static states')
            folder = output/'final-dff-leakage'/master
            folder.mkdir(parents=True, exist_ok=True)
            observed = probe_leakage(liberty, request, {key: (state, watts[key]) for key, state in states.items()}, folder)
            readings[master] = dict(source=references[master], openstaWatts=observed, log=ref(folder/'opensta.log'))
            counts[master] = len(observed)
    require(counts.keys() == references.keys(), 'Unexpected web quiet-state coverage')
    if readings:
        save(output/'final-dff-leakage'/'verification.json',
             dict(candidate=web['candidate'], liberty=ref(liberty), cells=readings))
    return counts


def backend_input_loads(web, liberty, cells):
    """Verify the three measured input capacitances on the effective synthesis Liberty."""
    from m02_dff_input_load import readback
    expected = {}
    for cell in cells.values():
        request = load(cell['template'])
        if 'fullEventLoadEvidence' in request:
            expected[cell['master']] = request
    binding = web.get('dffFullEventLoads')
    if not binding and not expected:
        return {}
    require(binding, 'Missing web full-event input loads')
    report = load(binding)
    require(report['candidate'] == web['candidate'] and report['coordinate'] == web['coordinate']
            and report['release'] == web['releaseReadback'] and report['plan'] == web['plan']
            and report['liberty'] == load(web['plan'])['branches']['treatment']['liberty']
            and report['cells'].keys() == expected.keys(), 'Different web input-load selection')
    result = {}
    for master, request in expected.items():
        row = report['cells'][master]
        pins = {request['pins'][key] for key in ('CLK', 'D', 'async')}
        require(row['source'] == request['fullEventLoadEvidence'] and pins == row['openstaPf'].keys(),
                'Different full-event input load or pin inventory for ' + master)
        result[master] = readback(liberty, master, {pin: {'maximumPf': value}
                                  for pin, value in row['openstaPf'].items()})
    return result


def preparation_target(output, library):
    """Retain interrupted preparation files and reuse the first completed attempt."""
    import os
    receipt=ref(library/'receipt.json')
    binding=output.with_name(output.name+'.source.json')
    bound=binding.exists()
    if bound:
        require(read(binding)==receipt, 'Ibex preparation belongs to a different library')
    attempt=output
    index=0
    while attempt.exists() and not (attempt/'inputs.json').exists():
        fd=os.open(attempt,os.O_DIRECTORY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        if not bound:
            prior=read(attempt/'merged-release-check.json')
            current=read(library/'merged-release-check.json')
            def identities(report):
                return {k:(v['template'],v['characterization']) for k,v in report['cells'].items()}
            require(prior['coordinate']==current['coordinate'] and identities(prior)==identities(current)
                    and checked(prior['liberty'])==attempt/'backend.lib',
                    'Interrupted Ibex preparation belongs to another source')
        index+=1
        attempt=output/('retry-'+str(index))
    if (attempt/'inputs.json').exists():
        require(read(attempt/'inputs.json')['receipt']==receipt,'Prepared inputs belong to another library')
    if not bound:
        save(binding,receipt)
    return attempt


def prepare_ibex(release, output, clock_pair=None, *, measure_clock_pair=False):
    with output.with_name(output.name+'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        library=checked(load(read(release/'delivery.json')['qualification'])['library']).parent
        target = preparation_target(output,library)
        result = check_ibex(release,target)
        if measure_clock_pair and (isinstance(measure_clock_pair,Path)
                                   or not (target/'clock-pair-replay.json').is_file()):
            from m02_capture_selected_clock_outputs import collect_pair
            folder = (measure_clock_pair.resolve() if isinstance(measure_clock_pair,Path)
                      else target/'clock-pair-acquisition')
            clock_pair = folder/'clock-output-pair.json'
            if clock_pair.is_file():
                require(read(clock_pair)['delivery'] == ref(release/'delivery.json'),
                        'Acquisition belongs to another delivery')
            else:
                clock_pair = checked(collect_pair(release/'delivery.json',folder,None,checked(result),True))
        replay_clock_pair(release,target,result,clock_pair)
        return result


def replay_clock_pair(release, target, widths, source=None):
    """Remember the last successful pair for subsequent resumes of this Ibex preparation."""
    from m02_capture_selected_clock_outputs import collect_pair
    marker = target/'clock-pair-replay.json'
    if source is None:
        if not marker.is_file():
            return
        registered = read(marker)
        require(registered['delivery'] == ref(release/'delivery.json'), 'Registered clock pair uses another release')
        source = checked(registered['source'])
    binding = ref(source)
    work = target/'measured-clock-pair'/binding['sha256']
    pair = collect_pair(release/'delivery.json',work,source,checked(widths),True)
    require(load(pair)['replayedFrom'] == binding, 'Replayed clock sources changed during preparation')
    save(marker,dict(delivery=ref(release/'delivery.json'),source=binding,widths=widths,pair=pair))


def backend_clock_outputs(delivery, widths, output):
    """Read the selected clock-to-Q delays and transitions from both effective libraries."""
    from m02_check_dff_clock_output import sta_clock_readback
    web = load(delivery['qualification'])
    release = load(web['releaseReadback'])
    inputs = load(widths['inputs'])
    selected = checked(release['liberty'])
    backend = checked(widths['liberty'])
    require(widths['candidate'] == delivery['candidate'] == web['candidate']
            and widths['qualification'] == delivery['qualification']
            and release['liberty'] == load(web['plan'])['branches']['treatment']['liberty']
            and inputs['receipt'] == web['library'] and inputs['views']['liberty'] == widths['liberty']
            and all(inputs['resolved'][key] == [str(backend)] for key in
                    ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES')),
            'Different selected or effective clock output library')
    cells = {}
    for master, cell in release['cells'].items():
        request = load(cell['template'])
        sources = [key for key in ('pairedClockReadback','clockReadback') if key in cell]
        if not sources:
            continue
        require(len(sources) == 1 and request['master'] == master, 'Ambiguous DFF clock source')
        source = cell[sources[0]]
        checked(source['log'])
        expected = {edge: dict(measuredDelayPs=row['delayPs'], measuredSlewPs=row['slewPs'])
                    for edge,row in source['picoseconds'].items()}
        readings = {name: sta_clock_readback(request, lib, expected, output/master/name)
                    for name,lib in [('web',selected),('ibex',backend)]}
        require(readings['web']['picoseconds'] == readings['ibex']['picoseconds'] == source['picoseconds'],
                'Ibex and web clock output differ for '+master)
        cells[master] = dict(template=cell['template'], source=source, **readings)
    if cells:
        save(output/'verification.json',dict(candidate=web['candidate'],qualification=delivery['qualification'],
             inputs=widths['inputs'], selected=release['liberty'], effective=widths['liberty'], cells=cells))


def joint_clock_power_views(release, widths_file, output):
    """Reuse registered waveforms for DFFs with both propagation and power evidence."""
    from m02_capture_selected_clock_outputs import acquire
    from m02_joint_dff_clock_power import build
    delivery_file = release/'delivery.json'
    qualification = read(delivery_file)['qualification']
    web = load(qualification)
    for master,cell in load(web['releaseReadback'])['cells'].items():
        request = load(cell['template'])
        if ('pairedClockEvidence' not in request or master not in web.get('dffSelectedQuiet', {})
                or master not in load(web['dffClockWidths'])['cells']):
            continue
        role = {'DFF_RESET':'reset','DFF_SET':'set'}[request['function']]
        work = output/master
        work.mkdir(parents=True,exist_ok=True)
        acquire(delivery_file,role,work,widths_file=widths_file)
        build(qualification,ref(work/'verification.json'),work/'joint-clock-power')


def check_backend_state_data(qualification, prepared, output):
    """Trace each state-measured DFF from the web selection to Ibex's resolved timing input."""
    from m02_read_dff_data_arcs import read_arcs
    web = read(qualification)
    inputs = read(prepared)
    source = load(web['releaseReadback'])
    timing = inputs['finalDffTiming']
    liberty = checked(inputs['views']['liberty'])
    require(inputs['receipt'] == web['library'] and timing['liberty'] == ref(liberty)
            and source['liberty'] == load(web['plan'])['branches']['treatment']['liberty']
            and all(inputs['resolved'][key] == [str(liberty)] for key in
                    ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES')),
            'Web selection and resolved Ibex inputs differ')
    expected = {master:load(row['template']) for master,row in source['cells'].items()}
    expected = {master:req for master,req in expected.items() if 'stateDataEvidence' in req}
    require(set(expected) == set(web.get('dffStateData',{})), 'Different state-data cell coverage')
    cells = {}
    for master,req in expected.items():
        selected = web['dffStateData'][master]
        manifest = load(req['stateDataEvidence'])
        measured = {arc:pair[1] for arc,pair in manifest['boundsPs'].items()}
        actual = read_arcs(req,liberty,output/master)
        require(selected['source'] == req['stateDataEvidence'] and measured == actual['picoseconds']
                and measured == selected['opensta']['picoseconds'] == timing['cells'][master]['dataPs'],
                'Ibex data constraints differ from web selection for '+master)
        cells[master] = dict(measurement=selected['source'],opensta=actual)
    if cells:
        save(output/'comparison.json',dict(candidate=web['candidate'],qualification=ref(qualification),
             inputs=ref(prepared),liberty=ref(liberty),cells=cells))


def verify_prepared_clocks(qualification, prepared, output):
    """Read the actual Ibex library and match each clock polarity to the web-selected cell."""
    from m02_dff_clock_width_view import probe
    inventory = inspect_web(qualification)
    web = read(qualification)
    published = load(web['dffClockWidths'])
    require(published['candidate']==web['candidate'] and published['coordinate']==web['coordinate']
            and published['plan']==web['plan'] and published['release']==web['releaseReadback']
            and published['liberty']==inventory['selectedLiberty'],
            'Published clock inventory belongs to another web candidate')
    inputs = read(prepared)
    liberty = checked(inputs['views']['liberty'])
    timing = inputs['finalDffTiming']
    release = load(inputs['releaseCheck'])
    base = checked(release['liberty'])
    from m02_ibex_dff_power import derive
    selected_cells = load(load(web['library'])['preparation']['assembly']['manifest'])['selection']['cells']
    power = inputs.get('dffEventPower')
    derived = derive(selected_cells,base,liberty if power else None,create=False)
    require(derived==power and (power['output']==ref(liberty) if power else base==liberty),
            'Backend power view differs from its measured clock parent')
    require(inputs['receipt']==web['library'] and inputs['coordinate']==inventory['coordinate']
            and timing['liberty']==inputs['views']['liberty']
            and timing['releaseCheck']==inputs['releaseCheck']
            and all(inputs['resolved'][key]==[str(liberty)] for key in ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES')),
            'Backend timing library or selected coordinate differs from web')
    rows = {}
    for role,cell in inventory['cells'].items():
        master = cell['master']
        template = cell['template']
        request = load(template)
        expected = {k:v for k,v in cell['publishedPs'].items() if v is not None}
        publication = published['cells'][master]
        require(publication['template']==template and publication['source']==request['clockWidthEvidence']
                and publication['openstaPs']==expected
                and publication.get('stateEvidence',{})==request.get('clockStateEvidence',{}),
                'Published web inventory differs from measured clock values')
        if request.get('clockStateEvidence') and not all(check['status']=='pass' for check in web['checks']):
            replay = web.get('dffClockStateReplay',{}).get(master,{})
            for level,source in request['clockStateEvidence'].items():
                measured = cell['brackets'][level]
                verified = replay.get('levels',{}).get(level,{})
                require(verified.get('source')==source and verified.get('failPassPs')==measured['failPassPs']
                        and verified.get('repeatedEndpointRuns')==4*measured['repeats'],
                        'Formal web clock replay differs from independently read endpoints')
        archived = release['cells'][master]
        require(archived['template']==template and archived['clockWidths']['openstaPs']==expected
                and archived['clockWidths'].get('stateEvidence',{})==request.get('clockStateEvidence',{})
                and timing['cells'][master]['clockWidthPs']==expected,'Prepared DFF clock evidence differs')
        observed = {}
        with TemporaryDirectory() as temp:
            for level,value in expected.items():
                observed[level] = probe(request,liberty,level,value,Path(temp))
        rows[role] = dict(master=master,template=template,openstaPs=observed,brackets=cell['brackets'])
    require(set(timing['cells'])=={cell['master'] for cell in inventory['cells'].values()},'Backend DFF selection differs')
    save(output,dict(candidate=web['candidate'],qualification=ref(qualification),inputs=ref(prepared),
                     webLiberty=inventory['selectedLiberty'],backendLiberty=ref(liberty),cells=rows))
    return ref(output)


def check_ibex(release, output):
    """Compare the web-selected widths with the effective Ibex synthesis library."""
    delivery = read(release/'delivery.json')
    web = load(delivery['qualification'])
    library = checked(web['library']).parent
    inventory = inspect(release)
    widths = load(web['dffClockWidths'])
    require(widths['candidate'] == inventory['candidate'] and widths['coordinate'] == inventory['coordinate']
            and widths['release'] == web['releaseReadback']
            and widths['liberty'] == inventory['selectedLiberty'] and widths['plan'] == web['plan']
            and library == Path(load(delivery['inputs'])['library']), 'Different web clock-width selection')
    expected = {}
    for cell in inventory['cells'].values():
        values = {level: value for level, value in cell['publishedPs'].items() if value is not None}
        if values:
            master = cell['master']
            request = load(cell['template'])
            expected_cell = dict(template=cell['template'],source=request['clockWidthEvidence'],openstaPs=values)
            if request.get('clockStateEvidence'):
                expected_cell['stateEvidence'] = request['clockStateEvidence']
            require(widths['cells'][master] == expected_cell,
                    'Web clock-width evidence differs for '+master)
            expected[master] = values
    require(expected and set(widths['cells']) == set(expected), 'Different measured clock-width coverage')
    cmd = [sys.executable, str(Path(__file__).with_name('m02_ibex_synthesis_from_export.py')),
           str(library), str(output), '--measured-buffer-domain', '--prepare-only']
    if (output/'inputs.json').is_file():
        cmd.append('--resume-prepared')
    subprocess.run(cmd, check=True)
    inputs = read(output/'inputs.json')
    liberty = checked(inputs['views']['liberty'])
    timing = inputs['finalDffTiming']
    require(inputs['receipt'] == web['library'] and timing['liberty'] == ref(liberty)
            and all(inputs['resolved'][key] == [str(liberty)] for key in
                    ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES')),
            'Ibex timing report selected a different library')
    observed = {master: row['clockWidthPs'] for master, row in timing['cells'].items() if 'clockWidthPs' in row}
    require(observed == expected, 'Ibex and web clock-width readbacks differ')
    if web.get('dffStateData') or any('stateDataEvidence' in load(cell['template']) for cell in inventory['cells'].values()):
        check_backend_state_data(checked(delivery['qualification']),output/'inputs.json',output/'state-data')
    quiet = backend_quiet_states(web, library, liberty, inventory['cells'], output)
    loads = backend_input_loads(web, liberty, inventory['cells'])
    if loads:
        save(output/'web-input-loads.json', dict(candidate=web['candidate'], web=web['dffFullEventLoads'],
             inputs=ref(output/'inputs.json'), liberty=ref(liberty), openstaPf=loads))
    from m02_selected_assertion_timing import confirm_backend, release_constraints
    qualification = checked(delivery['qualification'])
    confirm_backend(qualification, output/'inputs.json')
    paired_roles = []
    for row in load(web['releaseReadback'])['cells'].values():
        request = load(row['template'])
        if set(request.get('releaseEvidence',{}))=={'direct','libcharx'}:
            paired_roles.append(request['asyncControl']['kind'])
    if paired_roles:
        release_constraints(qualification,output/'selected-release-constraints.json',
                            paired_roles[0] if len(paired_roles)==1 else None,output/'inputs.json')
    pulse_dir = release/'independent-async-widths'
    if (pulse_dir/'comparison.json').is_file():
        from m02_confirm_async_widths import confirm, confirm_ibex
        qualification = checked(delivery['qualification'])
        with (pulse_dir/'.lock').open('a') as pulse_lock:
            fcntl.flock(pulse_lock,fcntl.LOCK_EX)
            confirm(qualification,pulse_dir)
            confirm_ibex(qualification,pulse_dir,output/'inputs.json')
    result = output/'web-clock-widths.json'
    save(result, dict(candidate=web['candidate'], qualification=delivery['qualification'],
                      inputs=ref(output/'inputs.json'), liberty=ref(liberty), openstaPs=observed, quietStates=quiet))
    backend_clock_outputs(delivery, read(result), output/'clock-output-comparison')
    masters={cell['master'] for cell in inventory['cells'].values()}
    if set(quiet)==masters and set(inputs.get('dffEventPower',{}).get('cells',{}))==masters:
        from m02_selected_dff_quiet_views import verify_joint_backend
        verify_joint_backend(read(result),delivery,quiet,output)
    joint_clock_power_views(release,result,output/'measured-clock-power')
    return ref(result)


def width_publication(cell, view, catalog, target):
    from m02_advance_dff_candidate import verified_change
    template = load(cell['template'])
    proof = load(view)
    scale = template['sourceProvenance']['thresholdVariant']['scale']
    entry, = [row for row in read(catalog/'experimental-catalog.json')['cells']
              if row['master'] == cell['master'] and row['function'] == template['function']]
    require(proof['master'] == cell['master'] and proof['request'] == cell['template']
            and load(entry['config'])['charRuntime']['coordinateTemplates'][scale] == cell['template'],
            'Clock-width view or catalog selects a different source')
    require(set(proof['bounds']) == {'high','low'}, 'Both clock levels required for joint publication')
    with (target.parent/'width-publication.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not target.exists():
            from m02_platform_environment import platform_env
            subprocess.run([sys.executable, str(Path(__file__).with_name('m02_publish_dff_release.py')),
                            str(target), '--catalog', str(catalog), '--cell', entry['id'], '--scale', scale,
                            '--clock-widths', str(checked(view))], check=True, env=platform_env())
        request = verified_change(target)
    published = read(target/'published-check.json')
    widths = {level: row['openstaPs'] for level,row in proof['bounds'].items()}
    require(request == dict(template,clockWidthEvidence=view)
            and published['clockWidths'] == dict(source=view,openstaPs=widths)
            and ref(checked(published['liberty']))['sha256'] == ref(checked(proof['liberty']))['sha256'],
            'Published clock widths or selected Liberty differ')
    return target


def advance(release,out,inspect_only=False,fixtures=None):
    from m02_dff_clock_pulse_workflow import run
    from m02_dff_clock_width_view import build
    out.mkdir(parents=True,exist_ok=True)
    with (out/'campaign.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        plan=inspect(release)
        plan_file=out/'inventory.json'
        if plan_file.exists():
            require(read(plan_file)==plan,'Existing clock-width campaign belongs to another selection')
        else:
            save(plan_file,plan)
        if inspect_only:
            return plan
        rows={}
        views={}
        publications=[]
        if fixtures:
            source=load(read(release/'delivery.json')['inputs'])
            catalog=checked(source['catalog']).parent
        for role,cell in plan['cells'].items():
            measured=[]
            for level,observed in cell['publishedPs'].items():
                if observed is not None:
                    continue
                folder=out/role/level
                job=run(release,cell['master'],level,folder)
                rows[role+'/'+level]=dict(status=job['status'],workflow=ref(folder/'workflow.json'))
                if job['status']=='unresolved':
                    pair=read(folder/'paired-endpoints.json')
                    bracket=pair['directFailPassPs']
                    if bracket and not pair['endpointStatesAgree']:
                        lower,upper=(pair['endpoints'][str(w)] for w in bracket)
                        if lower['independent']==upper['independent']==upper['direct']=='captured-held-recaptured':
                            from m02_repeat_dff_clock_bounds import repeat
                            bounds=repeat(release,folder,shared=True)
                            if bounds['repeatedStatesAgree']:
                                measured.append(folder/'shared-screen')
                                rows[role+'/'+level].update(status='measured',sharedWorkflow=ref(folder/'shared-screen/workflow.json'))
                            elif (folder/'shared-screen/unresolved.json').is_file():
                                rows[role+'/'+level]['sharedAttempt']=ref(folder/'shared-screen/unresolved.json')
                if (level=='low' and job['status']=='unresolved'
                        and read(folder/'paired-endpoints.json')['directFailPassPs'] is None):
                    from m02_dff_low_clock_endpoints import verify
                    bounds=verify(release,folder)
                    aligned=folder/'edge-relative'
                    if not bounds['repeatedStatesAgree'] and bounds['endpointsPs']:
                        from m02_dff_common_clock_bounds import shared
                        bounds=shared(release,folder)
                        aligned=aligned/'common-bracket'
                    rows[role+'/'+level]['alignedWorkflow']=ref(aligned/'workflow.json')
                    if bounds['repeatedStatesAgree']:
                        rows[role+'/'+level]['status']='measured'
                        measured.append(aligned)
                if job['status']=='measured':
                    measured.append(folder)
                save(out/'acquisition.json',dict(inventory=ref(plan_file),measurements=rows,views=views))
            if measured:
                target=out/role/('view-'+'-'.join(folder.name for folder in measured))
                build(release,cell['master'],measured,target)
                views[role]=ref(target/'verification.json')
                template=load(cell['template'])
                if 'fullEventLoadEvidence' in template:
                    selected=load(load(read(release/'delivery.json')['inputs'])['pair'][cell['master']]['publication'])
                    if selected.get('pairedEventPower'):
                        from m02_dff_paired_clock_width_views import paired_views
                        paired=target/'paired'
                        paired_views(release,target/'verification.json',paired)
                        for level in load(views[role])['bounds']:
                            rows[role+'/'+level]['pairedViews']=ref(paired/'verification.json')
                if fixtures and set(load(views[role])['bounds']) == {'high','low'}:
                    publication=width_publication(cell,views[role],catalog,out/role/'publication')
                    publications.append(publication)
                    for level in ('high','low'):
                        rows[role+'/'+level]['publication']=ref(publication/'published-check.json')
                save(out/'acquisition.json',dict(inventory=ref(plan_file),measurements=rows,views=views))
        if publications:
            import os
            from m02_platform_environment import platform_env
            os.environ['PATH']=platform_env()['PATH']
            from m02_advance_dff_candidate import advance as advance_candidate
            roles='-'.join(path.parent.name.lower() for path in publications)
            result=advance_candidate(release,publications[0],out/('candidate-'+roles),fixtures,
                                     second=publications[1] if len(publications)==2 else None)
            prepared = prepare_ibex(checked(result).parent, checked(result).parent/'ibex-preparation')
            save(out/'web-delivery.json',dict(previous=plan['qualification'],delivery=result,ibex=prepared))
        return rows


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('release','output'):
        parser.add_argument(key,type=Path)
    parser.add_argument('--prepare-ibex',action='store_true',help='Check the selected widths in prepared Ibex inputs')
    parser.add_argument('--inspect-only',action='store_true')
    parser.add_argument('--fixtures',type=Path,help='Publish measured DFFs and submit the updated eight-cell web candidate')
    pair_mode = parser.add_mutually_exclusive_group()
    pair_mode.add_argument('--measure-clock-pair',nargs='?',const=True,type=Path,metavar='DIRECTORY',
                           help='Acquire and register both selected DFF measurements; optionally resume a prior acquisition directory')
    pair_mode.add_argument('--clock-pair',type=Path,help='Replay a measured clock pair against the prepared Ibex library')
    args=parser.parse_args()
    if (args.clock_pair or args.measure_clock_pair) and not args.prepare_ibex:
        parser.error('Clock pair acquisition or replay requires --prepare-ibex')
    if args.prepare_ibex:
        print(prepare_ibex(args.release.resolve(),args.output.resolve(),args.clock_pair.resolve() if args.clock_pair else None,
                           measure_clock_pair=args.measure_clock_pair))
        sys.exit(0)
    print(advance(args.release.resolve(),args.output.resolve(),args.inspect_only,args.fixtures.resolve() if args.fixtures else None))
