"""Preserve and verify the original cell views behind a measured library export."""
import argparse
import fcntl
import os
import hashlib
from pathlib import Path
import re
import tempfile

from common_gds_assembly import parse, scale_structure
from m02_7t_dff_catalog import load, read, ref, save
from m02_ibex_synthesis_from_export import verify_export
from support_role_resolver import lef_blocks, lib_groups


def tokens(text):
    return re.findall(r'"(?:\\.|[^"\\])*"|[^\s"(){}:;,]+|[(){}:;,]', text)


def selected_release_templates(directory):
    receipt = read(directory/'receipt.json')
    point = receipt.get('coordinate')
    sampled = receipt.get('variables')
    if point is None and not sampled:
        return {}
    catalog = load(receipt['catalog'])
    scale = str(sampled['vth0Scale']) if sampled else {'v095':'0.95','v105':'1.05'}[point.split('-')[1]]
    selected = {}
    for item in receipt['preparation']['items']:
        if item['function'] not in ('DFF_SET','DFF_RESET'):
            continue
        master = item['actualMaster']
        entry, = [e for e in catalog['cells'] if e['id']==item['binding']['catalogEntry'] and e['master']==master]
        runtime = load(entry['config'])['charRuntime']
        if sampled and scale not in ('1','1.0'):
            template = runtime['coordinateTemplates'][scale]
        else:
            template = runtime.get('coordinateTemplates',{}).get(scale,runtime['bridgeTemplate'])
        request = load(template)
        if not request.get('releaseEvidence'):
            continue
        selected[master] = (item['function'],template,request)
    return selected


def verify_selected_dff_body(directory, cell, library):
    from measured_characterization_v1 import check_library_context
    master = cell['masterName']
    source = directory/'cell-views'/master/'source.lib'
    if not source.is_file():
        source = Path(cell['liberty']['path'])
    actual = ref(source)
    if actual['sha256'] != cell['liberty']['sha256']:
        raise ValueError('Archived DFF Liberty differs from the selected workflow')
    original, selected = source.read_text(), library.read_text()
    check_library_context(selected, original)
    if tokens(lib_groups(original,'cell')[master]) != tokens(lib_groups(selected,'cell')[master]):
        raise ValueError('Selected DFF cell differs from the measured platform library: '+master)
    return actual['sha256']


def selected_loads(full, conventional, library, measurement):
    """Verify the initial publication and return the loads actually used by this library."""
    from m02_dff_load_producer import verify_view
    if 'fullEventLoadEvidence' not in full:
        return verify_view(conventional,library,measurement)
    from m02_selected_full_load import inputs, verify
    from m02_ibex_finish_from_floorplan import checked
    _,_,cell,_ = inputs(full)
    prior = verify_view(conventional,checked(cell['baseLiberty']),measurement)
    current = verify(full,library,measurement)['openstaPf']
    return {pin:current[pin] for pin in prior}


