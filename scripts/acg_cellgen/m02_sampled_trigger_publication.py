"""Bind a measured sampled contact layout to its two interdigit primitives."""
import argparse
import fcntl
from pathlib import Path
from m02_buffer_placement import load,read,ref,checked,save
from m02_folded_dff_characterization import verify_output, verify_simulator_inputs


def measured(campaign,point,function,path):
    receipt = read(path)
    req = load(receipt['request'])
    producer = load(receipt['producer'])
    source = req['sourceProvenance']
    access_file = checked(source['routedAccess'])
    route_ref = read(access_file)['route']
    route = load(route_ref)
    view = load(route['source'])
    functional = load(source['postLayoutFunction'])
    extraction = load(functional['inputs']['extraction'])
    controls = load(req['functionalEvidence'])
    faults = load(controls['schematicControls'])
    schematic_ref = load(faults['schematicFunction'])['inputs']['schematic']
    schematic = load(schematic_ref)
    sample = load(schematic['source'])
    physical = load(extraction['physical'])
    design = ref(campaign/'sampled-cell-identities.json')
    variables, = [r['variables'] for r in load(design)['points'] if r['pointId']==point]
    if (receipt['point']!=point or receipt['function']!=function or req['function']!=function or
            producer['inputRequest']!=receipt['request'] or producer['function']!=function or
            source['point']!=point or source['design']!=design or variables!=source['variables'] or
            variables!=sample['variables'] or sample['design']!=design or sample['point']!=point or
            schematic['point']!=point or schematic['function']!=function or checked(schematic['reference']).read_bytes()!=checked(req['netlist']).read_bytes() or
            controls['postLayout']!=source['postLayoutFunction'] or not controls['negativeControlsCaught'] or
            source['physical']!=extraction['physical'] or req['pvSummary']!=view['pv'] or view['pv']!=physical['summary'] or
            physical['source']!=req['netlist'] or not physical['physicalPass'] or req['gds']!=view['gds'] or req['lef']!=view['lef'] or
            req['extractionEvidence']!=extraction['extraction'] or req['extractedNetlist']!=extraction['netlist'] or
            req['gds']!=extraction['gds'] or extraction['modelManifest']!=source['thresholdVariant']['platformManifest'] or
            schematic['modelManifest']!=extraction['modelManifest'] or any(req[k+'Evidence']!=receipt[k] for k in ('timing','leakage'))):
        raise ValueError('Contact characterization differs from selected design, waveform or routed geometry')
    from m02_7t_fold_inverter_measure import check_latch_function
    functional_folder=checked(source['postLayoutFunction']).parent
    check_latch_function(functional_folder,extraction,function)
    verify_simulator_inputs(req,receipt['timing'],receipt['leakage'])
    for name in ('timing','leakage','producer'):
        verify_output(name,receipt[name],replay_timing=True)
    inverter=checked(sample['parentRoutes']['inv']).parent
    inv_pub=read(inverter/'platform'/point/'verified-window-profile/publication.json')
    if inv_pub['entry']['function']!='INV' or load(inv_pub['workflow'])['pointId']!=point:
        raise ValueError('Missing sampled inverter publication')
    proof=dict(schematic=schematic_ref,inverterConfig=inv_pub['entry']['config'],physical=extraction['physical'],access=ref(access_file))
    result=dict(extraction,route=route_ref,liberties=[producer['outputs']['liberty']])
    return receipt,result,producer,proof


def marker(campaign,point,function):
    return campaign/(point+'-dual-library')/'sampled-triggers'/function/'characterized.json'


def prepared_request(campaign,point,function,path):
    request=read(path)
    source=request['sourceProvenance']
    if (request['function']!=function or source['point']!=point or
            source['design']!=ref(campaign/'sampled-cell-identities.json')):
        raise ValueError('Contact request belongs to another point or function')
    route=load(load(source['routedAccess'])['route'])
    view=load(route['source'])
    functional=checked(source['postLayoutFunction'])
    extraction=load(read(functional)['inputs']['extraction'])
    if (functional.parent!=path.parent.parent.parent or extraction['point']!=point or
            extraction['design']!=source['design'] or extraction['variables']!=source['variables'] or
            extraction['modelManifest']!=source['thresholdVariant']['platformManifest'] or
            request['gds']!=view['gds'] or request['gds']!=extraction['gds'] or request['lef']!=view['lef'] or
            request['extractedNetlist']!=extraction['netlist'] or request['pvSummary']!=view['pv']):
        raise ValueError('Contact request differs from routed and extracted inputs')
    return ref(path)


