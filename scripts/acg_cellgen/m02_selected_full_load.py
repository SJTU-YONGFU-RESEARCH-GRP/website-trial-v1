"""Read the full-load DFF library, including its measured quiet-state extension."""
from m02_dff_full_load_producer import inputs as original_inputs, verify as original_verify


def paired_parent(request):
    from m02_dff_paired_width_producer import extends_paired
    return {k:v for k,v in request.items() if k!='clockWidthEvidence'} if extends_paired(request) else request


def inputs(request):
    from m02_7t_dff_catalog import load
    if load(request['fullEventLoadEvidence']).get('schemaVersion') == 'acg.m02-waveform-event-loads.v1':
        from m02_waveform_pair_producer import sources
        from m02_ibex_finish_from_floorplan import checked
        timing, cell, row = sources(request)
        folder = checked(request['fullEventLoadEvidence']).parent
        view = cell['views']['direct']
        library = checked(dict(path=str(folder/view['file']),sha256=view['sha256']))
        return load(request['fullEventLoadEvidence']),row,cell,library
    request=paired_parent(request)
    return original_inputs({k:v for k,v in request.items() if k!='selectedQuietEvidence'})


def apply_measured_release(expected, request, measurement):
    if 'releaseState' not in measurement:
        return expected
    from m02_release_state_binding import resolve
    from m02_release_state_liberty import render
    bound = dict(request,releaseStateEvidence=measurement['releaseState']['source'])
    for key in ('stateData','asyncState'):
        if key in measurement:
            bound[key+'Evidence'] = measurement[key]['source']
    if 'clockState' in measurement:
        bound['clockStateEvidence'] = {k:v['source'] for k,v in measurement['clockState'].items()}
    _,record = resolve(bound,measurement)
    return render(expected,request,measurement['extractedRelease']['passSeconds'],record['passSeconds'])


def apply_measured_state_data(expected, request, measurement):
    state = measurement.get('stateData')
    if state is None:
        return apply_measured_release(expected,request,measurement)
    from m02_7t_dff_catalog import load
    from m02_dff_data_producer import render
    proof = load(state['source'])
    parent = load(proof['request'])
    if (request != parent or proof['master'] != request['master']
            or state['boundsPs'] != proof['boundsPs']):
        raise ValueError('Full-load and state timing records refer to different measurements')
    bounds = {arc:dict(failPassBracketPs=pair) for arc,pair in proof['boundsPs'].items()}
    expected = render(expected,request,bounds)
    if 'asyncState' in measurement:
        from m02_async_state_liberty import effective_pulse, update_pin
        bound = dict(request,stateDataEvidence=state['source'],asyncStateEvidence=measurement['asyncState']['source'])
        pulse = effective_pulse(bound,measurement)
        expected = update_pin(expected,request,measurement['extractedPulse']['passPs'],pulse['passPs'])
    if 'clockState' in measurement:
        from m02_clock_state_binding import effective_widths
        from m02_joint_clock_liberty import replace_clock_width
        updated = effective_widths(request,measurement)
        for level in measurement['clockState']:
            expected = replace_clock_width(expected,request,level,measurement['clockWidths']['openstaPs'][level],updated[level])
    return apply_measured_release(expected,request,measurement)