def selected_clock_widths(request, library, measurement):
    from m02_dff_clock_width_producer import replay
    from m02_dff_clock_width_view import probe
    from measured_characterization_v1 import check_library_context
    from m02_clock_state_binding import effective_widths
    expected_widths = effective_widths(request,measurement)
    assertion=request.get('selectedAssertionEvidence')
    master = request['master']
    body_library = library
    waveform_bounds = {}
    from m02_selected_full_load import paired_parent
    if 'fullEventLoadEvidence' in request and paired_parent(request)==request:
        from m02_selected_full_load import inputs, verify
        verify(request,library,measurement)
        source,_,cell,_ = inputs(request)
        if source.get('schemaVersion') == 'acg.m02-waveform-event-loads.v1':
            if source.get('clockWidthEvidence') != request['clockWidthEvidence']:
                raise ValueError('Different clock and waveform publications')
            waveform_bounds = load(request['clockWidthEvidence'])['bounds']
        body_library = Path(cell['baseLiberty']['path'])
        if ref(body_library) != cell['baseLiberty']:
            raise ValueError('Clock parent Liberty differs from full-load evidence')
        request = {k:v for k,v in request.items() if k not in ('fullEventLoadEvidence','selectedQuietEvidence')}
    assertion_request=request
    request={k:v for k,v in request.items() if k!='selectedAssertionEvidence'}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        proof, rebuilt = replay(request, folder)
        selected, original = body_library.read_text(), rebuilt.read_text()
        if waveform_bounds:
            from m02_waveform_pair_producer import clocked_text
            selected = clocked_text(selected, request, waveform_bounds)
        if assertion:
            from m02_async_output_arc import add_arc
            from m02_dff_selected_assertion_producer import measurement as assertion_measurement
            arc=assertion_measurement(assertion_request,folder/'event')
            if measurement['selectedAssertion']!=arc:
                raise ValueError('Different measured assertion on the clock-width view')
            original=add_arc(request,rebuilt,arc)
        if body_library == library and 'stateData' in measurement:
            from m02_selected_full_load import apply_measured_state_data
            original = apply_measured_state_data(original,assertion_request,measurement)
        check_library_context(selected, original)
        normalize = tokens
        if body_library == library and 'selectedEventPower' in measurement:
            from m02_selected_full_load import verify
            from m02_dff_selected_event_producer import without_event_tables
            verify(request, library, measurement)
            normalize = without_event_tables
        if normalize(lib_groups(selected,'cell')[master]) != normalize(lib_groups(original,'cell')[master]):
            raise ValueError('Selected DFF differs from the replayed clock-width view')
        widths = {level:probe(request,library,level,expected_widths[level],folder)
                  for level,row in proof['bounds'].items()}
    result = dict(source=request['clockWidthEvidence'],openstaPs=widths)
    if measurement.get('clockWidths') != dict(source=result['source'],openstaPs={k:v['failPassPs'][1] for k,v in proof['bounds'].items()}):
        raise ValueError('Selected clock pulse widths differ from characterization')
    if 'clockState' in measurement:
        result['stateEvidence'] = {k:v['source'] for k,v in measurement['clockState'].items()}
    return result