def record_prepared(campaign,point,function,path):
    binding=prepared_request(campaign,point,function,path)
    target=marker(campaign,point,function).with_name('prepared.json')
    target.parent.mkdir(parents=True,exist_ok=True)
    with (target.parent/'index.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        save(target,binding)


def access_progress(folder, point, function, verified):
    base = folder/'characterization'/'sample'/'request.base.json'
    if not base.is_file():
        return 'prepare'
    request = read(base)
    source = request['sourceProvenance']
    if (source['point'] != point or request['function'] != function
            or source['physical'] != verified['physical']
            or request['functionalEvidence'] != verified['functional']):
        raise ValueError('Trigger access request differs from verified source')
    verified['baseRequest'] = ref(base)
    for path in sorted(base.parent.glob('access-*/receipt.json')):
        receipt = read(path)
        inputs = receipt['inputs']
        if inputs[0] != verified['baseRequest']:
            continue
        pad = load(inputs[1])
        route = load(receipt['route'])
        view = load(route['source'])
        if (not pad['physicalPass'] or pad['source'] != request['netlist']
                or pad['summary'] != view['pv'] or pad['gds'] != view['gds']
                or ref(checked(view['plan']))['sha256'] != ref(checked(inputs[2]))['sha256']):
            raise ValueError('Trigger access geometry differs from its verified pad plan')
        for key in ('gds','lef','windows','lefEvidence','pv'):
            checked(view[key])
        plan = load(view['plan'])
        centers = {pin: [entry[:2] for entry in entries] for pin, entries in plan['selected'].items()}
        windows = {f'window-{i + 1}' for i in range(plan['count'])}
        if (not windows or set(route['cases']) != windows or route['coveredCentersNm'] != centers
                or any(len(entries) != plan['count'] for entries in centers.values())):
            raise ValueError('Trigger route cases differ from selected access windows')
        for case in route['cases'].values():
            for role, entry in case.items():
                for item in entry if role == 'openChecks' else [entry]:
                    checked(item)
        verified['routedAccess'] = ref(path)
        contact = checked(inputs[1]).parent/'electrical'/point/'extracted-dff.json'
        if contact.is_file():
            extraction = read(contact)
            evidence = load(extraction['extraction'])
            if (extraction['physical'] != inputs[1] or extraction['point'] != point
                    or extraction['gds'] != pad['gds']
                    or extraction['model'] != load(verified['extraction'])['model']
                    or evidence['status'] != 'PASS'
                    or evidence['extractedNetlistSha256'] != ref(checked(extraction['netlist']))['sha256']):
                raise ValueError('Contact extraction differs from selected pad geometry')
            verified['contactExtraction'] = ref(contact)
            return 'contact-function'
        return 'contact-extraction'
    return 'pads'


def composed_contact_progress(campaign, point, row, index):
    from m02_dual_inversion_set import contact_stage
    entry = read(index)
    physical_file = contact_stage(campaign,point,entry,'gds')
    physical = read(physical_file)
    schematic = load(load(entry['schematicFunction'])['inputs']['schematic'])
    sample = load(schematic['source'])
    if sample['parentRoutes']['inv'] != row['interdigitInverter']['route'] or sample['variables'] != row['variables']:
        raise ValueError('Composed trigger differs from the selected campaign row')
    verified = dict(physical=ref(physical_file),routedAccess=entry['access'])
    folder = physical_file.parent/'electrical'/point
    extracted = folder/'extracted-dff.json'
    if not extracted.is_file():
        return dict(verified=verified,nextStage='contact-extraction')
    ext = read(extracted)
    evidence = load(ext['extraction'])
    if (ext['point'] != point or ext['physical'] != verified['physical'] or ext['design'] != sample['design']
            or ext['gds'] != physical['gds'] or ext['modelManifest'] != schematic['modelManifest']
            or ext['master'] != schematic['master'] or ext['model'] != schematic['model']
            or evidence['gdsSha256'] != ext['gds']['sha256'] or evidence['status'] != 'PASS'
            or evidence['extractionScope'] != 'parasitic-rc' or not evidence['parasiticsIncluded']
            or evidence['extractedNetlistSha256'] != ref(checked(ext['netlist']))['sha256']):
        raise ValueError('Composed trigger extraction differs from its physical inputs')
    verified['contactExtraction'] = ref(extracted)
    producer = folder/'producer-functional.json'
    if not producer.is_file():
        return dict(verified=verified,nextStage='contact-function')
    result = read(producer)
    measured = load(result['postLayout'])
    if (result['status'] != 'PASS' or not result['positiveCasesPass'] or not result['negativeControlsCaught']
            or measured['inputs']['extraction'] != verified['contactExtraction']
            or load(result['schematicControls'])['schematicFunction'] != entry['schematicFunction']):
        raise ValueError('Composed trigger waveform differs from its selected source')
    verified['functional'] = ref(producer)
    return dict(verified=verified,nextStage='prepare')


def physical_progress(campaign, point, function, row):
    parent = row.get('interdigitInverter', {}).get('route')
    if not parent:
        return None
    selected = marker(campaign,point,function).with_name('composed-contact.json')
    if function == 'DFF_SET' and selected.is_file():
        return composed_contact_progress(campaign,point,row,selected)
    root = checked(parent).parent
    source = root/'latch-source'/point/function.lower()/'functional.json'
    if not source.is_file():
        return None
    schematic = load(read(source)['inputs']['schematic'])
    sample = load(schematic['source'])
    if (schematic['function'] != function or sample['point'] != point or schematic['point'] != point
            or sample['parentRoutes']['inv'] != parent or sample['variables'] != row['variables']
            or sample['design'] != ref(campaign/'sampled-cell-identities.json')):
        raise ValueError('Selected trigger schematic differs from the campaign point')
    layout = root/(function.lower()+'-layout')
    best = None
    repairs = 'verified-reset-*' if function == 'DFF_RESET' else 'verified-bridges-*'
    paths = (p for prefix in ('attempt-*', 'attempt-*/'+repairs)
             for p in layout.glob(prefix+'/gds-export-*/pv-*/physical.json'))
    for path in sorted(paths):
        pv = read(path)
        if not pv['physicalPass'] or pv['source']['sha256'] != schematic['reference']['sha256']:
            continue
        route = read(path.parents[2]/'detailed-route.json')
        if route['parentRoutes'] != sample['parentRoutes']:
            continue
        summary = load(pv['summary'])
        gds = checked(pv['gds'])
        if (not summary['pass'] or not summary['lvs']['named_ports']['pass']
                or summary['gds_hash'] != 'sha256:'+pv['gds']['sha256']
                or load(pv['route'])['gds'] != ref(gds)
                or summary['lvs']['reference_sha256'] != schematic['reference']['sha256']):
            raise ValueError('Trigger physical summary differs from its selected geometry')
        verified = dict(physical=ref(path))
        stage = 'extraction'
        folder = path.parent/'electrical'/point
        extraction = folder/'extracted-dff.json'
        if extraction.is_file():
            ext = read(extraction)
            evidence = load(ext['extraction'])
            if (ext['physical'] != verified['physical'] or ext['model'] != schematic['model']
                    or ext['point'] != point or ext['gds'] != pv['gds'] or evidence['status'] != 'PASS'
                    or evidence['extractedNetlistSha256'] != ref(checked(ext['netlist']))['sha256']):
                raise ValueError('Trigger extraction differs from the selected point or layout')
            verified['extraction'] = ref(extraction)
            stage = 'function'
            controls = folder/'producer-functional.json'
            if controls.is_file():
                proof = read(controls)
                if (not proof['positiveCasesPass'] or not proof['negativeControlsCaught']
                        or load(proof['postLayout'])['inputs']['extraction'] != verified['extraction']
                        or load(proof['schematicControls'])['schematicFunction'] != ref(source)):
                    raise ValueError('Trigger control cases differ from the selected extraction')
                verified['functional'] = ref(controls)
                stage = access_progress(folder, point, function, verified)
        if best is None or len(verified) > len(best['verified']):
            best = dict(verified=verified, nextStage=stage)
    if best is not None:
        return best
    # Use the newest finished attempt for this exact schematic and parent layout.
    for status_file in sorted(layout.glob('attempt-*/route.status.json'),
                              key=lambda path: path.stat().st_mtime_ns, reverse=True):
        work = status_file.parent
        if not (work/'placement.json').is_file():
            continue
        placement = read(work/'placement.json')
        recipe = placement['recipe']
        if (recipe['sourceSha256'] != schematic['reference']['sha256']
                or recipe['parentRoutes'] != sample['parentRoutes']
                or checked(placement['plan']) != work/'plan.json'):
            continue
        status = read(status_file)
        if not status['processGroupAbsent'] or checked(status['log']) != work/'route.log':
            continue
        verified = dict(placement=ref(work/'placement.json'))
        rejection = work/'rejected-route.json'
        if rejection.is_file():
            record = read(rejection)
            diagnostics = load(record['diagnostics'])
            bounds = load(record['bounds'])
            files = diagnostics['files']
            if (record['recipe'] != recipe or files['route.status.json'] != ref(status_file)
                    or files['routed.odb'] != bounds['database'] or files['plan.json'] != placement['plan']
                    or bounds['plan'] != placement['plan'] or diagnostics['routeExitCode'] != 0):
                raise ValueError('Rejected trigger route differs from its selected placement')
            checked(files['route-drc.rpt'])
            return dict(verified=verified, nextStage='route', routeStatus='rejected',
                        markerCount=diagnostics['markerCount'], outsideCount=len(bounds['outside']),
                        report=files['route-drc.rpt'], rejection=ref(rejection))
        if status['exitCode'] and status['timedOutOrMemoryGuard']:
            return dict(verified=verified, nextStage='route', routeStatus='interrupted',
                        elapsedSeconds=status['elapsedSeconds'], log=status['log'], termination=ref(status_file))
    return None


def progress(campaign,point,function):
    directory=marker(campaign,point,function).parent
    prepared=directory/'prepared.json'
    if not prepared.is_file():
        return None
    path=checked(read(prepared))
    binding=prepared_request(campaign,point,function,path)
    verified={}
    for name in ('timing','leakage'):
        stage=path.parent/(name+'-stage.json')
        if stage.exists():
            stage_record=read(stage)
            if stage_record['request']!=binding:
                raise ValueError('Measurement stage belongs to another request')
            verify_output(name,stage_record['output'],replay_timing=True)
            verified[name]=stage_record['output']
    pending=next((name for name in ('timing','leakage') if name not in verified),'assembly')
    characterized=directory/'characterized.json'
    if characterized.exists():
        receipt=load(read(characterized))
        request=load(receipt['request'])
        if (request['sourceProvenance']!=read(path)['sourceProvenance'] or receipt['point']!=point or
                receipt['function']!=function or any(receipt[k]!=verified.get(k) for k in ('timing','leakage'))):
            raise ValueError('Characterization differs from the prepared contact request')
        pending='publication'
    return dict(request=binding,verified=verified,nextStage=pending)


def record(campaign,point,function,path):
    measured(campaign,point,function,path)
    target=marker(campaign,point,function)
    target.parent.mkdir(parents=True,exist_ok=True)
    with (target.parent/'index.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        save(target,ref(path))
    return path


def read_publication(campaign,point,function):
    target=marker(campaign,point,function)
    measurement=load(read(target))
    publication=read(target.with_name('published.json'))
    pub=load(publication)
    from m02_7t_fold_inverter_publish import folded_dff_publication
    verified=folded_dff_publication(checked(publication).parent,point,pub['entry'],pub['catalog'],
                                    measurement,ref(campaign/'sampled-cell-identities.json'),False)
    if verified!=publication or measurement['function']!=function:
        raise ValueError('Indexed publication differs from the selected trigger')
    return verified


def publish(campaign,point,function):
    from m02_7t_fold_inverter_publish import publish as publish_cell
    target=marker(campaign,point,function)
    with (target.parent/'index.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not target.is_file():
            from m02_sampled_dff_request import assemble, measure_sample
            prepared = read(target.with_name('prepared.json'))
            base = checked(prepared)
            if prepared_request(campaign,point,function,base) != prepared:
                raise ValueError('Prepared trigger changed before publication')
            for kind in ('timing','leakage'):
                measure_sample(base,kind)
            path = assemble(base)
            measured(campaign,point,function,path)
            save(target,ref(path))
        path=checked(read(target))
        publication=publish_cell(campaign,point,function,trigger_measurement=path)
        save(target.with_name('published.json'),publication)
        return read_publication(campaign,point,function)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('point')
    parser.add_argument('function',choices=('DFF_SET','DFF_RESET'))
    args=parser.parse_args()
    print(publish(args.campaign.resolve(),args.point,args.function)['path'])