def verify(request,library,measurement):
    from m02_7t_dff_catalog import load
    if load(request['fullEventLoadEvidence']).get('schemaVersion') == 'acg.m02-waveform-event-loads.v1':
        return verify_waveform_loads(request,library,measurement)
    if 'selectedQuietEvidence' not in request:
        return original_verify(request,library,measurement)
    from m02_dff_selected_quiet_producer import sources
    from m02_selected_dff_quiet_views import render, require, selected_tables, checked
    from m02_dff_input_load import readback
    from m02_archive_library_views import tokens
    from measured_characterization_v1 import check_library_context
    from support_role_resolver import lib_groups
    parent=paired_parent(request)
    cell,_,rows=sources(parent)
    _,_,full,original=inputs(request)
    require(checked(cell['liberty']).read_bytes()==original.read_bytes(),'Different full-load parent')
    expected=render(request,original.read_text(),rows['direct'])
    if parent!=request:
        from m02_7t_dff_catalog import load
        from m02_dff_clock_width_view import add_width
        for level,row in load(request['clockWidthEvidence'])['bounds'].items():
            expected=add_width(expected,request,level,row['failPassPs'][1])
    if 'selectedEventPower' in measurement:
        from m02_dff_full_power_view import extend
        from m02_7t_dff_catalog import load
        source=request['fullEventLoadEvidence']
        expected,_,_,ledger=extend(expected,request,load(source)['cells'][request['master']],'direct')
        require(measurement['selectedEventPower']==dict(source=source,events=len(ledger),path='direct')
                and len(ledger)==36,'Selected event power record differs')
    expected=apply_measured_state_data(expected,request,measurement)
    actual=library.read_text()
    check_library_context(actual,expected)
    master=request['master']
    original_body=lib_groups(expected,'cell')[master]
    actual_body=lib_groups(actual,'cell')[master]
    if 'selectedEventPower' in measurement:
        from m02_read_selected_dff_events import table_values
        from m02_dff_selected_event_producer import without_event_tables
        require(without_event_tables(actual_body)==without_event_tables(original_body)
                and table_values(actual,request,paired=False)==table_values(expected,request,paired=False),
                'Selected DFF differs from measured loads, timing, leakage or event power')
    else:
        require(tokens(actual_body)==tokens(original_body),
                'Selected DFF differs from measured full-load and quiet-state tables')
    watts={side:{k:w for k,(_,w) in states.items()} for side,states in rows.items()}
    selected_tables(request,library,watts['direct'])
    require(measurement['selectedQuiet']==dict(source=request['selectedQuietEvidence'],watts=watts),
            'Different quiet-state characterization record')
    observed=dict(source=request['fullEventLoadEvidence'],openstaPf=readback(library,master,full['views']['direct']['pins']))
    require(measurement['fullEventLoads']==observed,'Different published full load')
    return observed

def verify_waveform_loads(request, library, measurement):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from m02_dff_complete_event_view import write_cell
    from m02_dff_full_power_view import extend
    from m02_waveform_quiet_publication import native_quiet_records
    from m02_selected_dff_quiet_views import render, require
    from m02_7t_dff_catalog import load
    from measured_characterization_v1 import check_library_context
    from support_role_resolver import lib_groups
    from m02_archive_library_views import tokens
    from m02_dff_input_load import readback
    proof,row,cell,source=inputs(request)
    master=request['master']
    with TemporaryDirectory() as tmp:
        require(write_cell(master,row,Path(tmp))==cell,'Full event charges differ from the recorded waveforms')
    quiet=native_quiet_records(load(proof['timingRequest']),request['selectedQuietEvidence'])
    require(all(measurement[key]==value for key,value in quiet.items()),'Stored waveform leakage differs')
    states={r['stateId']:(r['state'],r['leakageWatts']) for r in quiet['leakage']['states']}
    text,_,_,ledger=extend(source.read_text(),request,cell,'direct')
    expected=render(request,text,states)
    if 'clockWidthEvidence' in proof:
        from m02_waveform_pair_producer import clocked_text
        width = request['clockWidthEvidence']
        bounds = load(width)['bounds']
        require(width == proof['clockWidthEvidence'] and measurement['clockWidths'] ==
                dict(source=width, openstaPs={k:v['openstaPs'] for k,v in bounds.items()}),
                'Stored waveform clock constraints differ')
        expected = clocked_text(expected, request, bounds)
    expected=apply_measured_state_data(expected,request,measurement)
    actual=library.read_text()
    check_library_context(actual,expected)
    require(tokens(lib_groups(actual,'cell')[master])==tokens(lib_groups(expected,'cell')[master]),
            'Selected waveform cell differs from the measured timing or power library')
    binding=request['fullEventLoadEvidence']
    require(measurement['selectedEventPower']==dict(source=binding,events=len(ledger),path='direct'),
            'Selected waveform event inventory differs')
    observed=dict(source=binding,openstaPf=readback(library,master,cell['views']['direct']['pins']))
    require(observed==measurement['fullEventLoads'],'Selected waveform input loads differ')
    return observed