def verify_release_arcs(directory, cells, library, output=None):
    from m02_publish_dff_release import sta_readback, sta_pulse_readback
    output = output or directory
    checked = {}
    for master,(function,template,request) in selected_release_templates(directory).items():
        cell, = [c for c in cells if c['masterName']==master]
        char_file = directory/'cell-characterizations'/(master+'.json')
        if not char_file.is_file():
            char_file = Path(cell['evidence']['characterization']['path'])
        measured = read(char_file)
        if (not measured['accepted'] or measured['master']!=master or measured['function']!=function
                or measured['request']['sha256']!=template['sha256']
                or ref(char_file)['sha256']!=cell['evidence']['characterization']['sha256']):
            raise ValueError('Merged library characterization mismatch for '+master)
        from m02_clock_state_binding import parent_request
        from m02_release_state_binding import resolve
        request,release_state = resolve(request,measured['measurement'])
        published_request = request = parent_request(request,measured['measurement'])
        request = {k:v for k,v in request.items() if k != 'asyncStateEvidence'}
        state_request = request if 'stateDataEvidence' in request else None
        request = {k:v for k,v in request.items() if k != 'stateDataEvidence'}
        full_request=request
        release = measured['measurement']['extractedRelease']
        if release['evidence']!=request['releaseEvidence'] or set(release['passSeconds'])!={'recovery','removal'}:
            raise ValueError('Missing selected release measurements for '+master)
        fixture=output/('sta-release-'+master)
        limits = dict(release['passSeconds'])
        if release_state:
            limits.update(release_state['passSeconds'])
        observed,log=sta_readback(request,library,limits,fixture)
        checked[master]=dict(template=template,characterization=ref(char_file),seconds=observed,log=ref(log))
        if release_state:
            checked[master]['releaseState'] = release_state
        if 'selectedAssertionEvidence' in request:
            from m02_dff_selected_assertion_producer import verify
            checked[master]['selectedAssertionReadback']=verify({k:v for k,v in request.items() if k not in ('fullEventLoadEvidence','selectedQuietEvidence')},library,measured['measurement'],fixture/'selected-assertion')
            request={k:v for k,v in request.items() if k!='selectedAssertionEvidence'}
        if 'fullEventLoadEvidence' in request:
            from m02_selected_full_load import verify as verify_full_load
            checked[master]['fullEventLoads']=verify_full_load(full_request,library,measured['measurement'])
            request={k:v for k,v in request.items() if k not in ('fullEventLoadEvidence','selectedQuietEvidence')}
        if 'clockWidthEvidence' in request:
            checked[master]['clockWidths']=selected_clock_widths(full_request,library,measured['measurement'])
            request={k:v for k,v in request.items() if k!='clockWidthEvidence'}
        if 'pairedClockEvidence' in request:
            from m02_dff_paired_clock_producer import verify_paired
            from m02_check_dff_clock_output import sta_clock_readback
            clock=verify_paired(request,library,measured['measurement'])
            checked[master]['pairedClockReadback']=sta_clock_readback(request,library,clock,fixture)
            request={k:v for k,v in request.items() if k!='pairedClockEvidence'}
        if 'wideAssertionEvidence' in request:
            from m02_dff_wide_assertion_producer import verify_wide
            checked[master]['wideAssertionReadback']=verify_wide(request,library,measured['measurement'],fixture/'wide-assertion')
            request={k:v for k,v in request.items() if k!='wideAssertionEvidence'}
        if 'extractedQuietEvidence' in request:
            from m02_dff_quiet_producer import verify_quiet
            from m02_read_selected_dff_leakage import compare as compare_quiet
            compare_quiet(request,library)
            checked[master]['quietLeakageWatts']=verify_quiet(request,library,measured['measurement'])
            request={k:v for k,v in request.items() if k!='extractedQuietEvidence'}
        if 'extractedInputLoadEvidence' in request:
            from m02_dff_loaded_clock_producer import load_context
            checked[master]['inputLoadPf']=selected_loads(full_request,load_context(full_request,request),library,measured['measurement'])
            if 'normalPower' in load(request['extractedInputLoadEvidence']):
                from m02_dff_power_producer import verify_power
                checked[master]['normalPower']=verify_power(request,library,measured['measurement'])
                checked[master]['normalPowerCellSha256']=verify_selected_dff_body(directory,cell,library)
            request={k:v for k,v in request.items() if k!='extractedInputLoadEvidence'}
        if 'extractedPulseEvidence' in request:
            pulse=measured['measurement']['extractedPulse']
            if pulse['evidence']!=request['extractedPulseEvidence']:
                raise ValueError('Missing selected async pulse measurements for '+master)
            from m02_async_state_liberty import effective_pulse
            pulse = effective_pulse(published_request,measured['measurement'])
            checked[master]['pulseLog']=sta_pulse_readback(request,library,pulse,fixture)
        if 'extractedDataEvidence' in request:
            from m02_read_dff_data_arcs import read_arcs, verify_data_readback
            observed_data=read_arcs(request,library,fixture/'data')
            verify_data_readback(state_request or request,measured['measurement'],observed_data)
            checked[master]['dataReadback']=observed_data
        if 'extractedClockEvidence' in request:
            from m02_dff_clock_producer import verify_clock
            from m02_check_dff_clock_output import sta_clock_readback
            clock=measured['measurement']['extractedClock']
            verify_clock({k:v for k,v in request.items() if k!='extractedAssertionEvidence'},library,clock)
            checked[master]['clockReadback']=sta_clock_readback(request,library,clock,fixture)
        if 'extractedAssertionEvidence' in request:
            from m02_async_output_arc import verify_assertion
            checked[master]['assertionReadback']=verify_assertion(request,library,measured['measurement'],fixture/'assertion')
    if checked:
        return save(output/'merged-release-check.json',dict(coordinate=read(directory/'receipt.json')['coordinate'],liberty=ref(library),cells=checked))


def archive(directory):
    # Export and downstream consumers may request verification of the same library together.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return archive_locked(directory)
    finally:
        os.close(fd)


def archive_locked(directory):
    masters, _, files = verify_export(directory)
    manifest = read(directory/'export/library-manifest.json')
    cells = manifest['selection']['cells']
    if sorted(c['masterName'] for c in cells) != sorted(masters.values()):
        raise ValueError('Source selection differs from completed masters')
    merged_lib = lib_groups(files['liberty'].read_text(), 'cell')
    merged_lef = lef_blocks(files['lef'].read_text(), 'MACRO')
    _, merged_shapes, grid, _ = parse(files['commonGds'].read_bytes())
    destination = directory/'cell-views'
    with tempfile.TemporaryDirectory(dir=directory) as stage:
        saved = destination if destination.exists() else Path(stage)/'cell-views'
        for cell in cells:
            name = cell['masterName']
            views = {}
            for role, extension in [('gds','gds'),('lef','lef'),('liberty','lib')]:
                binding = cell[role]
                path = saved/name/('source.'+extension)
                source = path if saved == destination else Path(binding['path'])
                data = source.read_bytes()
                if hashlib.sha256(data).hexdigest() != binding['sha256']:
                    raise ValueError(f'{name} {role} source checksum mismatch')
                if saved != destination:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                views[role] = data
            _, shapes, source_grid, _ = parse(views['gds'])
            scale = source_grid/grid
            if name not in shapes or scale != int(scale) or any(
                merged_shapes.get(key) != scale_structure(shape, int(scale)) for key, shape in shapes.items()
            ):
                raise ValueError(f'{name} GDS differs from selected source')
            for role, parser, group, merged in [('lef',lef_blocks,'MACRO',merged_lef),
                                                ('liberty',lib_groups,'cell',merged_lib)]:
                body = parser(views[role].decode(), group)[name]
                if tokens(body) != tokens(merged[name]):
                    raise ValueError(f'{name} {role} differs from selected source')
        if saved != destination:
            saved.rename(destination)
    measurements = directory/'cell-characterizations'
    with tempfile.TemporaryDirectory(dir=directory) as stage:
        saved = measurements if measurements.exists() else Path(stage)/'cell-characterizations'
        saved.mkdir(exist_ok=True)
        for cell in cells:
            binding = cell['evidence']['characterization']
            target = saved/(cell['masterName']+'.json')
            source = target if measurements.exists() else Path(binding['path'])
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != binding['sha256']:
                raise ValueError('Changed characterization: '+cell['masterName'])
            if saved != measurements:
                target.write_bytes(data)
        if saved != measurements:
            saved.rename(measurements)
    verify_release_arcs(directory,cells,files['liberty'])
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library', type=Path)
    parser.add_argument('--candidate-plan',type=Path,help='Read measured release arcs from the selected treatment Liberty')
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    directory = args.library.resolve()
    if bool(args.candidate_plan) != bool(args.output):
        parser.error('--candidate-plan and --output are required together')
    if args.candidate_plan:
        from m02_ibex_finish_from_floorplan import checked
        plan = read(args.candidate_plan)
        selected = checked(plan['branches']['treatment']['liberty'])
        cells = read(directory/'export/library-manifest.json')['selection']['cells']
        args.output.mkdir(parents=True,exist_ok=True)
        verified = verify_release_arcs(directory,cells,selected,args.output.resolve())
        if not verified:
            raise ValueError('No measured release constraints in selected export')
        print(verified)
    else:
        print(archive(directory))
