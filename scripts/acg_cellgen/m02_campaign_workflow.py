"""Select the measured-layout workflow for a sampled M02 point and resume it in place."""
import re
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import fcntl
import json
from itertools import zip_longest
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked as checked_artifact
from m02_dual_sequential_layout import platform_folder
from m02_architecture_doe import collect_campaign, collected_campaign_roots, create_design, pair_directory
from m02_sample_dff_requests import supports_geometry
from m02_sample_routed_sequential import drivers
from m02_sample_routed_latch_timing import selected

TOOLS = Path(__file__).resolve().parent
LIBRARY_CELLS = frozenset(("INV", "BUF", "NAND2", "TIEHI", "TIELO", "DFF_RESET", "DFF_SET", "LATCH_N"))


def interdigit_inverter_source(campaign, height, catalog):
    from m02_buffer_placement import buffer_netlist
    folder = campaign/'interdigit-inverter-placement-v1'/f'h{height}'
    path = folder/'source-readback.json'
    if not path.is_file():
        return None
    record = read(path)
    cell, = [c for c in load(catalog)['cells'] if (c['height'],c['function'])==(height,'INV')]
    if record['catalog']!=catalog or record['netlist']!=ref(buffer_netlist(cell)):
        raise ValueError('Inverter replay belongs to a different selected schematic')
    for key, filename in [('base','base.json'),('placement','replay.json'),('verification','replay.json.verification.json')]:
        if checked_artifact(record[key])!=folder/filename:
            raise ValueError('Inverter replay belongs to a different placement')
    base, placed, check = (load(record[k]) for k in ('base','placement','verification'))
    if (base!=placed or placed['track_num']!=height or placed['cell_name']!=cell['subckt']
            or check['cell_name']!=cell['subckt'] or check['phase']!='PRE_ROUTE' or not check['hard_gate_pass']):
        raise ValueError('Inverter native placement or verification changed')
    row, = placed['grid']['rows']
    gates = {}
    for side in ('nmos','pmos'):
        fingers = [f for f in row[side] if f['name']!='dummy']
        gates[side] = [f['gate'] for f in fingers]
        if (set(gates[side])!={'A'} or len({f['name'] for f in fingers})!=1
                or check['inventory']['schematic'][side]!=1 or check['inventory']['layout'][side]!=len(fingers)
                or record['orders'][side]!=[gates[side],gates[side]]):
            raise ValueError('Inverter source no longer matches the single gate-group diagnostic')
    return dict(status='single-gate-group',gateOrder=gates,source=record['netlist'],placementReadback=ref(path))


def index_derived_inverter(row, pads, point, design, source):
    from m02_7t_fold_inverter_measure import verify_derived_inverter
    variables=row['variables']
    from m02_interdigit_composed_access import derived_inverter_workspace
    routes=sorted(pads.glob('inverter-*/windowed-*/route.json'))
    # Prefer the exact route on which this point has already been measured.
    routes.sort(key=lambda path: not (derived_inverter_workspace(path.parent,variables,point)/'electrical'/point/'receipt.json').is_file())
    if not routes:
        return
    path=routes[0]
    route=read(path)
    physical=load(route['source'])
    plan=load(physical['plan'])
    layout_point,donor=verify_derived_inverter(path.parent,Path(source['path']),design,variables,route,physical,plan)
    if donor!=pads:
        raise ValueError('Derived inverter differs from the selected routed NAND')
    status=dict(layoutPoint=layout_point,route=ref(path))
    row['interdigitInverter']=status
    index_logic_measurement(row,path,point,source,design,plan,physical,'INV',{'0':1,'1':0})
    measured=row.get('measuredCells',{}).get('INV')
    if measured: status['measurement']=measured
    if variables['cell_height_tracks']!=7: return
    from m02_interdigit_buffer_pair import verify_pair
    pairs=sorted(path.parent.parent.glob('buffer-pair-*/windowed-*/route.json'))
    pairs.sort(key=lambda f:not (f.parent/'electrical'/point/'receipt.json').exists())
    if pairs:
        pair=pairs[0]
        route=read(pair)
        physical=load(route['source'])
        plan=load(physical['plan'])
        verify_pair(pair.parent,Path(source['path']),design,variables,route,physical,plan)
        if load(plan['bufferPair'])['route']!=ref(path):
            raise ValueError('Buffer pair belongs to a different sampled inverter')
        row['interdigitBufferRoute']=ref(pair)
        index_logic_measurement(row,pair,point,source,design,plan,physical,'BUF',{'0':0,'1':1})


def index_logic_measurement(row,path,point,source,design,plan,physical,function,truth):
    variables=row['variables']
    workspace=path.parent
    if function=='INV':
        from m02_interdigit_composed_access import derived_inverter_workspace
        workspace=derived_inverter_workspace(path.parent,variables,point)
    elif function=='BUF' and 'bufferPair' in plan and (workspace/'kpex-full-rc-v1/electrical'/point/'receipt.json').is_file():
        workspace=workspace/'kpex-full-rc-v1'
    receipt=workspace/'electrical'/point/'receipt.json'
    if not receipt.is_file():
        return
    measured=read(receipt)
    result=load(measured['result'])
    extraction=load(measured['extraction'])
    if workspace!=path.parent and extraction.get('capacitanceReduction')!={'mode':'retain-all','minimumFf':0.0}:
        raise ValueError('Expected full-RC extraction for sampled '+function)
    model=load(measured['model'])
    metrics=result['kpi_snapshot']
    cell,=json.loads(result['artifacts']['characterizationConditionsCanonicalJson'])['cells']
    if (measured['point']!=point or measured['variables']!=variables or measured['design']!=source
            or measured['route']!=ref(path) or measured['pairedMetrics']!=10 or not result['accepted']
            or result['code']!='PASS' or len(metrics['directMetrics'])!=10
            or metrics['directMetrics'].keys()!=metrics['libcharxMetrics'].keys()
            or cell['name']!=plan['master'] or cell['inputs']!=['A'] or cell['output']!='Y'
            or cell['truthTable']!=truth or extraction['gdsSha256']!=physical['gds']['sha256']
            or extraction['extractionScope']!='parasitic-rc' or not extraction['parasiticsIncluded']
            or str(model['scale'])!=str(variables['vth0Scale'])):
        raise ValueError(f'{function} measurement differs from the requested model or route')
    entry,=[c for c in load(design['catalog'])['cells'] if (c['height'],c['function'])==(variables['cell_height_tracks'],function)]
    verify_interdigit_measurement(measured,result,extraction,model,load(entry['config'])['assets'])
    for liberty in measured['liberties']:
        checked_artifact(liberty)
    row.setdefault('measuredCells',{})[function]=ref(receipt)
    publication=workspace/'platform'/point/'verified-window-profile/publication.json'
    if publication.is_file():
        index_interdigit_publication(row,publication,receipt,function,10,point,variables,source,result,extraction)


def verify_constant_replay(publication, measurement, full_result):
    if publication['independentFullPrecision'] != measurement['result']:
        raise ValueError('Full precision replay belongs to a different static measurement')
    frozen = load(publication['independentFrozenReplay'])
    if not frozen['accepted'] or frozen['code'] != 'PASS':
        raise ValueError('Frozen static measurement failed')
    actual = frozen['kpi_snapshot']
    expected = full_result['kpi_snapshot']
    # Only the direct ngspice text export changed precision between the two runtimes.
    if actual['libcharxMetrics'] != expected['libcharxMetrics']:
        raise ValueError('Frozen LibCharX static measurement differs')
    direct = actual['directMetrics']
    original = expected['directMetrics']
    if direct.keys() != original.keys() or len(original) != 1:
        raise ValueError('Frozen static measurement has a different output')
    key, = original
    if not math.isfinite(direct[key]) or not math.isclose(direct[key], original[key], rel_tol=1e-6):
        raise ValueError('Frozen direct leakage differs beyond export precision')

    run=load(publication['workflow'])
    artifact, = [a for a in run['workflow']['stages'][-1]['artifacts'] if a['role']=='characterization']
    stored=ref(Path(run['storageRoot'])/artifact['relativePath'])
    if stored['sha256']!=artifact['storedSha256'] or stored['sha256']!=artifact['sha256']:
        raise ValueError('Published static result differs from the platform artifact')
    platform=load(stored)
    repeat=frozen
    if 'publishedExtractionReplay' in publication:
        if stored!=publication['publishedCharacterization']:
            raise ValueError('Published static characterization belongs to another workflow')
        repeat=load(publication['publishedExtractionReplay'])
        if repeat['artifacts']['extractedNetlist']['sha256']!=platform['artifacts']['extractedNetlist']['sha256']:
            raise ValueError('Published static extraction differs from replay')
    if 'extraction' in measurement:
        baseline = load(measurement['extraction'])
        if 'inputLvsDatabase' in baseline:
            from m02_access_platform_publication import verify_characterization_replay
            from m02_kpex_equivalence import equivalent
            if 'publishedExtractionReplay' not in publication:
                raise ValueError('Reduced constant lacks independent platform extraction replay')
            verify_characterization_replay(run,repeat,baseline)
            source = checked_artifact(baseline['rawExtractedNetlist'])
            platform_net = checked_artifact(repeat['artifacts']['extractedNetlist'])
            if ref(source)['sha256'] != baseline['extractedNetlistSha256']:
                raise ValueError('Reduced constant measurement netlist hash differs')
            if not equivalent(source, platform_net):
                from m02_rc_endpoint_diagnosis import mismatch_summary
                reason = mismatch_summary(source, platform_net)
                raise ValueError(f'Reduced constant network differs at platform readback ({reason})')
    if (not repeat['accepted'] or repeat['code']!='PASS' or
            any(repeat['kpi_snapshot'][k]!=platform['kpi_snapshot'][k] for k in ('directMetrics','libcharxMetrics'))):
        raise ValueError('Published static replay differs from platform metrics')


def verify_interdigit_measurement(measured, result, extraction, model, assets):
    artifacts = result['artifacts']
    conditions = json.loads(artifacts['characterizationConditionsCanonicalJson'])
    model_root = checked_artifact(measured['model']).parent
    inventory = load(assets['modelInventory'])
    files = model['files']
    if (model['sourceInventorySha256'] != assets['modelInventory']['sha256']
            or model['writerSha256'] != assets['modelVariant']['sha256']
            or sorted((f['path'],f['sourceSha256']) for f in files)
            != sorted((f['path'],f['sha256']) for f in inventory['files'])):
        raise ValueError('Model files differ from the sampled catalog inventory')
    for item in files:
        checked_artifact(dict(path=str(model_root/item['path']),sha256=item['sha256']))
    if (sorted(f['sha256'] for f in files) != sorted(conditions['models'])
            or conditions['modelEntrySha256'] != assets['modelEntry']['sha256']):
        raise ValueError('Characterization used a different model than the sampled point')
    if (artifacts['extractionEvidence'] != measured['extraction']
            or artifacts['extractedNetlist']['sha256'] != extraction['extractedNetlistSha256']
            or artifacts['gds']['sha256'] != extraction['gdsSha256']
            or measured['liberties'] != [artifacts['directPathLiberty'], artifacts['scanLibcharLiberty']]):
        raise ValueError('Measurement artifacts differ from sampled extraction or Liberty outputs')


def live_characterization(request, runtime, proc=Path('/proc')):
    driver=checked_artifact(runtime['charBridge'])
    binary=Path(runtime['charInterpreter']).resolve()
    args=[str(driver),'--input',str(request),'--output',str(request.parent/'output'),'--timeout']
    for process in proc.glob('[0-9]*'):
        try:
            if Path(os.readlink(process/'exe'))!=binary:
                continue
            command=os.fsdecode((process/'cmdline').read_bytes()).rstrip(chr(0)).split(chr(0))
            if command[1:-1]!=args or not command[-1].isdigit():
                continue
            if not (process/'fd/1').samefile(request.parent/'run.log'):
                continue
            stat=(process/'stat').read_text().rsplit(')',1)[1].split()
            if stat[0] not in ('Z','X','x'):
                return dict(pid=int(process.name),startTicks=int(stat[19]),timeoutSeconds=int(command[-1]))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return None


def live_library_measurements(point, row, design):
    from m02_interdigit_composed_access import derived_inverter_workspace, electrical_workspace
    routes={'NAND2':row.get('nand2Prototype',{}).get('sampledRoute'),
            'INV':row.get('interdigitInverter',{}).get('route'),'BUF':row.get('interdigitBufferRoute')}
    active={}
    for function, route in routes.items():
        if not route:
            continue
        layout=checked_artifact(route).parent
        variables=row['variables']
        if function == 'INV':
            workspace = derived_inverter_workspace(layout, variables, point)
        elif function == 'NAND2':
            workspace = electrical_workspace(layout, variables, point)
        else:
            workspace = layout/'kpex-full-rc-v1'
        selected=workspace/'electrical'/point
        requests=sorted(selected.glob('char-*/request.json'))
        if not requests:
            continue
        entry,=[c for c in load(design['catalog'])['cells']
                if c['height']==variables['cell_height_tracks'] and c['function']==function]
        runtime=load(entry['config'])['charRuntime']
        for request in requests:
            process=live_characterization(request,runtime)
            if not process:
                continue
            sample=read(request)
            extraction=load(sample['extractionEvidence'])
            model=checked_artifact(sample['scanLibcharConfig']['modelEntry'])
            manifest=selected/'model/variant-manifest.json'
            physical=load(read(layout/'route.json')['source'])
            if (model.parent!=manifest.parent or read(manifest)['scale']!=str(variables['vth0Scale'])
                    or sample['gds']!=physical['gds'] or extraction['gdsSha256']!=sample['gds']['sha256']
                    or extraction['extractedNetlistSha256']!=sample['extractedNetlist']['sha256']
                    or extraction.get('extractionScope') != 'parasitic-rc'
                    or not extraction.get('parasiticsIncluded')
                    or (workspace != layout and extraction.get('capacitanceReduction')
                        != {'mode':'retain-all','minimumFf':0.0})):
                raise ValueError('Live characterization differs from selected physical sample')
            active[function]=dict(request=ref(request),process=process,extraction=sample['extractionEvidence'],
                                  modelManifest=ref(manifest),route=route,
                                  retainAll=extraction.get('capacitanceReduction') == {'mode':'retain-all','minimumFf':0.0})
    return active


def interdigit_platform_progress(point, function, measurement, publication):
    details = dict(measurement=measurement)
    from m02_access_platform_publication import failed_characterization_report, measured_platform_metrics
    measured = checked_artifact(measurement)
    out = measured.parents[2]/'platform'/point/'verified-window-profile'
    attempts = sorted(out.glob('workflow-*/receipt.json'),
                      key=lambda path: int(path.parent.name.split('-')[-1]), reverse=True)
    selected_config = None
    location = None
    if not publication:
        newest = max((f for f in out.glob('workflow-*') if f.is_dir() and f.name[9:].isdigit()),
                     key=lambda f:int(f.name[9:]), default=None)
        if newest and not (newest/'receipt.json').exists() and (newest/'run-location.json').is_file():
            location = newest/'run-location.json'
    if attempts or location:
        catalog = next((out/name for name in ('catalog-measured-db.json', 'catalog-archived-pex.json')
                        if (out/name).is_file()), out/'catalog.json')
        entry, = [c for c in read(catalog)['cells'] if c['function']==function
                  and Path(c['config']['path']).parent == out]
        selected_config = entry['config']
        master = load(selected_config)['cell']['master']
        details['selectedConfiguration'] = selected_config
    if location:
        from m02_access_platform_publication import active_platform_runner
        from m02_platform_environment import platform_env
        saved = read(location)
        if saved['cell'] != entry['id'] or saved['pointId'] != point:
            raise ValueError('Platform location differs from sampled cell')
        if Path(saved['databasePath']).is_file():
            state = json.loads(subprocess.check_output(
                ['node',str(TOOLS/'m02_read_cell_attempt.mjs'),str(location)],env=platform_env(),text=True))
            identity = state.pop('identity')
            if (identity['variables'] != read(measured)['variables'] or identity['cellName'] != master
                    or state['workflowId'] != saved['workflowId']):
                raise ValueError('Stored platform identity differs from sampled measurement')
            state['matchesCurrentConfiguration'] = state['configSha256'] == selected_config['sha256']
            state['runnerPid'] = active_platform_runner(location.parent)
            details['attemptWithoutReceipt'] = state
    for attempt in attempts:
        run = read(attempt)
        if run['workflow']['status'] not in ('failed', 'cancelled', 'interrupted'):
            continue
        sample = read(measured)
        if (run['pointId'] != point or run['design'] != sample['design']
                or run['identity']['variables'] != sample['variables']
                or run['identity']['cellName'] != master or run['cell'] != entry['id']):
            raise ValueError(f'{function} attempt differs from the selected sample or configuration')
        details['lastUnsuccessfulAttempt'] = dict(
            receipt=ref(attempt), workflowId=run['workflow']['id'], status=run['workflow']['status'],
            matchesCurrentConfiguration=run['configSha256']==selected_config['sha256'],
            stages=[{key:stage[key] for key in ('kind','status','error')}
                    for stage in run['workflow']['stages']])
        diagnosis = failed_characterization_report(run)
        if diagnosis is not None:
            details['lastUnsuccessfulAttempt']['characterization'] = diagnosis
        break
    if publication:
        run_file = checked_artifact(load(publication)['workflow'])
    else:
        run_file = None
        for attempt in attempts:
            run = read(attempt)
            if (run['workflow']['status']=='awaiting-qualification' and run['cell']==entry['id']
                    and run['configSha256']==selected_config['sha256']):
                run_file = attempt
                break
    if run_file:
        details['measurementComparison'] = measured_platform_metrics(measured,run_file)
    return details


def index_interdigit_publication(row, publication, receipt, function, count, point, v, source, result, extraction):
    metrics = result['kpi_snapshot']
    released = read(publication)
    run = load(released['workflow'])
    stages = run['workflow']['stages']
    replay = load(released['extractionReplay'])
    if (released['measurement'] != ref(receipt) or released['metricsPerMethod'] != count
            or run['design'] != source or run['pointId'] != point or run['identity']['variables'] != v
            or run['catalog'] != released['catalog'] or run['cell'] != released['entry']['id']
            or released['entry']['function'] != function or released['entry'] not in load(run['catalog'])['cells']
            or run['workflow']['status'] != 'awaiting-qualification'
            or [stage['kind'] for stage in stages] != ['generate','model-variant','lef','pv','char-bridge']
            or any(stage['status'] != 'succeeded' for stage in stages)
            or not replay['accepted'] or replay['code'] != 'PASS'
            or replay['artifacts']['characterizationConditionsCanonicalJson'] != result['artifacts']['characterizationConditionsCanonicalJson']
            or any(replay['kpi_snapshot'][method].keys() != metrics[method].keys()
                   for method in ('directMetrics','libcharxMetrics'))):
        raise ValueError(f'Interdigit {function} platform publication differs from sampled measurement')
    from m02_access_platform_publication import verify_characterization_replay
    verify_characterization_replay(run,replay,extraction)
    row.setdefault('publishedCells', {})[function] = ref(publication)


def index(design_file, directory, *, selected_point=None):
    design = read(design_file)
    variables = {p['pointId']:p['variables'] for p in design['points']}
    expected = {p['pointId']:p['variables'] for p in create_design(41,[1,2,3])['points']}
    if variables!=expected or len(design['points'])!=len(expected):
        raise ValueError('Point identifiers or variables differ from the M02 sampling design')
    source = ref(design_file)
    locations = {}
    def register(point, path):
        if point in locations and locations[point]!=path:
            raise ValueError('Multiple measurement directories for '+point)
        locations[point]=path
    for filename in ('sample-inputs.json','measurement.json','prepared-dff-inputs.json'):
        for path in directory.glob('*/'+filename):
            item=read(path)
            point=item['point']
            if selected_point is not None and point in variables and point != selected_point:
                continue
            if (item['design']!=source or item['catalog']!=design['catalog']
                    or variables.get(point)!=item['variables'] or not supports_geometry(item['variables'])):
                raise ValueError('Stored input differs from sampling design: '+str(path))
            register(point,path.parent)
    for path in directory.glob('*/dff-publications.json'):
        point=read(path)['point']
        if selected_point is not None and point in variables and point != selected_point:
            continue
        function,_,_=selected(point,path)
        if function['design']!=source or function['variables']!=variables[point]:
            raise ValueError('Routed DFF point differs from campaign')
        register(point,path.parent)
    original=directory/drivers.name
    publication=original/'platform-latch-v1/publication.json'
    archived=None
    if publication.is_file():
        pub=read(publication)
        run=load(pub['workflow'])
        archived=run['pointId']
        if (run['design']!=source or variables.get(archived)!=run['identity']['variables']
                or load(pub['verified'])['cell']!=run['cell'] or run['catalog']!=pub['catalog']):
            raise ValueError('Routed library publication belongs to a different campaign')
        register(archived,original)
    rows={}
    for point,v in sorted(variables.items()):
        if selected_point is not None and point != selected_point:
            continue
        if point==archived:
            kind='published-routed'
        elif supports_geometry(v):
            kind='baseline'
        elif (v['cell_height_tracks'],v['tx_arrangement'],v['pin_access_count'],v['pin_offset_phase'])==(9,'fold',1,1):
            kind='routed'
        elif ((v['cell_height_tracks'],v['tx_arrangement'],v['pin_access_count'])==(9,'fold',2)
                and (v['pin_offset_phase']==1 or (v['pin_offset_phase']==0 and
                     (directory/'m02-phase0-dual-inverter-v1/h48/sky130_inverter_w2_0/directed/receipt.json').is_file()))):
            kind='dual-routed'
        else:
            kind='requires-physical-source'
        folder=locations.get(point)
        if folder is None and kind in ('baseline','routed'):
            folder=directory/(point+('-measured-v1' if kind=='baseline' else '-routed-sequential-v1'))
        if kind=='dual-routed' or v['tx_arrangement']=='interdigit':
            folder=directory/(point+'-dual-library')
        rows[point]=dict(workflow=kind,variables=v,directory=str(folder) if folder else None)
        if kind=='requires-physical-source' and (v['cell_height_tracks'],v['tx_arrangement'])==(7,'fold'):
            from m02_7t_fold_inverter import access_directory
            from m02_ibex_finish_from_floorplan import checked as checked_file
            for function,control in [('DFF_RESET','RN'),('DFF_SET','SN')]:
                layout=access_directory(directory,point,function)
                path=layout/'route.json'
                if not path.is_file(): continue
                route=read(path)
                physical=load(route['source'])
                plan=load(physical['plan'])
                pins={'CLK','D','Q',control}
                centers={pin:sorted([x,y] for x,y,_ in pads) for pin,pads in plan['selected'].items()}
                if (plan['point']!=point or plan['design']!=source or plan['variables']!=v
                        or physical['point']!=point or route['source']!=ref(layout/'physical.json')
                        or set(centers)!=pins or centers!=route['coveredCentersNm']
                        or len(route['cases'])!=v['pin_access_count'] or not load(physical['pv'])['pass']):
                    raise ValueError('Folded trigger layout differs from its design point')
                for i in range(v['pin_access_count']):
                    case=route['cases'][f'window-{i+1}']
                    native=load(case['nativeSelection'])
                    expected={pin:coords[i] for pin,coords in centers.items()}
                    controls={line for item in case['openChecks'] for line in checked_file(item).read_text().splitlines()
                              if line.startswith('Detected open signal ')}
                    if (native['selected']!=expected or controls!={'Detected open signal '+pin for pin in pins}
                            or checked_file(case['drc']).stat().st_size):
                        raise ValueError('Folded trigger window or wire-open control differs')
                row=rows[point].setdefault('foldedDffs',{}).setdefault(function,{})
                row['route']=ref(path)
                electrical=layout/'electrical'/point
                extracted=electrical/'extracted-dff.json'
                if extracted.is_file():
                    data=read(extracted)
                    proof=load(data['extraction'])
                    if (data['route']!=row['route'] or data['design']!=source or data['variables']!=v
                            or data['gds']!=physical['gds'] or data['master']!=plan['master']
                            or proof['status']!='PASS' or proof['gdsSha256']!=data['gds']['sha256']
                            or proof['extractedNetlistSha256']!=ref(checked_file(data['netlist']))['sha256']
                            or set(data['ports'])!=pins|{'VSS','VDD'} or load(data['modelManifest'])['scale']!=str(v['vth0Scale'])):
                        raise ValueError('Folded DFF extraction differs from sampled geometry or model')
                    row['extraction']=ref(extracted)
                    functional=electrical/'functional.json'
                    if functional.is_file():
                        from m02_7t_fold_inverter_measure import check_latch_function
                        check_latch_function(electrical,data,function)
                        row['functional']=ref(functional)
                        receipt=layout/'characterization'/point/'receipt.json'
                        if receipt.is_file():
                            from m02_folded_dff_characterization import measured_receipt
                            row['measurement']=measured_receipt(receipt,point,function,row['extraction'],row['functional'])
                            publication=layout/'platform'/point/'verified-window-profile/publication.json'
                            if publication.is_file():
                                from m02_7t_fold_inverter_publish import folded_dff_publication
                                delivery=read(publication)
                                rows[point].setdefault('publishedCells',{})[function]=folded_dff_publication(
                                    publication.parent,point,delivery['entry'],delivery['catalog'],load(row['measurement']),source,False)
            rows[point]['latchPhysicalStage']='latch-access-route'
            rows[point]['directory']=str(directory/(point+'-dual-library'))
            latch_route=directory/'folded-7t-latch-access-v1'/point/'route.json'
            if latch_route.is_file():
                routed=read(latch_route)
                physical=load(routed['source'])
                plan=load(physical['plan'])
                centers={pin:sorted([x,y] for x,y,_ in paths) for pin,paths in plan['selected'].items()}
                if (physical['point']!=point or plan['master']!='research_7t_latch_n_v1' or plan['design']!=source
                        or plan['variables']!=v or set(centers)!={'D','Q','GATE_N'}
                        or centers!=routed['coveredCentersNm'] or len(routed['cases'])!=v['pin_access_count']):
                    raise ValueError('Routed latch differs from the sampled cell')
                rows[point]['routedLatch']=ref(latch_route)
                electrical=latch_route.parent/'electrical'/point
                extracted=electrical/'extracted-latch.json'
                if extracted.is_file():
                    item=read(extracted)
                    proof=load(item['extraction'])
                    if (item['point']!=point or item['variables']!=v or item['route']!=ref(latch_route)
                            or item['gds']!=physical['gds'] or proof['status']!='PASS' or not proof['parasiticsIncluded']
                            or proof['gdsSha256']!=physical['gds']['sha256']
                            or proof['extractedNetlistSha256']!=item['netlist']['sha256']
                            or str(load(item['modelManifest'])['scale'])!=str(v['vth0Scale'])):
                        raise ValueError('Latch extraction differs from the sampled layout or model')
                    rows[point]['extractedLatch']=ref(extracted)
                    functional=electrical/'functional.json'
                    if functional.is_file():
                        from m02_7t_fold_inverter_measure import check_latch_function
                        check_latch_function(electrical,item,'LATCH_N')
                        rows[point]['functionalLatch']=ref(functional)
                        publication=latch_route.parent/'platform'/point/'verified-window-profile/publication.json'
                        if publication.is_file():
                            from m02_7t_fold_inverter_publish import folded_latch_publication
                            delivery=read(publication)
                            entry=delivery['entry']
                            cell=load(entry['config'])['cell']
                            assembly=read(electrical/'assembly.json')
                            if (cell['gds']!=physical['gds'] or cell['lef']!=physical['lef']
                                    or cell['pex']!=item['netlist'] or cell['extractionEvidence']!=item['extraction']):
                                raise ValueError('Published latch differs from sampled geometry or extraction')
                            rows[point].setdefault('publishedCells',{})['LATCH_N']=folded_latch_publication(
                                publication.parent,point,entry,delivery['catalog'],assembly,
                                load(assembly['producerManifest']),source,execute=False)
                        charge = electrical/'charge'
                        if (charge/'charge-domain.json').is_file() and 'capacitanceRequest' in read(charge/'charge-domain.json'):
                            from m02_folded_latch_charge_domain import indexed_domain
                            rows[point]['latchChargeDomain'] = indexed_domain(point,functional,charge)
                        leakage = electrical/'leakage/receipt.json'
                        if leakage.is_file():
                            from m02_7t_fold_inverter_measure import latch_leakage_readback
                            if read(leakage) != latch_leakage_readback(electrical):
                                raise ValueError('Published latch leakage differs from its sampled inputs')
                            rows[point]['latchLeakage'] = ref(leakage)
                        replay=electrical/'timing/timing-replay.json'
                        if replay.is_file():
                            from sequential_latch_promotion_v1 import timing_records
                            from sequential_bridge_contract import expected_metrics
                            domain_file=replay.with_name('timing-domain.json')
                            domain=read(domain_file)
                            sweep=load(domain['sweep'])
                            catalog_entry,=[c for c in load(design['catalog'])['cells']
                                            if c['height']==7 and c['function']=='LATCH_N']
                            template=load(load(catalog_entry['config'])['charRuntime']['bridgeTemplate'])
                            expected=expected_metrics(template['contract'],'timing_only')
                            if (sweep['publication']!=ref(functional) or sweep['point']!=point
                                    or sweep['model']!=item['modelManifest'] or domain['extractedNetlist']!=item['netlist']
                                    or domain['gdsSha256']!=item['gds']['sha256'] or len(domain['runs'])!=8
                                    or read(replay)!=timing_records(ref(domain_file),expected)):
                                raise ValueError('Latch timing differs from the sampled function, model or contract')
                            rows[point]['timedLatch']=ref(domain_file)
            rows[point]['tiePhysicalStages']=['tiehi-access-route','tielo-access-route']
            rows[point]['bufferPhysicalStage']='buf-access-layout'
            rows[point]['nand2PhysicalStage']='nand2-access-layout'
            rows[point]['inverterPhysicalStage']='inv-access-layout'
            rows[point]['inverterRouteStage']='inv-access-route'
            for function,label,folder_name,metrics,master in (
                ('INV','Inverter','folded-7t-inverter-access-v2',10,'sky130_inverter_placement_replay'),
                ('NAND2','Nand2','folded-7t-nand2-access-v1',20,'sky130_fd_sc_hd__nand2_1_placement_replay'),
                ('TIEHI','Tiehi','folded-7t-tiehi-access-v1',1,'seven_t_tiehi_inv_v1'),
                ('TIELO','Tielo','folded-7t-tielo-access-v1',1,'seven_t_tielo_inv_v1'),
                ('BUF','Buffer','folded-7t-buf-access-v1',10,'research_buf_2inv_v1'),
            ):
                access=directory/folder_name/point
                if (access/'route.json').is_file():
                    routed=read(access/'route.json')
                    physical=load(routed['source'])
                    plan=load(physical['plan'])
                    expected={pin:sorted([x,y] for x,y,_ in group) for pin,group in plan['selected'].items()}
                    if (physical['point']!=point or plan['master']!=master or plan['variables']!=v or plan['design']!=source
                            or set(expected)!={'INV':{'A','Y'},'BUF':{'A','Y'},'NAND2':{'A','B','Y'},'TIEHI':{'HI'},'TIELO':{'LO'}}[function] or routed['coveredCentersNm']!=expected or len(routed['cases'])!=v['pin_access_count']):
                        raise ValueError(f'Routed {function} differs from the requested geometry or design')
                    routed_ref=ref(access/'route.json')
                    rows[point]['routed'+label]=routed_ref
                    measured=access/'electrical'/point/'receipt.json'
                    if measured.is_file():
                        record=read(measured)
                        result=load(record['result'])
                        extraction=load(record['extraction'])
                        if (record['point']!=point or record['design']!=source or record['variables']!=v
                                or record['route']!=routed_ref or float(load(record['model'])['scale'])!=v['vth0Scale']
                                or extraction['gdsSha256']!=physical['gds']['sha256'] or not result['accepted']
                                or record['pairedMetrics']!=metrics or len(result['kpi_snapshot']['directMetrics'])!=metrics
                                or result['kpi_snapshot']['directMetrics'].keys()!=result['kpi_snapshot']['libcharxMetrics'].keys()):
                            raise ValueError(f'{function} measurement differs from sampled geometry or threshold')
                        if function in ('TIEHI','TIELO'):
                            constant=int(function=='TIEHI')
                            conditions=json.loads(result['artifacts']['characterizationConditionsCanonicalJson'])
                            cell,=conditions['cells']
                            static=record['static']
                            if (cell['function']!=str(constant) or cell['name']!=master or cell['inputs']!=[]
                                    or cell['output']!=function[3:] or cell['truthTable']!={'':constant}
                                    or conditions['timingArcCount']!=0 or static['timingArcs']!=0
                                    or static['result']!=record['result'] or static['selectedLiberty']!=record['liberties'][1]):
                                raise ValueError('Constant-cell measurement differs from the requested output')
                        rows[point]['measured'+label]=ref(measured)
                        publication=access/'platform'/point/'verified-window-profile/publication.json'
                        if publication.is_file():
                            released=read(publication)
                            run=load(released['workflow'])
                            if (released['measurement']!=ref(measured) or released['metricsPerMethod']!=metrics
                                    or run['pointId']!=point or run['identity']['variables']!=v or run['design']!=source
                                    or run['catalog']!=released['catalog'] or run['cell']!=released['entry']['id']
                                    or run['workflow']['status']!='awaiting-qualification'):
                                raise ValueError(f'{function} publication differs from the sampled measurement')
                            if function in ('TIEHI','TIELO'):
                                verify_constant_replay(released, record, result)
                            rows[point].setdefault('publishedCells',{})[function]=ref(publication)
            if LIBRARY_CELLS.issubset(rows[point].get('publishedCells', {})):
                rows[point]['workflow'] = 'folded-7t-published'
                rows[point]['directory'] = str(directory/(point+'-dual-library'))
        if kind=='requires-physical-source' and v['tx_arrangement']=='interdigit':
            inv = interdigit_inverter_source(directory,v['cell_height_tracks'],design.get('catalog'))
            if inv:
                rows[point]['inverterSourceConstraint'] = inv
            stages=['nand2-placement']
            if v['cell_height_tracks'] in (7,9):
                stages.append('nand2-native-route')
                stages.append('nand2-route-readback')
            rows[point]['nand2Prototype']=dict(stages=stages,scope='shared-height-and-arrangement',
                outstanding=['pin-access-count','pin-offset-phase','verified-routed-layout','point-characterization'])
            from m02_interdigit_composed_access import matches_geometry, geometry_folder, verify_route, electrical_workspace
            if v['cell_height_tracks']==7:
                base=directory/'interdigit-nand-placement-v1'
                order=base/'h7-composed-source-v1/candidate-3/gate-order.json'
                if order.is_file():
                    geometry=read(order)
                    physical=load(geometry['physical'])
                    for role in ('gds','source','original','lvsDatabase'):
                        checked_artifact(geometry[role])
                    if (geometry['original']!=read(base/'h7/receipt.json')['netlist']
                            or geometry['cellHeightUm']!=2.1 or geometry['ports']!=['A','B','VDD','VSS','Y']
                            or [''.join(g[1] for g in row) for row in geometry['rows']]!=['ABAB','AABBAABB']
                            or geometry['gds']!=ref(order.parent/'nand.gds')
                            or geometry['lvsDatabase']!=ref(order.parent/'run/sky130_lvs/lvs.lvsdb')
                            or physical['gds_hash']!='sha256:'+geometry['gds']['sha256']
                            or physical['source_netlist_hash']!='sha256:'+geometry['source']['sha256']
                            or not physical['pass'] or not physical['lvs']['pin_bindings']['pass']
                            or [deck['marker_count'] for deck in physical['drc']['decks']]!=[0,0]):
                        raise ValueError('7T interdigit base differs from the checked NAND2 layout')
                    rows[point]['nand2Prototype'].update(sharedPhysicalLayout=ref(order),
                        outstanding=['pin-access-count','pin-offset-phase','verified-external-route',
                                     'point-characterization','platform-publication'])
            height=v['cell_height_tracks']
            if matches_geometry(v) and (height==9 or 'sharedPhysicalLayout' in rows[point]['nand2Prototype']):
                pads=directory/'interdigit-nand-placement-v1'/f'h{height}-composed-source-v1'/geometry_folder(v['pin_access_count'],v['pin_offset_phase'],height)
                prototype=rows[point]['nand2Prototype']
                prototype['stages'].extend(['nand2-access-route','nand2-access-measure','nand2-publish'])
                if (pads/'route.json').is_file():
                    routed=verify_route(pads,v)
                    index_derived_inverter(rows[point],pads,point,design,source)
                    prototype.update(sampledRoute=routed,outstanding=['point-characterization','platform-publication'])
                    workspace=electrical_workspace(pads,v,point)
                    receipt=workspace/'electrical'/point/'receipt.json'
                    if receipt.is_file():
                        measured=read(receipt)
                        result=load(measured['result'])
                        if (measured['point']!=point or measured['variables']!=v or measured['design']!=source
                                or measured['route']!=routed or measured['pairedMetrics']!=20 or not result['accepted']
                                or result['code']!='PASS' or len(result['kpi_snapshot']['directMetrics'])!=20):
                            raise ValueError('Stored interdigit NAND2 measurement differs from its sampled route')
                        extraction=load(measured['extraction'])
                        if workspace!=pads and extraction.get('capacitanceReduction')!={'mode':'retain-all','minimumFf':0.0}:
                            raise ValueError('Interdigit NAND2 requires the unreduced extraction')
                        model=load(measured['model'])
                        metrics=result['kpi_snapshot']
                        if (extraction['gdsSha256']!=load(load(routed)['source'])['gds']['sha256']
                                or extraction['extractionScope']!='parasitic-rc' or not extraction['parasiticsIncluded']
                                or str(model['scale'])!=str(v['vth0Scale'])
                                or metrics['directMetrics'].keys()!=metrics['libcharxMetrics'].keys()
                                or len(measured['liberties'])!=2):
                            raise ValueError('Incomplete sampled interdigit NAND2 characterization')
                        for liberty in measured['liberties']: checked_artifact(liberty)
                        entry, = [cell for cell in load(design['catalog'])['cells']
                                  if cell['height']==height and cell['function']=='NAND2']
                        verify_interdigit_measurement(measured,result,extraction,model,load(entry['config'])['assets'])
                        prototype.update(measurement=ref(receipt),outstanding=['platform-publication'])
                        rows[point].setdefault('measuredCells', {})['NAND2'] = ref(receipt)
                        publication = workspace/'platform'/point/'verified-window-profile/publication.json'
                        prototype['publicationDirectory'] = str(publication.parent)
                        if publication.is_file():
                            index_interdigit_publication(rows[point], publication, receipt, 'NAND2', 20,
                                                         point, v, source, result, extraction)
                            prototype.update(publication=ref(publication),outstanding=[])



    buffer_root = directory/'interdigit-buffer-placement-v1'
    from m02_7t_fold_inverter_measure import verify_buffer_layout_point
    buffer_routes = []
    for route_file in buffer_root.glob('h*/minimum-width-source-*/access-*/access-build-*/route.json'):
        physical = load(read(route_file)['source'])
        plan = load(physical['plan'])
        published_source = (route_file.parent/'platform'/plan['point']/'verified-window-profile/publication.json').is_file()
        request = checked_artifact(plan['source']['request'])
        donor_file = checked_artifact(plan['source']['netlist']).with_name('physical.json')
        donor = dict(lefEvidence=ref(Path(read(request)['evidence'])), physical=ref(donor_file))
        source_physical = load(donor['physical'])
        if (plan['source']['gds'] != source_physical['gds']
                or plan['source']['netlist'] != source_physical['reference']):
            raise ValueError('Buffer route does not match its physical donor')
        buffer_routes.append((route_file, physical, plan, donor))
        if published_source:
            for target, row in rows.items():
                if (variables[target]['cell_height_tracks'],variables[target]['tx_arrangement']) == (9,'interdigit'):
                    if row.setdefault('interdigitBufferSource',donor) != donor:
                        raise ValueError('Ambiguous physical source for the 9T interdigit buffer')
    for route_file, physical, plan, donor in buffer_routes:
        for target, row in rows.items():
            if target != plan['point'] and donor != row.get('interdigitBufferSource'):
                continue
            if dict(variables[target], vth0Scale=plan['variables']['vth0Scale']) != plan['variables']:
                continue
            verify_buffer_layout_point(design_file, plan, physical, target)
            if 'interdigitBufferRoute' in rows[target]:
                raise ValueError('Multiple eligible buffer routes for the same sample')
            rows[target]['interdigitBufferRoute'] = ref(route_file)
    for receipt in buffer_root.glob('h*/minimum-width-source-*/access-*/access-build-*/electrical/m02-*/receipt.json'):
        point = receipt.parent.name
        if selected_point is not None and point != selected_point:
            continue
        layout = receipt.parents[2]
        publication = layout/'platform'/point/'verified-window-profile/publication.json'
        measured = read(receipt)
        v = variables[point]
        route = load(measured['route'])
        physical = load(route['source'])
        plan = load(physical['plan'])
        result = load(measured['result'])
        extraction = load(measured['extraction'])
        model = load(measured['model'])
        cell, = json.loads(result['artifacts']['characterizationConditionsCanonicalJson'])['cells']
        centers = {pin:sorted([x,y] for x,y,_ in group) for pin,group in plan['selected'].items()}
        verify_buffer_layout_point(design_file, plan, physical, point)
        if (measured['route'] != ref(layout/'route.json') or measured['point'] != point
                or measured['variables'] != v
                or measured['design'] != source or plan['design'] != source
                or v['tx_arrangement'] != 'interdigit' or route['coveredCentersNm'] != centers
                or set(centers) != {'A','Y'} or any(len(c) != v['pin_access_count'] for c in centers.values())
                or cell['name'] != plan['master'] or cell['truthTable'] != {'0':0,'1':1}
                or float(model['scale']) != v['vth0Scale'] or extraction['gdsSha256'] != physical['gds']['sha256']
                or not result['accepted'] or result['code'] != 'PASS' or measured['pairedMetrics'] != 10
                or len(result['kpi_snapshot']['directMetrics']) != 10):
            raise ValueError('Interdigit buffer differs from its sampled design, route or measurement')
        entry, = [e for e in load(design['catalog'])['cells'] if e['height']==v['cell_height_tracks'] and e['function']=='BUF']
        verify_interdigit_measurement(measured,result,extraction,model,load(entry['config'])['assets'])
        for liberty in measured['liberties']:
            checked_artifact(liberty)
        row = rows[point]
        if 'BUF' in row.get('measuredCells', {}):
            raise ValueError('Multiple interdigit buffer measurements for the same sample')
        if publication.is_file():
            index_interdigit_publication(row,publication,receipt,'BUF',10,point,v,source,result,extraction)
        row.setdefault('measuredCells', {})['BUF'] = ref(receipt)

    tie_donors = {path:(physical,plan) for path,physical,plan,_ in buffer_routes}
    for row in rows.values():
        if row['variables']['cell_height_tracks']==7 and row.get('interdigitBufferRoute'):
            path=checked_artifact(row['interdigitBufferRoute'])
            if path not in tie_donors:
                physical=load(read(path)['source'])
                tie_donors[path]=(physical,load(physical['plan']))
    for route_file,(parent,donor_plan) in tie_donors.items():
        for tie_route in route_file.parent.glob('tie*/windowed-*/route.json'):
            route=read(tie_route)
            physical=load(route['source'])
            plan=load(physical['plan'])
            constant=load(plan['constant'])
            pin,=plan['selected']
            if (pin not in ('HI','LO') or plan['donor']!=parent['plan']
                    or constant['route']!=ref(route_file.parent/'physical.json')
                    or not constant['physicalPass'] or physical['gds']!=constant['gds']
                    or physical['pv']!=constant['summary'] or plan['selected'][pin]!=donor_plan['selected']['Y']
                    or plan['master']!=load(physical['pv'])['layout_topcell']
                    or route['coveredCentersNm']!={pin:sorted([x,y] for x,y,_ in plan['selected'][pin])}):
                raise ValueError('Constant route differs from its interdigit donor')
            function='TIE'+pin
            for point,row in rows.items():
                if row.get('interdigitBufferRoute')!=ref(route_file): continue
                routes=row.setdefault('interdigitTieRoutes',{})
                if function in routes: raise ValueError('Ambiguous constant route for '+point)
                routes[function]=ref(tie_route)
                from m02_remeasure_reduced_static import static_workspace
                workspace = static_workspace(tie_route.parent, point)
                receipt=workspace/'electrical'/point/'receipt.json'
                if not receipt.is_file(): continue
                m=read(receipt)
                result=load(m['result'])
                v=variables[point]
                conditions=json.loads(result['artifacts']['characterizationConditionsCanonicalJson'])
                cell,=conditions['cells']
                if (m['point']!=point or m['design']!=source or m['variables']!=v or m['route']!=ref(tie_route)
                        or float(load(m['model'])['scale'])!=v['vth0Scale'] or load(m['extraction'])['gdsSha256']!=physical['gds']['sha256']
                        or not result['accepted'] or m['pairedMetrics']!=1 or cell['name']!=plan['master']
                        or cell['inputs']!=[] or cell['output']!=pin or cell['truthTable']!={'':int(pin=='HI')}
                        or m['static']['result']!=m['result'] or conditions['timingArcCount']!=0):
                    raise ValueError('Constant measurement differs from its requested point or geometry')
                for liberty in m['liberties']: checked_artifact(liberty)
                row.setdefault('measuredCells',{})[function]=ref(receipt)
                publication=workspace/'platform'/point/'verified-window-profile/publication.json'
                if publication.is_file():
                    released=read(publication)
                    run=load(released['workflow'])
                    if (released['measurement']!=ref(receipt) or released['metricsPerMethod']!=1 or run['design']!=source
                            or run['identity']['variables']!=v or run['pointId']!=point or released['entry']['function']!=function
                            or run['cell']!=released['entry']['id'] or released['catalog']!=run['catalog']
                            or released['entry'] not in load(run['catalog'])['cells']
                            or run['workflow']['status']!='awaiting-qualification'
                            or [s['kind'] for s in run['workflow']['stages']]!=['generate','model-variant','lef','pv','char-bridge']
                            or any(s['status']!='succeeded' for s in run['workflow']['stages'])):
                        raise ValueError('Published constant differs from sampled workflow')
                    verify_constant_replay(released,m,result)
                    row.setdefault('publishedCells',{})[function]=ref(publication)

    samples=directory/'m02-30-dual-nand-v1'
    phase_zero_nand=samples/'phase0-original/repair3/windowed'
    phase_zero_inv=directory/'m02-phase0-dual-inverter-v1/h48/sky130_inverter_w2_0'
    buffers=directory/'m02-dual-buf-v1'
    buffer_cell=buffers/'attempt-1/research_buf_2inv_v1_w3_0_disp1'
    phase_zero_buffer=buffers/'phase0-attempt-1'/buffer_cell.name
    for function,count,receipts,route,platform,suffix in (
        ('INV',10,phase_zero_inv.glob('electrical/*/receipt.json'),phase_zero_inv/'directed/receipt.json',phase_zero_inv/'platform','verified-window-profile'),
        ('NAND2',20,phase_zero_nand.glob('electrical/*/receipt.json'),phase_zero_nand/'routes/receipt.json',phase_zero_nand/'platform','verified-window-profile'),
        ('NAND2',20,samples.glob('electrical/*/receipt.json'),samples/'route-access-v1/receipt.json',samples/'platform','verified-runtime'),
        ('BUF',10,phase_zero_buffer.glob('m02-*/receipt.json'),phase_zero_buffer/'routes-1/receipt.json',buffers/'platform',''),
        ('BUF',10,buffer_cell.glob('m02-*/receipt.json'),buffer_cell/'routes-1/receipt.json',buffers/'platform',''),
    ):
        for receipt in receipts:
            record=read(receipt)
            point=receipt.parent.name
            if selected_point is not None and point != selected_point:
                continue
            if (point!=record['point'] or variables.get(point)!=record['variables']
                    or record['design']!=source or record['route']!=ref(route)
                    or load(record['model'])['scale']!=str(variables[point]['vth0Scale'])):
                raise ValueError(function+' measurement belongs to a different design point')
            if load(load(record['route'])['source'])['phase']!=variables[point]['pin_offset_phase']:
                raise ValueError(function+' contact phase differs from design point')
            result=load(record['result'])
            kpi=result['kpi_snapshot']
            if (not result['accepted'] or result['code']!='PASS' or record['pairedMetrics']!=count
                    or len(kpi['directMetrics'])!=count or kpi['directMetrics'].keys()!=kpi['libcharxMetrics'].keys()):
                raise ValueError(function+' measurement is incomplete')
            rows[point].setdefault('measuredCells',{})[function]=ref(receipt)
            publication=platform/point/suffix/'publication.json'
            if publication.is_file():
                record=read(publication)
                run=load(record['workflow'])
                if (record['measurement']!=ref(receipt) or run['catalog']!=record['catalog'] or run['cell']!=record['entry']['id']
                        or run['pointId']!=point or run['identity']['variables']!=variables[point]
                        or run['workflow']['status']!='awaiting-qualification' or record['metricsPerMethod']!=count):
                    raise ValueError(function+' publication differs from measured point')
                rows[point].setdefault('publishedCells',{})[function]=ref(publication)
    ties=directory/'m02-dual-ties-v1/attempt-1'
    for function in ('TIEHI','TIELO'):
        master='research_'+function.lower()+'_inv_v1'
        receipts=set()
        for layout in (ties/master, ties.parent/'phase0-columns'/master):
            receipts.update(layout.glob('m02-*/receipt.json'))
            for revision in layout.glob('stable-site-v1/m02-*/receipt.json'):
                if (ties.parent/'platform'/revision.parent.name/function.lower()/'stable-site-v1/publication.json').is_file():
                    receipts.add(layout/revision.parent.name/'receipt.json')
        for receipt in sorted(receipts):
            cell=receipt.parent.parent
            phase=int(cell.parent==ties)
            point=receipt.parent.name
            publication=ties.parent/'platform'/point/function.lower()/'publication.json'
            revised=publication.parent/'stable-site-v1/publication.json'
            if revised.is_file():
                publication=revised
                receipt=cell/'stable-site-v1'/point/'receipt.json'
            item=read(receipt)
            if selected_point is not None and point != selected_point:
                continue
            if (point!=item['point'] or item['master']!=master or item['design']!=source
                    or item['variables']!=variables.get(point)
                    or item['route']!=ref(cell/('routes-1' if phase else 'routes-full')/'receipt.json')
                    or variables[point]['pin_offset_phase']!=phase
                    or item['model']!=(read(samples/'electrical'/point/'receipt.json')['model'] if phase else
                        read(directory/'m02-dual-sequential-v1/function'/point/'research_hierarchical_latch/receipt.json')['modelManifest'])):
                raise ValueError('Static tie measurement differs from sampled point')
            view=load(load(item['route'])['windows'])
            result=load(item['result'])
            if (view['gds']!=item['gds'] or view['lef']!=item['lef']
                    or load(item['extraction'])['gdsSha256']!=view['gds']['sha256']
                    or not result['accepted'] or result['code']!='PASS'):
                raise ValueError('Static tie measurement differs from routed geometry')
            rows[point].setdefault('measuredCells',{})[function]=ref(receipt)
            if publication.is_file():
                released=read(publication)
                run=load(released['workflow'])
                if (released['measurement']!=ref(receipt) or released['metricsPerMethod']!=1
                        or run['catalog']!=released['catalog'] or run['cell']!=released['entry']['id']
                        or run['pointId']!=point or run['identity']['variables']!=variables[point]
                        or run['workflow']['status']!='awaiting-qualification'):
                    raise ValueError('Static tie publication differs from measured point')
                if publication==revised:
                    runtime=load(released['entry']['config'])['charRuntime']
                    if (load(item['extraction'])['extractor']!=runtime['pexDriver']
                            or released.get('comparedNodes',0)<=0 or released.get('comparedParasitics',0)<=0):
                        raise ValueError('Stable site publication lacks matching extraction and network comparison')
                    verify_constant_replay(released,item,result)
                rows[point].setdefault('publishedCells',{})[function]=ref(publication)
    for proof in directory.glob('*/published-check.json'):
        record=read(proof)
        if 'windowCount' not in record or not (proof.parent/'lef-windows.json').is_file():
            continue
        receipt=proof.parent/'receipt.json'
        run=read(receipt)
        if run.get('cell')!='sky130_inverter':
            continue
        point=run['pointId']
        if selected_point is not None and point != selected_point:
            continue
        windows=read(proof.parent/'lef-windows.json')
        if (run['design']!=source or run['identity']['variables']!=variables.get(point)
                or record['receiptSha256']!=ref(receipt)['sha256'] or record['point']!=point
                or run['workflow']['status']!='awaiting-qualification' or record['pairedMetrics']!=10
                or windows['workflow']!=run['workflow']['id'] or windows['variables']!=variables[point]
                or len(windows['windows'])!=record['windowCount']):
            raise ValueError('Published inverter differs from sampled point')
        rows[point].setdefault('publishedCells',{})['INV']=ref(proof)
    for proof in directory.glob('*-access-inverter-publication/publication.json'):
        record=read(proof)
        point=record['point']
        if selected_point is not None and point != selected_point:
            continue
        run=load(record['workflow'])
        if (record['design']!=source or record['variables']!=variables.get(point)
                or run['design']!=source or run['pointId']!=point or run['identity']['variables']!=record['variables']
                or run['workflow']['status']!='awaiting-qualification' or record['pairedMetrics']!=10):
            raise ValueError('Native inverter publication differs from sampled point')
        rows[point].setdefault('publishedCells',{})['INV']=ref(proof)
    dual=directory/'m02-dual-sequential-v1'
    layout_dir=dual/'phase0-attempt-1'
    masters=('research_hierarchical_latch','research_nand_dff_reset_v1','research_nand_dff_set_v1')
    for path in sorted(layout_dir.glob('m02-*-layouts.json')):
        point=path.name.removesuffix('-layouts.json')
        if selected_point is not None and point != selected_point:
            continue
        record=read(path)
        v=variables[point]
        if (record['point']!=point or record['design']!=source or record['variables']!=v
                or set(record['cells'])!=set(masters) or
                tuple(v[k] for k in ('cell_height_tracks','tx_arrangement','pin_access_count','pin_offset_phase'))!=(9,'fold',2,0)):
            raise ValueError('Physical layouts differ from the selected sampling point')
        for master in masters:
            cell=record['cells'][master]
            route=load(cell['route'])
            view=load(route['source'])
            if (cell['route']!=ref(layout_dir/master/'routes-windowed/receipt.json')
                    or cell['gds']!=view['gds'] or cell['lef']!=view['lef']
                    or view['phase']!=0 or view['count']!=2 or route['coveredCentersNm']!=view['centersNm']):
                raise ValueError('Physical layout does not match verified routed access: '+master)
        rows[point]['sequentialLayouts']=ref(path)
    for proof in dual.glob('measurements/m02-*/DFF_*/receipt.json'):
        kind=proof.parent.name
        point=proof.parent.parent.name
        if selected_point is not None and point != selected_point:
            continue
        record=read(proof)
        request=load(record['request'])
        product=load(record['producer'])
        result=load(product['outputs']['result'])
        origin=request['sourceProvenance']
        if (kind not in ('DFF_RESET','DFF_SET') or record['point']!=point or record['function']!=kind
                or origin['design']!=source or origin['point']!=point or origin['variables']!=variables.get(point)
                or request['function']!=kind or product['inputRequest']!=record['request']
                or not result['accepted'] or result['function']!=kind or result['code']!='PASS'
                or record['leakage']!=request['leakageEvidence'] or record['timing']!=request['timingEvidence']):
            raise ValueError('Sequential measurement belongs to another point or function')
        rows[point].setdefault('measuredCells',{})[kind]=ref(proof)
        publication=dual/'platform'/point/kind/'publication.json'
        if publication.is_file():
            pub=read(publication)
            run=load(pub['workflow'])
            check=load(pub['verified'])
            if (run['design']!=source or run['pointId']!=point or run['identity']['variables']!=variables[point]
                    or run['workflow']['status']!='awaiting-qualification' or run['catalog']!=pub['catalog']
                    or check['cell']!=run['cell'] or check['master']!=request['master']
                    or check['liberty']!=product['outputs']['liberty']['sha256']
                    or any(check[key]['sha256']!=record[key]['sha256'] for key in ('leakage','timing'))):
                raise ValueError('Sequential publication differs from measurements')
            rows[point].setdefault('publishedCells',{})[kind]=ref(publication)
    for publication in dual.glob('platform/m02-*/LATCH_N/publication.json'):
        point=publication.parent.parent.name
        if selected_point is not None and point != selected_point:
            continue
        pub=read(publication)
        run=load(pub['workflow'])
        check=load(pub['verified'])
        function,_,sweep=selected(point,dual/'function'/point/'research_hierarchical_latch/receipt.json')
        request=load(load(pub['entry']['config'])['charRuntime']['bridgeTemplate'])
        if (run['design']!=source or run['pointId']!=point or run['identity']['variables']!=variables[point]
                or run['workflow']['status']!='awaiting-qualification' or run['catalog']!=pub['catalog']
                or check['cell']!=run['cell'] or check['gds']!=sweep['gds']['sha256']
                or request['extractedNetlist']!=function['input']
                or check['request']!=load(pub['entry']['config'])['charRuntime']['bridgeTemplate']['sha256']):
            raise ValueError('Latch publication differs from the sampled layout or measurement')
        rows[point].setdefault('publishedCells',{})['LATCH_N']=ref(publication)
    for marker in directory.glob('m02-*-dual-library/sampled-latch/published.json'):
        point=marker.parents[1].name.removesuffix('-dual-library')
        if selected_point is not None and selected_point!=point:
            continue
        from m02_7t_fold_inverter_publish import folded_latch_publication
        binding=read(marker)
        pub=load(binding['publication'])
        assembly=load(binding['assembly'])
        manifest=load(assembly['producerManifest'])
        if (assembly['point']!=point or variables[point]['tx_arrangement']!='interdigit'
                or assembly['inputs']['sourceProvenance']['design']!=source
                or folded_latch_publication(checked_artifact(binding['publication']).parent,point,
                    pub['entry'],pub['catalog'],assembly,manifest,source,execute=False)!=binding['publication']):
            raise ValueError('Indexed latch differs from measured contact layout')
        rows[point].setdefault('publishedCells',{})['LATCH_N']=binding['publication']
    for marker in directory.glob('m02-*-dual-library/sampled-triggers/DFF_*/published.json'):
        point=marker.parents[2].name.removesuffix('-dual-library')
        function=marker.parent.name
        if selected_point is not None and selected_point!=point:
            continue
        if variables[point]['tx_arrangement']!='interdigit' or function not in ('DFF_SET','DFF_RESET'):
            raise ValueError('Unexpected sampled trigger publication')
        from m02_sampled_trigger_publication import read_publication
        rows[point].setdefault('publishedCells',{})[function]=read_publication(directory,point,function)
    return rows


def command(design_file, point, row, target, runtime_source):
    kind=row['workflow']
    if target in ('reset-prepare','set-prepare','reset-measure','set-measure','reset-publish','set-publish') and row.get('latchPhysicalStage'):
        if runtime_source: raise ValueError('Folded DFF uses its sampled catalog runtime')
        kind,stage=target.split('-')
        if stage=='publish':
            return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_publish.py'),str(design_file.parent),point,'DFF_'+kind.upper()]
        return [sys.executable,str(TOOLS/'m02_folded_dff_characterization.py'),str(design_file.parent),
                point,'DFF_'+kind.upper(),*(['--prepare-only'] if stage=='prepare' else [])]
    if target=='latch-publish' and row.get('latchPhysicalStage'):
        if runtime_source:
            raise ValueError('Folded latch publication uses the catalog runtime')
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_publish.py'),str(design_file.parent),point,'LATCH_N']
    if target.startswith('latch-contact-') and row.get('variables',{}).get('tx_arrangement')=='interdigit':
        if runtime_source: raise ValueError('Latch measurement requires the selected point model')
        captures = contact_latch_functions(point, row)
        if len(captures) > 1:
            raise ValueError('Multiple measured contact layouts for the same point')
        resume = ['--contact-function', str(captures[0])] if captures else []
        return [sys.executable,str(TOOLS/'m02_sampled_sequential_pv.py'),str(design_file.parent),point,
                'LATCH_N','--contact-layout',*resume,'--through',target.removeprefix('latch-contact-')]
    if target in ('latch-access-pads','latch-constraints','latch-charge-acquire') and row.get('variables', {}).get('tx_arrangement') == 'interdigit':
        if runtime_source:
            raise ValueError('Latch measurement requires the selected point model')
        return [sys.executable, str(TOOLS/'m02_sampled_sequential_pv.py'), str(design_file.parent),
                point, 'LATCH_N', '--through', 'latch-pads' if target=='latch-access-pads' else target.removeprefix('latch-')]
    if target in ('reset-access-publish','set-access-publish'):
        if runtime_source or row['variables']['tx_arrangement']!='interdigit':
            raise ValueError('Trigger publication requires the selected interdigit model')
        return [sys.executable,str(TOOLS/'m02_sampled_trigger_publication.py'),str(design_file.parent),
                point,'DFF_'+target.split('-')[0].upper()]
    if (target in ('reset-access-prepare','set-access-prepare','reset-access-timing','set-access-timing','reset-access-leakage','set-access-leakage','reset-access-assemble','set-access-assemble','reset-access-pads','set-access-pads','reset-access-contactchar','set-access-contactchar','reset-access-extract','set-access-extract','latch-access-extract',
                   'latch-access-timing','latch-access-leakage',
                   'reset-access-function','set-access-function','latch-access-function')
            and row.get('variables',{}).get('tx_arrangement')=='interdigit'):
        if runtime_source: raise ValueError('Sequential extraction uses the selected point model')
        family,_,stage=target.split('-')
        function={'reset':'DFF_RESET','set':'DFF_SET','latch':'LATCH_N'}[family]
        if stage == 'contactchar':
            stage = 'dff-contact-char'
        if family != 'latch' and stage in ('timing','leakage','assemble','pads'):
            stage = 'dff-'+stage
        return [sys.executable,str(TOOLS/'m02_sampled_sequential_pv.py'),str(design_file.parent),point,function,'--through',stage]
    if target in ('reset-source-gds','set-source-gds','latch-source-gds',
                  'reset-source-route','set-source-route','latch-source-route') and row['variables']['tx_arrangement']=='interdigit':
        if runtime_source: raise ValueError('Sequential source layout requires the selected point model')
        function={'reset':'DFF_RESET','set':'DFF_SET','latch':'LATCH_N'}[target.split('-')[0]]
        stage=['--through','route'] if target.endswith('-route') else []
        return [sys.executable,str(TOOLS/'m02_sampled_sequential_pv.py'),str(design_file.parent),point,function,*stage]
    if target in ('reset-source-function','set-source-function','reset-source-place','set-source-place') and row['variables']['tx_arrangement']=='interdigit':
        if runtime_source: raise ValueError('DFF simulation uses the sampled model')
        function='DFF_'+target.split('-')[0].upper()
        if target.endswith('-function'):
            return [sys.executable,str(TOOLS/'m02_sampled_dff_controls.py'),str(design_file.parent),point,function]
        return [sys.executable,str(TOOLS/'m02_interdigit_dff_source.py'),str(design_file.parent),point,function,*{'function':[], 'place':['--place'], 'route':['--route']}[target.split('-')[-1]]]
    if target=='latch-source-function' and row['variables']['tx_arrangement']=='interdigit':
        if runtime_source: raise ValueError('Schematic verification uses the sampled model')
        return [sys.executable,str(TOOLS/'m02_interdigit_latch_source.py'),str(design_file.parent),point]
    if target=='latch-assemble':
        from m02_7t_fold_inverter import access_directory
        if runtime_source or not row.get('latchPhysicalStage'):
            raise ValueError('Latch assembly requires a sampled folded latch and its catalog model')
        folder=access_directory(design_file.parent,point,'LATCH_N')/'electrical'/point
        python=os.environ.get('M02_LIBCHARX_PYTHON') or str(Path.home()/'LibCharX/.venv/bin/python')
        return [python,str(TOOLS/'m02_folded_latch_assembly.py'),point,str(folder)]
    if target in ('latch-charge','latch-charge-acquire','latch-constraints') and row.get('latchPhysicalStage'):
        from m02_7t_fold_inverter import access_directory
        if runtime_source:
            raise ValueError('Folded latch measurement uses the sampled catalog model')
        folder=access_directory(design_file.parent,point,'LATCH_N')/'electrical'/point
        if target=='latch-charge':
            return [sys.executable,str(TOOLS/'m02_folded_latch_charge_domain.py'),
                    point,str(folder/'functional.json'),str(folder/'charge')]
        if target=='latch-constraints':
            python=os.environ.get('M02_LIBCHARX_PYTHON') or str(Path.home()/'LibCharX/.venv/bin/python')
            return [python,str(TOOLS/'m02_sample_routed_latch_constraints.py'),point,
                    str(folder/'functional.json'),str(folder/'extracted-latch.json'),str(folder/'constraints')]
        return [sys.executable,str(TOOLS/'m02_sample_latch_charge_acquisition.py'),
                point,str(folder/'functional.json'),str(folder/'charge')]
    if target in ('latch-access-extract','latch-access-function','latch-access-timing','latch-access-leakage') and row.get('latchPhysicalStage'):
        if runtime_source: raise ValueError('Latch extraction uses the sampled catalog model')
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_measure.py'),str(design_file.parent),point,'--cell','LATCH_N',*{'latch-access-extract':[],'latch-access-function':['--check-function'],'latch-access-timing':['--timing'],'latch-access-leakage':['--leakage']}[target]]
    if target in ('reset-access-route','set-access-route','reset-access-extract','set-access-extract','reset-access-function','set-access-function') and row.get('latchPhysicalStage'):
        if runtime_source: raise ValueError('DFF routing uses the sampled catalog layout')
        function='DFF_RESET' if target.startswith('reset-') else 'DFF_SET'
        if target.endswith(('-extract','-function')):
            flags=['--check-function'] if target.endswith('-function') else []
            return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_measure.py'),str(design_file.parent),point,'--cell',function,*flags]
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter.py'),str(design_file.parent),point,'--cell',function,'--route']
    if target=='latch-access-route' and row.get('latchPhysicalStage'):
        if runtime_source: raise ValueError('Latch routing uses the sampled catalog layout')
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter.py'),str(design_file.parent),point,'--cell','LATCH_N','--route']
    if target in ('tiehi-access-route','tielo-access-route') and row.get('interdigitBufferRoute'):
        if runtime_source: raise ValueError('Expected the sampled constant runtime')
        donor=checked_artifact(read(checked_artifact(row['interdigitBufferRoute']))['source'])
        return [sys.executable,str(TOOLS/'m02_interdigit_tie_layout.py'),str(donor),target[3:5].upper(),'--route']
    if (target in ('tiehi-publish','tielo-publish') and row.get('interdigitBufferRoute')
            and 'BUF' not in row.get('publishedCells',{})):
        raise ValueError('Publish the sampled BUF before publishing its constant cells')
    if target in ('tiehi','tielo','tiehi-publish','tielo-publish') and row.get('interdigitTieRoutes'):
        function=target.split('-')[0].upper()
        if function in row['interdigitTieRoutes']:
            if runtime_source: raise ValueError('Expected the sampled constant runtime')
            root=checked_artifact(row['interdigitTieRoutes'][function]).parent
            publish=target.endswith('-publish')
            script='m02_7t_fold_inverter_'+('publish' if publish else 'measure')+'.py'
            return [sys.executable,str(TOOLS/script),str(design_file.parent),point,*([function] if publish else ['--cell',function]),
                    '--interdigit-tie',str(root)]
    if row.get('interdigitBufferRoute') and target in ('tiehi','tielo','tiehi-publish','tielo-publish'):
        if runtime_source: raise ValueError('Expected the sampled constant runtime')
        donor=checked_artifact(read(checked_artifact(row['interdigitBufferRoute']))['source'])
        return [sys.executable,str(TOOLS/'m02_interdigit_tie_layout.py'),str(donor),target[3:5].upper(),
                '--point',point,'--through','publish' if target.endswith('-publish') else 'measure']
    if row.get('tiePhysicalStages') and target in ('tiehi-access-route','tielo-access-route','tiehi','tielo','tiehi-publish','tielo-publish'):
        if runtime_source: raise ValueError('Expected the catalog static-cell runtime')
        function=target.split('-')[0].upper()
        if target.endswith('-publish'):
            return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_publish.py'),str(design_file.parent),point,function]
        if target.endswith('-route'):
            return [sys.executable,str(TOOLS/'m02_7t_fold_inverter.py'),str(design_file.parent),point,'--cell',function,'--route']
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_measure.py'),str(design_file.parent),point,'--cell',function]
    if (target in ('buf','buf-publish','buf-access-route','buf-access-layout') and row.get('variables',{}).get('tx_arrangement')=='interdigit'
            and row['variables']['cell_height_tracks']==7):
        if target=='buf-publish' and 'INV' not in row.get('publishedCells',{}):
            raise ValueError('Publish the sampled inverter before its derived buffer')
        if runtime_source: raise ValueError('The buffer layout uses its sampled inverter source')
        return [sys.executable,str(TOOLS/'m02_interdigit_buffer_pair.py'),str(design_file.parent),'--point',point,
                *{'buf-access-layout':[], 'buf-access-route':['--route'], 'buf':['--measure'], 'buf-publish':['--publish']}[target]]
    if target in ('buf','buf-publish') and row.get('interdigitBufferRoute'):
        if runtime_source:
            raise ValueError('Interdigit buffer requires its recorded runtime')
        route = checked_artifact(row['interdigitBufferRoute'])
        flag = '--publish' if target == 'buf-publish' else '--measure'
        return [sys.executable,str(TOOLS/'m02_interdigit_buffer_access.py'),'--verified-route',
                str(route),'--point',point,flag]
    if row.get('interdigitBufferSource') and target in ('buf-access-route','buf','buf-publish'):
        if runtime_source:
            raise ValueError('Interdigit buffer requires its recorded runtime')
        source = row['interdigitBufferSource']
        flags = {'buf-access-route':[], 'buf':['--measure'], 'buf-publish':['--publish']}
        return [sys.executable,str(TOOLS/'m02_interdigit_buffer_access.py'),str(checked_artifact(source['physical'])),
                '--lef-evidence',str(checked_artifact(source['lefEvidence'])),'--point',point,
                '--design',str(design_file),*flags[target]]
    if row.get('bufferPhysicalStage') and target in ('buf-access-layout','buf-access-route','buf','buf-publish'):
        if runtime_source: raise ValueError('Expected the catalog buffer runtime')
        script,flags={
            'buf-access-layout':('m02_7t_fold_inverter.py',['--cell','BUF']),
            'buf-access-route':('m02_7t_fold_inverter.py',['--cell','BUF','--route']),
            'buf':('m02_7t_fold_inverter_measure.py',['--cell','BUF']),
            'buf-publish':('m02_7t_fold_inverter_publish.py',['BUF']),
        }[target]
        return [sys.executable,str(TOOLS/script),str(design_file.parent),point,*flags]
    if target=='nand2-publish' and 'nand2-publish' in row.get('nand2Prototype',{}).get('stages',[]):
        if runtime_source: raise ValueError('Composed NAND2 publication requires the recorded runtime')
        return [sys.executable,str(TOOLS/'m02_interdigit_composed_access.py'),str(design_file.parent),'--point',point,'--publish']
    if target=='nand2-publish' and row.get('nand2PhysicalStage'):
        if runtime_source: raise ValueError('Expected the catalog NAND2 runtime')
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_publish.py'),str(design_file.parent),point,'NAND2']
    if target=='inv-publish' and row.get('inverterPhysicalStage'):
        if runtime_source: raise ValueError('Expected the catalog inverter runtime')
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_publish.py'),str(design_file.parent),point]
    if target in ('inv-access-measure','inv-publish') and row.get('nand2Prototype',{}).get('sampledRoute'):
        if runtime_source:
            raise ValueError('Derived inverter requires its sampled runtime')
        if target=='inv-publish' and 'NAND2' not in row.get('publishedCells',{}):
            raise ValueError('Publish the sampled NAND before its derived inverter')
        flag='--publish' if target=='inv-publish' else '--measure'
        return [sys.executable,str(TOOLS/'m02_interdigit_inverter_layout.py'),str(design_file.parent),'--point',point,flag]
    if target=='inv-access-measure':
        if runtime_source or not row.get('inverterPhysicalStage'):
            raise ValueError('Sampled folded 7T inverter required')
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter_measure.py'),str(design_file.parent),point]
    if target in ('nand2-access-layout','nand2-access-route','nand2-access-measure'):
        if runtime_source:
            raise ValueError('NAND2 access requires the recorded runtime')
        if 'nand2-access-route' in row.get('nand2Prototype',{}).get('stages',[]) and target!='nand2-access-layout':
            variables=row['variables']
            from m02_interdigit_composed_access import matches_geometry
            if not matches_geometry(variables):
                raise ValueError('Composed NAND2 layout differs from the selected sample')
            flags=['--measure'] if target=='nand2-access-measure' else []
            return [sys.executable,str(TOOLS/'m02_interdigit_composed_access.py'),str(design_file.parent),'--point',point,*flags]
        if not row.get('nand2PhysicalStage'):
            raise ValueError('Expected a folded 7T NAND2 sample and the recorded physical runtime')
        script='m02_7t_fold_inverter_measure.py' if target=='nand2-access-measure' else 'm02_7t_fold_inverter.py'
        flags=['--route'] if target=='nand2-access-route' else []
        return [sys.executable,str(TOOLS/script),str(design_file.parent),point,'--cell','NAND2',*flags]
    if target in ('inv-access-layout','inv-access-route') and row.get('nand2Prototype',{}).get('sampledRoute'):
        if runtime_source:
            raise ValueError('Derived inverter uses the sampled NAND layout')
        return [sys.executable,str(TOOLS/'m02_interdigit_inverter_layout.py'),str(design_file.parent),'--point',point,
                *(['--route'] if target=='inv-access-route' else [])]
    if target in ('inv-access-layout','inv-access-route'):
        if row.get('inverterPhysicalStage')!='inv-access-layout' or runtime_source:
            raise ValueError('Expected a folded 7T point with a missing access layout and the recorded physical runtime')
        return [sys.executable,str(TOOLS/'m02_7t_fold_inverter.py'),str(design_file.parent),point]+(['--route'] if target=='inv-access-route' else [])
    if target=='buf-native-route':
        v=row['variables']
        if runtime_source or v['cell_height_tracks'] not in (7,9) or v['tx_arrangement']!='interdigit':
            raise ValueError('Native buffer replay requires a 7T or 9T interdigit geometry')
        return [sys.executable,str(TOOLS/'m02_interdigit_buffer_route.py'),str(design_file.parent),
                'placement','--separate-rows','--height',str(v['cell_height_tracks'])]
    if target in ('nand2-placement','nand2-native-route','nand2-route-readback'):
        if target not in row.get('nand2Prototype',{}).get('stages',[]):
            raise ValueError('No interdigit NAND2 prototype for this geometry and stage')
        height=row['variables']['cell_height_tracks']
        archive=design_file.parent/'interdigit-nand-placement-v1'
        placement=archive/f'h{height}'
        if target=='nand2-placement':
            return [sys.executable,str(TOOLS/'m02_interdigit_nand_placement.py'),str(height),
                    str(placement),'--reuse-placement']
        if target=='nand2-route-readback':
            return [sys.executable,str(TOOLS/'m02_interdigit_route_readback.py'),str(placement),'--height',str(height)]
        attempt=next(archive/f'h{height}-stepped-route-{n}' for n in range(1,100000)
                     if not (archive/f'h{height}-stepped-route-{n}').exists())
        return [sys.executable,str(TOOLS/'m02_interdigit_nand_route.py'),str(placement),str(attempt),'--height',str(height)]
    if target in ('phase-zero-sequential-layouts','phase-zero-sequential-function'):
        v=row['variables']
        if tuple(v[k] for k in ('cell_height_tracks','tx_arrangement','pin_access_count','pin_offset_phase'))!=(9,'fold',2,0):
            raise ValueError('No phase-zero dual-contact layout plan for these variables')
        dual=design_file.parent/'m02-dual-sequential-v1'
        if target=='phase-zero-sequential-function':
            return [sys.executable,str(dual/'check-function.py'),point,'--phase','0']
        return [sys.executable,str(dual/'phase-zero-layouts.py'),point]
    if kind=='baseline' and target in ('latch-timing','latch-leakage','latch-constraints','latch-charge-acquire'):
        if runtime_source:
            raise ValueError('This measurement stage uses the runtime recorded for the sampled point')
        directory=Path(row['directory'])
        handoff=directory/'measurement.json'
        if not handoff.is_file():
            raise ValueError(f'{point} requires a prepared measurement before {target}')
        measurement=read(handoff)
        if (measurement['design']!=ref(design_file) or measurement['point']!=point
                or measurement['variables']!=row['variables']):
            raise ValueError('Latch measurement belongs to a different design point')
        return [sys.executable,str(TOOLS/'m02_sample_latch.py'),str(directory),'--stage',
                'capacitance' if target=='latch-charge-acquire' else target.split('-')[1]]
    if kind=='routed' and target=='latch-constraints':
        folder = Path(row['directory'])
        inputs = folder/'latch-leakage/prepared.json'
        if inputs.is_file():
            return [sys.executable,str(TOOLS/'m02_sample_routed_latch_constraints.py'),point,
                    str(folder/'dff-publications.json'),str(inputs),str(folder/'latch-constraints')]
        return [sys.executable,str(TOOLS/'m02_sample_routed_sequential.py'),point,
                str(folder),'--latch-through','constraints']
    if kind=='routed' and target=='latch-charge-acquire':
        folder=Path(row['directory'])
        return [sys.executable,str(TOOLS/'m02_sample_latch_charge_acquisition.py'),
                point,str(folder/'dff-publications.json'),str(folder/'latch-charge')]
    if target=='latch-publish':
        command(design_file,point,row,'sequential-function',None)
        argv=[sys.executable,str(design_file.parent/'m02-48-cell-access/publish-windowed-latch.py'),'--dual-point',point]
        if runtime_source:
            argv.extend(['--runtime-source',str(runtime_source)])
        return argv
    if target in ('latch-timing','latch-leakage','latch-charge','latch-charge-acquire','latch-constraints'):
        command(design_file,point,row,'sequential-function',None)
        dual=design_file.parent/'m02-dual-sequential-v1'
        publication=dual/'function'/point/'research_hierarchical_latch/receipt.json'
        out=dual/'measurements'/point/'LATCH_N'
        if target=='latch-charge-acquire':
            return [sys.executable,str(TOOLS/'m02_sample_latch_charge_acquisition.py'),
                    point,str(publication),str(out/'charge')]
        stage=target.split('-')[1]
        handoff={'leakage':'timing/timing-domain.json','charge':'leakage/timing-and-leakage.json',
                 'constraints':'leakage/prepared.json'}.get(stage)
        inputs=[str(out/handoff)] if handoff else []
        return [sys.executable,str(TOOLS/f'm02_sample_routed_latch_{stage}.py'),
                point,str(publication),*inputs,str(out/stage)]
    if target=='inv-publish':
        v=row['variables']
        if (v['cell_height_tracks'],v['tx_arrangement'],v['pin_access_count'],v['pin_offset_phase'])==(9,'fold',2,0):
            worker=design_file.parent/'m02-phase0-dual-inverter-v1/measure.py'
            if worker.is_file() and (worker.parent/'h48/sky130_inverter_w2_0/directed/receipt.json').is_file():
                return [sys.executable,str(worker),point,'--publish']
        if (v['cell_height_tracks']!=9 or v['tx_arrangement']!='fold'
                or (v['pin_access_count'],v['pin_offset_phase']) not in ((1,0),(1,1),(2,1))):
            raise ValueError('No matching native inverter access profile')
        return [sys.executable,str(TOOLS/'m02_sample_access_inverter.py'),str(design_file.parent),point]
    if target in ('sequential-function','reset-prepare','set-prepare','reset-measure','set-measure','reset-publish','set-publish'):
        v=row['variables']
        phase=v['pin_offset_phase']
        if (v['cell_height_tracks'],v['tx_arrangement'],v['pin_access_count'])!=(9,'fold',2) or phase not in (0,1):
            raise ValueError('No matching dual-access sequential layout for this point')
        dual=design_file.parent/'m02-dual-sequential-v1'
        if target=='sequential-function':
            return [sys.executable,str(dual/'check-function.py'),point]+(['--phase','0'] if phase==0 else [])
        kind,stage=target.split('-')
        function='DFF_'+kind.upper()
        if stage=='publish':
            return [sys.executable,str(design_file.parent/'m02-48-cell-access/publish-windowed-dff.py'),function,
                    str(dual/'platform'/point/function),'--measured',str(dual/'measurements'/point/function)]
        driver=design_file.parent/'m02-48-cell-access/characterize-routed-dff.py'
        return [sys.executable,str(driver),function,str(dual/'measurements'/point/function),
                '--point',point,'--function-dir',str(dual/'function'/point)]+(['--prepare-only'] if stage=='prepare' else [])
    if target in ('buf','buf-publish'):
        root=design_file.parent/'m02-dual-buf-v1'
        v=row['variables']
        phase=v['pin_offset_phase']
        cell=root/('attempt-1' if phase else 'phase0-attempt-1')/'research_buf_2inv_v1_w3_0_disp1'
        if ((v['cell_height_tracks'],v['tx_arrangement'],v['pin_access_count'])
                !=(9,'fold',2) or phase not in (0,1)):
            raise ValueError('No matching dual-access buffer for this point')
        if target=='buf-publish':
            return [sys.executable,str(root/'publish.py'),point]
        return [sys.executable,str(root/'measure.py'),str(cell),point]
    if target in ('tiehi','tielo','tiehi-publish','tielo-publish'):
        function=target.split('-')[0]
        root=design_file.parent/'m02-dual-ties-v1'
        v=row['variables']
        phase=v['pin_offset_phase']
        cell=root/('attempt-1' if phase else 'phase0-columns')/('research_'+function+'_inv_v1')
        if ((v['cell_height_tracks'],v['tx_arrangement'],v['pin_access_count'])!=(9,'fold',2) or phase not in (0,1)
                or not (root/'measure.py').is_file()):
            raise ValueError('No matching dual-access tie layout for this point')
        if target.endswith('-publish'):
            return [sys.executable,str(root/'publish.py'),function,point]
        return [sys.executable,str(root/'measure.py'),str(cell),point]
    if target in ('nand2','nand2-publish'):
        worker=design_file.parent/'m02-30-dual-nand-v1'/('publish.py' if target=='nand2-publish' else 'characterize.py')
        v=row['variables']
        geometry=(v['cell_height_tracks'],v['tx_arrangement'],v['pin_access_count'],v['pin_offset_phase'])
        if (geometry not in ((9,'fold',2,0),(9,'fold',2,1)) or not worker.is_file()
                or (geometry[-1]==0 and not (worker.parent/'phase0-original/repair3/windowed/routes/receipt.json').is_file())):
            raise ValueError('No routed dual-access NAND2 is available for this point')
        return [sys.executable,str(worker),point]
    if (kind=='dual-routed' or row.get('latchPhysicalStage') or row.get('variables',{}).get('tx_arrangement')=='interdigit') and target in ('prepare','library','floorplan','ibex'):
        stage=['--prepare-only'] if target=='prepare' else ['--through',target]
        options=['--runtime-source',str(runtime_source)] if runtime_source else []
        return [sys.executable,str(design_file.parent/drivers.name/'build-windowed-library.py'),
                '--dual-point',point,*stage,*options]
    if kind=='folded-7t-published':
        raise ValueError(f'{target} is unavailable for published folded 7T cells at {point}')
    if kind=='requires-physical-source':
        raise ValueError(point+' requires physical masters matching '+json.dumps(row['variables'],sort_keys=True))
    directory=Path(row['directory'])
    if kind=='baseline':
        options=['--prepare-only'] if target=='prepare' else ['--run-through',target]
        if runtime_source and target!='prepare':
            options.extend(['--runtime-source',str(runtime_source)])
        return [sys.executable,str(TOOLS/'m02_sample_dff_requests.py'),str(design_file),point,str(directory),*options]
    options=['--runtime-source',str(runtime_source)] if runtime_source else []
    archived = design_file.parent/drivers.name/'platform-latch-v1/publication.json'
    publication = directory/'platform-latch-v1/publication.json'
    resume_published = kind=='routed' and target in ('library','floorplan','ibex') and publication.is_file()
    if resume_published:
        archived = publication
    if not runtime_source and archived.is_file():
        pub=read(archived)
        config=load(pub['entry']['config'])
        inventory=config['charRuntime']['charInventory']
        record=Path(inventory['path']).with_name('runtime-source.json')
        if record.is_file() and read(record)['inventory']==inventory:
            options=['--runtime-source',str(record)]
    if resume_published:
        published = read(publication)
        workflow = load(published['workflow'])
        if (workflow['pointId']!=point or workflow['design']!=ref(design_file)
                or workflow['identity']['variables']!=row['variables']
                or workflow['catalog']!=published['catalog']
                or workflow['workflow']['status']!='awaiting-qualification'):
            raise ValueError('Stored routed latch publication differs from the requested experiment')
        # The builder rechecks the published artifacts and both DFF inputs before admitting the library.
        return [sys.executable,str(design_file.parent/drivers.name/'build-windowed-library.py'),
                '--sample',str(directory),'--through',target,*options]
    if kind=='published-routed':
        stage=['--prepare-only'] if target=='prepare' else ['--through',target]
        return [sys.executable,str(directory/'build-windowed-library.py'),*options,*stage]
    return [sys.executable,str(TOOLS/'m02_sample_routed_sequential.py'),point,str(directory),
            '--latch-through',target,*options]


def refresh_results(directory):
    # A routed stage can outlive an update to the evidence readers on disk.
    subprocess.run([sys.executable,str(Path(__file__).resolve()),str(directory),'--refresh-results'],check=True)


def rebuild_collection(directory, destination):
    design=create_design(41,[1,2,3])
    collect_campaign(design,directory,finalize_recoveries=True)
    pending=None
    try:
        with NamedTemporaryFile('w',dir=directory,delete=False) as tmp:
            pending=Path(tmp.name)
            json.dump(design,tmp,indent=2,allow_nan=False)
            tmp.write('\n')
            tmp.flush()
            os.fsync(tmp.fileno())
        if destination.exists():
            pending.chmod(destination.stat().st_mode & 0o777)
        pending.replace(destination)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
    return design['results']


def publish_results(directory):
    destination=directory/'admitted-pair-collection.json'
    with NamedTemporaryFile(dir=directory,prefix='.m02-refresh-request-',delete=False) as request:
        ticket=Path(request.name)
    try:
        with (directory/'collection.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if ticket.exists():
                # Only requests already waiting before this inventory can share its result.
                waiting=list(directory.glob('.m02-refresh-request-*'))
                results=rebuild_collection(directory,destination)
                for path in waiting:
                    path.unlink(missing_ok=True)
            else:
                results=read(destination)['results']
    finally:
        ticket.unlink(missing_ok=True)
    if (directory/'web-layouts-base.sha256').is_file():
        # River's existing ACG renderer environment contains gdstk and Pillow.
        renderer = Path.home()/'autocellgen-integration-validation/venv/bin/python'
        python = os.environ.get('M02_LAYOUT_PYTHON', str(renderer) if renderer.is_file() else sys.executable)
        subprocess.run([python, str(TOOLS/'m02_web_layout_entry.py'), '--refresh-from-collection',
                        str(destination)], check=True, stdout=sys.stderr)
    print(json.dumps(dict(collection=str(destination),constructed=results['constructedLibraryPoints'],
                          verifiedPairs=results['verifiedPairs'],expectedPairs=results['expectedPairs'])),flush=True)


@contextmanager
def collect_after_stage(directory, enabled):
    """Expose verified partial outputs even when the downstream worker fails."""
    enabled = enabled and os.environ.get('M02_PARENT_COLLECTS_RESULTS') != '1'
    try:
        yield
    except Exception:
        if enabled:
            try:
                refresh_results(directory)
            except Exception as error:
                print(f'Campaign results refresh failed: {error}', file=sys.stderr, flush=True)
        raise
    else:
        if enabled:
            refresh_results(directory)


def pin_retry_congestion(root, directory, handoff, sample):
    from m02_architecture_doe import recommends_full_capacity
    from m02_sampled_routing_recovery import (assigned_pairs, latest_recovery_attempt, prepare_locked,
        recovery_path, routing_entry, verified_log_lines)

    recovery = recovery_path(directory,4)
    branch = recovery/'research'
    if not (recovery/'prepared.json').is_file() or (branch/'global-route.json').is_file():
        return None
    stored, layout, pairs = assigned_pairs(root)
    if stored != handoff:
        raise ValueError('Pin-access retry belongs to another floorplan')
    pair, = [config for row,config in pairs if row==sample]
    plan = prepare_locked(handoff,layout,pair,directory,recovery,verify_only=True,threads=4)
    config = plan['branches']['research']
    state = latest_recovery_attempt(branch,'global-route',config)
    if not state or state['status']!='failed':
        return None
    progress = state['routingProgress']
    folder = branch/state['attempt']
    if not recommends_full_capacity(verified_log_lines(folder/'run.log',progress,config)):
        return None
    routing_entry(branch,folder,config,progress)
    return dict(error='GRT-0116',layerAdjustmentPercent=0,failedPinRetry=state['receipt'])


def existing_full_capacity_route(root, directory, handoff, sample):
    from m02_ibex_finish_from_floorplan import checked
    from m02_sampled_routing_recovery import assigned_pairs, detailed_route, finish_recovery, finished_route, prepare_locked, recovery_path

    candidates = []
    for incremental, sites in ((False,False),(True,False),(True,'global-source'),(True,'powered-buffers'),(True,'new-buffers')):
        for access in (None,2):
            folder = recovery_path(directory,4,True,incremental,sites,min_access_points=access)
            checkpoint = folder/'research/global-route.json'
            if not checkpoint.is_file():
                continue
            branch = checkpoint.parent
            stage = 2 if (branch/'finish.json').is_file() else int((branch/'detailed-route.json').is_file())
            candidates.append((stage,incremental,sites,folder,checkpoint,access))
    # Keep the existing policy order for ties. Authenticate the furthest receipt before selecting it.
    for stage,incremental,sites,folder,checkpoint,access in sorted(candidates,key=lambda entry:entry[0],reverse=True):
        stored,layout,pairs = assigned_pairs(root)
        if stored!=handoff:
            raise ValueError('Global route belongs to another floorplan')
        pair, = [config for row,config in pairs if row==sample]
        prepare_locked(handoff,layout,pair,directory,folder,verify_only=True,threads=4,
                       full_capacity=True,incremental_placement=incremental,free_sites=sites,**({"min_access_points":access} if access else {}))
        record = read(checkpoint)
        attempt = checked(record['log']).parent
        if (attempt.parent!=checkpoint.parent or finished_route(folder/'prepared.json','research',attempt,
                record['command'],record['timeoutSeconds'])!=record):
            raise ValueError('Research global route differs from its recovery checkpoint')
        if stage >= 1:
            detail = detailed_route(folder,'research',None,record,verify_only=True)
        if stage == 2:
            finish_recovery(folder,'research',None,record,detail,verify_only=True)
        flags = (['--incremental-placement'] if incremental else [])+(['--free-sites'] if sites else [])
        if sites in ('new-buffers','powered-buffers'):
            flags.append('--new-buffers')
        if sites=='powered-buffers':
            flags.append('--complete-supplies')
        if access:
            flags.extend(['--min-access-points',str(access)])
        return flags,ref(checkpoint)
    return [],None


def buffer_placement_timeout(root, directory, handoff, sample):
    from m02_sampled_routing_recovery import (
        assigned_pairs, latest_recovery_attempt, prepare_locked, recovery_path, routing_entry,
    )
    folder = recovery_path(directory,4,True)
    branch = folder/'research'
    attempts = [p for p in branch.glob('attempt-*') if p.name[8:].isdecimal()]
    if not attempts:
        return None
    latest = max(attempts,key=lambda p:int(p.name[8:]))
    if not (latest/'outcome.json').is_file():
        return None
    stored,layout,pairs = assigned_pairs(root)
    if stored!=handoff:
        raise ValueError('Placement timeout belongs to another floorplan')
    pair, = [config for row,config in pairs if row==sample]
    plan = prepare_locked(handoff,layout,pair,directory,folder,verify_only=True,threads=4,full_capacity=True)
    config = plan['branches']['research']
    state = latest_recovery_attempt(branch,'global-route',config)
    repair = state.get('designRepair',{})
    if (state['attempt']!=latest.name or state['status']!='timeout'
            or repair.get('stage')!='legalizing-repaired-design' or not repair.get('insertedBuffers')
            or not repair.get('legalization',{}).get('latest',{}).get('illegalCells')):
        return None
    routing_entry(branch,latest,config)
    return state['receipt']


def paired_routing_owner(directory, proc=Path('/proc')):
    """Identify the active owner of this seed's paired physical run."""
    root = directory/'sampled-row-placement'
    return routing_lock_owner(root/'finish.lock',proc) or routing_lock_owner(root/'paired-workers.lock',proc)


def routing_lock_owner(lock,proc=Path('/proc')):
    try:
        info = lock.stat()
        entries = (proc/'locks').read_text().splitlines()
    except FileNotFoundError:
        return None
    for line in entries:
        fields = line.split()
        if len(fields) < 8 or fields[1:4] != ['FLOCK', 'ADVISORY', 'WRITE']:
            continue
        major, minor, inode = fields[5].split(':')
        if (os.makedev(int(major,16),int(minor,16)),int(inode)) != (info.st_dev,info.st_ino):
            continue
        process = proc/fields[4]
        try:
            state = (process/'stat').read_text().rsplit(')',1)[1].split()
            if state[0] in ('Z','X','x'):
                continue
            for fd in (process/'fd').iterdir():
                try:
                    if fd.samefile(lock):
                        return dict(pid=int(fields[4]),startTicks=int(state[19]),lock=str(lock))
                except (FileNotFoundError, ProcessLookupError, PermissionError):
                    # Other descriptors may disappear while the lock remains held.
                    continue
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return None


def running_pair_scheduler(command, proc=Path('/proc'), *, timeout_flag='--timeout'):
    """Match the paired runner, point, seed and flow options against a live process."""
    # A new limit applies to the next launch. The current owner keeps its original limit.
    explicit = command[-2:-1] == [timeout_flag]
    requested = int(command[-1]) if explicit else 21600
    base = command[:-2] if explicit else command
    interpreter = Path(command[0]).resolve()
    for process in proc.glob('[0-9]*'):
        try:
            if (process/'exe').readlink()!=interpreter:
                continue
            args = os.fsdecode((process/'cmdline').read_bytes()).split(chr(0))
            if args[-1] != '':
                continue
            args = args[1:-1]
            if args[:1] == ['-u']:
                args = args[1:]
            if len(args) < len(base)-1 or args[2:len(base)-1] != base[3:]:
                continue
            # A manually started scheduler may use relative script and sample paths.
            if args[:2] != base[1:3]:
                if args[0].startswith('-') or not all(Path(value).is_absolute() for value in base[1:3]):
                    continue
                cwd = (process/'cwd').readlink()
                if [(cwd/value).resolve(strict=True) for value in args[:2]] != [
                        Path(value).resolve(strict=True) for value in base[1:3]]:
                    continue
            suffix = args[len(base)-1:]
            active_limit = 21600
            if suffix:
                if len(suffix)!=2 or suffix[0]!=timeout_flag or not suffix[1].isascii() or not suffix[1].isdigit():
                    continue
                active_limit = int(suffix[1])
                if active_limit < 1:
                    continue
            fields = (process/'stat').read_text().rsplit(')',1)[1].split()
            if fields[0] not in ('Z','X','x'):
                owner = dict(pid=int(process.name),startTicks=int(fields[19]))
                if active_limit != requested:
                    owner.update(activeTimeoutSeconds=active_limit, requestedTimeoutSeconds=requested)
                return owner
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return None


def active_recovery_workers(directory, handoff, seed, flags):
    from m02_sampled_routing_recovery import recovery_path
    sites = 'powered-buffers' if '--complete-supplies' in flags else 'new-buffers' if '--new-buffers' in flags else 'global-source' if '--free-sites' in flags else False
    settings = dict(threads=4, full_capacity='--full-capacity' in flags,
                    incremental_placement='--incremental-placement' in flags, free_sites=sites)
    if '--min-access-points' in flags:
        settings['min_access_points'] = int(flags[flags.index('--min-access-points')+1])
    folder = recovery_path(directory,**settings)
    manifest = folder/'prepared.json'
    if not manifest.exists():
        return {}
    return plan_recovery_workers(directory,handoff,seed,manifest,settings)


def plan_recovery_workers(directory,handoff,seed,manifest,settings):
    from m02_sampled_routing_recovery import latest_recovery_attempt, recovery_path, recovery_settings
    folder = manifest.parent
    plan = read(manifest)
    if (folder!=recovery_path(directory,**settings) or plan['point']!=handoff['point']
            or plan['seed']!=seed or recovery_settings(plan)!=settings
            or plan['researchStage']!=ref(directory/'research/cts.json')):
        raise ValueError('Live recovery plan differs from the assigned point or settings')
    workers = {}
    for side,config in plan['branches'].items():
        branch = folder/side
        if (branch/'shared-finish.json').exists():
            continue
        for stage in ('global-route','detailed-route','finish'):
            if not (branch/(stage+'.json')).exists():
                attempt = latest_recovery_attempt(branch,stage,config)
                if attempt and attempt['status']=='running':
                    workers[side] = attempt
                break
    return workers


def selected_dff_timing_sources(publications, selections):
    """Trace measured setup/hold values to the simulation input for each selected DFF."""
    from dff_producer_request import _normalized_netlist

    sources = {}
    for selection in selections:
        role = selection['requirementId'].upper()
        if role not in ('DFF_RESET', 'DFF_SET') or role not in publications:
            continue
        publication = load(publications[role])
        if 'producerManifest' not in publication:
            continue
        manifest = load(publication['producerManifest'])
        request = load(manifest['inputRequest'])
        if request.get('timingSource') != 'measured-on-source':
            continue
        timing = load(request['timingEvidence'])
        source = checked_artifact(request['netlist'])
        simulated = checked_artifact(timing['simulationNetlist'])
        extracted = checked_artifact(request['extractedNetlist'])
        if (manifest['function'] != role or selection['masterName'] != manifest['master']
                or manifest['outputs']['liberty']['sha256'] != selection['liberty']['sha256']
                or manifest['measurementSources']['timingEvidence'] != request['timingEvidence']
                or timing['sourceNetlistSha256'] != request['netlist']['sha256']):
            raise ValueError('Selected DFF differs from its timing measurement: ' + role)
        with TemporaryDirectory() as folder:
            normalized = _normalized_netlist(source, Path(folder)/'cell.sp')
            if normalized.read_bytes() != simulated.read_bytes():
                raise ValueError('DFF simulation netlist differs from normalized timing source: ' + role)
        trials = timing['trials']
        if not trials or [trial['trial'] for trial in trials] != list(range(len(trials))):
            raise ValueError('Incomplete DFF trial sequence: ' + role)
        for index, trial in enumerate(trials):
            deck = simulated.parent/f'trial-{index}.cir'
            if (ref(deck)['sha256'] != trial['deckSha256']
                    or f'.include "{simulated}"' not in deck.read_text().splitlines()):
                raise ValueError('DFF trial did not use the verified timing circuit: ' + role)
        sources[role] = dict(timingEvidence=request['timingEvidence'], source=ref(source),
                             extracted=ref(extracted), simulation=timing['simulationNetlist'],
                             measuredOnExtractedNetlist=request['netlist']['sha256']==request['extractedNetlist']['sha256'],
                             verifiedTrialDecks=len(timing['trials']), constraints=sorted(timing['searches']))
    return sources


def admitted_floorplans(directory, row, point, *, roots=None):
    if not row['directory']:
        return []
    source = Path(row['directory']).resolve()
    paths = []
    if roots is None:
        roots = collected_campaign_roots(directory)
    for root in roots:
        handoff = root/'sampled-ibex-floorplan.json'
        if (source in (root,root.parent) and handoff.is_file()
                and (root/'sampled-ibex-requests.json').is_file() and read(handoff)['point']==point):
            from m02_placement_stream import sampled_frame_required
            if row.get('workflow') == 'folded-7t-published' or sampled_frame_required(row.get('variables', {})):
                inputs = load(read(handoff)['inputs'])
                placement = Path(inputs['receipt']['path']).parent/'placement-stream/receipt.json'
                if not placement.is_file():
                    continue
                stream = read(placement)['stream']
                if inputs['views']['commonGds'] != stream or inputs['resolved']['GDS_FILES'] != [stream['path']]:
                    continue
            paths.append(handoff)
    return paths


def floorplan_resume_command(root, handoff, sample, stage_timeout=None):
    from m02_architecture_doe import research_attempt
    seed = sample['seed']
    directory = pair_directory(root,handoff)/f'seed-{seed}'
    argv = [sys.executable,str(TOOLS/'m02_sampled_ibex_pairs.py'),str(root),'--seed',str(seed)]
    if stage_timeout is not None:
        if type(stage_timeout) is not int or stage_timeout < 1:
            raise ValueError('Expected a positive native stage timeout')
        argv.extend(['--stage-timeout',str(stage_timeout)])
    from m02_replay_paired_detail_place import finished_sampled_comparison
    finished = finished_sampled_comparison(root,handoff,seed)
    if finished:
        return dict(state='verified',stage='paired-row-finish',**finished)
    archive = directory/'sampled-row-placement'/'comparison.json'
    if archive.is_file():
        return dict(state='awaiting-collection',stage='paired-row-finish',native=ref(archive))
    # A manually selected policy may already be routing either side of this seed.
    # Look before choosing a retry policy from the older research checkpoints.
    from m02_sampled_routing_recovery import recovery_settings
    for plan in sorted(directory.glob('routing-via-in-pin-met2*/prepared.json')):
        if not any(routing_lock_owner(plan.parent/side/'finish.lock') for side in ('official','research')):
            continue
        workers = plan_recovery_workers(directory,handoff,seed,plan,recovery_settings(read(plan)))
        if workers:
            return dict(state='running',stage='paired-routing-recovery',workers=workers,plan=ref(plan))
    owner = running_pair_scheduler(argv,timeout_flag='--stage-timeout')
    control = ((directory/'official-reuse.json').is_file() or (directory/'official-readback.json').is_file()
               or any(directory.glob('official-attempt-*/official-readback.json')))
    if not (directory/'research/physical-result.json').is_file() and (
            control or (directory/'research/pair-settings.json').is_file()):
        attempt = research_attempt(directory/'research',handoff,load(handoff['library']),sample['point'],seed)
        if attempt.get('state')=='running':
            return attempt
        if owner:
            return dict(state='running',stage='paired-ibex',scheduler=owner,researchAttempt=attempt)
        if control and attempt.get('stage')=='place' and attempt.get('state')=='failed' and 'check' not in attempt:
            failure=load(attempt['receipt'])
            limit=failure.get('timeoutSeconds')
            passes=attempt.get('placementProgress',{}).get('placementPasses',[])
            if (type(limit) is int and limit>0 and failure.get('timeoutKind')=='total'
                    and failure.get('reason')==str(subprocess.TimeoutExpired(failure['command'],limit))
                    and passes and any(p.get('last') for p in passes)):
                command=[sys.executable,str(Path(__file__).resolve()),str(Path(handoff['design']['path']).parent),
                         '--point',sample['point']['pointId'],'--through','ibex','--seed',str(seed),
                         '--paired-row-through','finish','--resume-floorplan',
                         str((root/'sampled-ibex-floorplan.json').resolve()),'--execute']
                if stage_timeout is not None:
                    command.extend(['--routing-stage-timeout',str(stage_timeout)])
                scheduler=paired_routing_owner(directory) or running_pair_scheduler(command,timeout_flag='--routing-stage-timeout')
                from m02_replay_paired_detail_place import sampled_routing_progress
                progress = sampled_routing_progress(directory,handoff,seed)
                if scheduler:
                    return dict(state='running',stage='paired-row-recovery',scheduler=scheduler,
                                progress=progress)
                plan = dict(command=command,recovery=dict(reason='native-placement-timeout',
                            stage='paired-row-placement'),failure=attempt['receipt'])
                if progress:
                    plan['progress'] = progress
                    resumes = {side: dict(failedStage=data['stage'], fromStage=data['resumeCheckpoint']['stage'],
                                          checkpoint=data['resumeCheckpoint']['receipt'])
                               for side, data in progress['branches'].items() if data.get('resumeCheckpoint')}
                    if resumes:
                        plan['recovery'].update(reason='paired-routing-retry', branches=resumes)
                return plan
        recovery = (attempt.get('capacityRecovery') or attempt.get('pinAccessRecovery')) if control else None
        if recovery:
            if 'pinAccessRecovery' in attempt:
                recovery = pin_retry_congestion(root,directory,handoff,sample) or recovery
            flags = []
            if recovery.get('error')=='GRT-0116' or recovery.get('reason')=='global-congestion-timeout':
                extra, checkpoint = existing_full_capacity_route(root,directory,handoff,sample)
                flags = ['--full-capacity',*extra]
                if checkpoint:
                    recovery = dict(recovery,researchGlobalRoute=checkpoint)
                else:
                    timeout_receipt = buffer_placement_timeout(root,directory,handoff,sample)
                    if timeout_receipt:
                        flags.extend(['--incremental-placement','--free-sites','--new-buffers'])
                        from m02_sampled_routing_recovery import recovery_path
                        legacy = recovery_path(directory,4,True,True,'new-buffers')
                        if not (legacy/'prepared.json').is_file():
                            flags.append('--complete-supplies')
                        recovery = dict(recovery,bufferPlacementTimeout=timeout_receipt)
            command = [sys.executable,str(TOOLS/'m02_sampled_routing_recovery.py'),str(root),
                       '--seed',str(seed),'--threads','4',*flags,'--run','both','--through','finish']
            if stage_timeout is not None:
                command.extend(['--timeout',str(stage_timeout)])
            scheduler = running_pair_scheduler(command)
            workers = active_recovery_workers(directory,handoff,seed,flags)
            if scheduler or workers:
                active = dict(state='running',stage='paired-routing-recovery',workers=workers,
                              recovery=recovery,failure=attempt['receipt'])
                if scheduler:
                    active['scheduler'] = scheduler
                return active
            return dict(command=command,recovery=recovery,failure=attempt['receipt'])
        if attempt.get('lastVerifiedCheckpoint'):
            return dict(command=argv, researchAttempt=attempt)
    if owner:
        return dict(state='running',stage='paired-ibex',scheduler=owner)
    return dict(command=argv)


def needs_floorplan_collection(directory, point, seed, operation):
    if operation.get('state') == 'running':
        return False
    if operation.get('state') != 'verified':
        return True
    collection = directory/'admitted-pair-collection.json'
    if not collection.is_file():
        return True
    pairs = read(collection)['results']['pairs']
    for row in pairs:
        if row['pointId'] == point and row['seed'] == seed and row['status'] == 'verified':
            # The baseline can take precedence over an equally valid paired-row result.
            return operation['comparison'] not in (row['comparison'],row.get('pairedRowRouting',{}).get('comparison'))
    return True


def execute_floorplan(root, handoff, sample, stage_timeout, operation):
    if operation.get('state') in ('running','verified'):
        return
    if operation.get('state') == 'awaiting-collection':
        from m02_replay_paired_detail_place import finished_sampled_comparison
        if not finished_sampled_comparison(root,handoff,sample['seed'],publish=True):
            raise ValueError('Native comparison disappeared before collection')
        return
    if 'recovery' in operation:
        # The enclosing campaign stage collects on success and on failure.
        env = dict(os.environ,M02_PARENT_COLLECTS_RESULTS='1')
        try:
            subprocess.run(operation['command'], check=True,env=env)
        except subprocess.CalledProcessError:
            if '--full-capacity' in operation['command'] and '--incremental-placement' not in operation['command']:
                following = floorplan_resume_command(root,handoff,sample,stage_timeout)
                if following.get('recovery',{}).get('bufferPlacementTimeout'):
                    execute_floorplan(root,handoff,sample,stage_timeout,following)
                    return
            if operation['recovery'].get('reason')!='pin-access-timeout':
                raise
            next_operation = floorplan_resume_command(root,handoff,sample,stage_timeout)
            if next_operation.get('state')=='running':
                return
            if not next_operation.get('recovery',{}).get('failedPinRetry'):
                raise
            execute_floorplan(root,handoff,sample,stage_timeout,next_operation)
        return
    branch = pair_directory(root,handoff)/f"seed-{sample['seed']}"/'research'
    prior_failures = {path.resolve() for stage in ('place','grt') for path in branch.glob(stage+'-[0-9]*.json')}
    try:
        subprocess.run(operation['command'], check=True)
    except subprocess.CalledProcessError:
        recovery = floorplan_resume_command(root, handoff, sample, stage_timeout)
        if 'recovery' not in recovery or Path(recovery['failure']['path']).resolve() in prior_failures:
            raise
        print(json.dumps(dict(point=handoff['point'],seed=sample['seed'],**recovery)),flush=True)
        execute_floorplan(root,handoff,sample,stage_timeout,recovery)


def verify_routing_sample_root(source, sample_root):
    if source is None:
        raise ValueError('Routing plan is outside the selected sample')
    allowed = (source, *(source/name for name in ('library-latch-archived-v1', 'library-latch-v1',
                                                   'library-inv-solver-60s', 'library-interdigit-archived-pex')))
    current = sample_root
    while current not in allowed:
        if source not in current.parents or not (current/'selected-load-grid.json').is_file():
            raise ValueError('Routing plan is outside the selected sample')
        # Early load-only exports predate the explicit source binding.
        parent = next((p for p in current.parents if (p/'sampled-library.json').is_file()), None)
        if parent is None:
            raise ValueError('Buffer grid has no baseline library')
        binding = current/'buffer-grid-source.json'
        if binding.is_file() and read(binding) != ref(parent/'sampled-library.json'):
            raise ValueError('Buffer grid source differs from its campaign parent')
        from m02_buffer_load_handoff import check_selection, verify_recorded_grid
        verify_recorded_grid(current, check_selection(parent, current, existing_only=True))
        current = parent


def collected_route_plan(directory, point, seed):
    from m02_architecture_doe import pending_detail_routes

    collection = directory/'admitted-pair-collection.json'
    if not collection.is_file():
        raise ValueError('No routing collection available; supply the prepared plan or refresh results')
    rows = [row for row in read(collection)['results']['pairs']
            if row['pointId'] == point and row['seed'] == seed]
    candidates = pending_detail_routes(rows)
    if not candidates:
        raise ValueError(f'No interrupted detailed route recorded for {point} seed {seed}')
    if len(candidates) > 1:
        paths = ', '.join(item['plan']['path'] for item in candidates)
        raise ValueError(f'Multiple routing policies match; provide --resume-routing with one of: {paths}')
    return checked_artifact(candidates[0]['plan'])


def resume_routing(design_file, point, row, seed, path, execute, preview_side=None, stage_timeout=21600, reset_d_view=False, regenerate_guides=False, detail_guides=False, view_detail=False, finish_guides=False, marker_attempt=None, marker_net=None, snapshot_side=None, restart_snapshot=None, receiver_trial=None, finish_receiver=None):
    from m02_sampled_ibex_pairs import assigned_pairs
    from m02_sampled_routing_recovery import recovery_path, recovery_readback, recovery_settings, run_branches

    plan_path = path.resolve(strict=True)
    recovery = plan_path.parent
    sample_root = recovery.parent.parent.parent
    source = Path(row['directory']).resolve() if row['directory'] else None
    verify_routing_sample_root(source, sample_root)
    plan = read(plan_path)
    if plan['point'] != point or plan['seed'] != seed:
        raise ValueError('Routing plan belongs to another point or seed')
    settings = recovery_settings(plan)
    directory = pair_directory(sample_root)/f'seed-{seed}'
    if plan_path != recovery_path(directory, **settings)/'prepared.json':
        raise ValueError('Routing plan path differs from its settings')
    handoff, _, pairs = assigned_pairs(sample_root)
    sample, = [r for r, _ in pairs if r['seed']==seed]
    if (handoff['design'] != ref(design_file) or handoff['point'] != point
            or handoff['variables'] != row['variables']):
        raise ValueError('Routing checkpoint differs from the campaign input')
    if snapshot_side:
        from m02_sampled_routing_recovery import capture_detail_snapshots
        options = dict(restart=restart_snapshot) if restart_snapshot else {}
        if receiver_trial:
            options.update(receiver=receiver_trial)
        from m02_sampled_routing_recovery import finish_receiver_capture
        if finish_receiver:
            result = finish_receiver_capture(plan_path,receiver_trial,finish_receiver,execute,stage_timeout)
        else:
            result = capture_detail_snapshots(recovery,snapshot_side,execute,stage_timeout,**options)
            if receiver_trial and execute and result.get('finalRouteInspection',{}).get('clean'):
                capture_file = Path(result['inputs']['path']).with_name('capture.json')
                result = finish_receiver_capture(plan_path,receiver_trial,capture_file,True,stage_timeout)
            elif execute and result.get('finalRouteInspection',{}).get('clean'):
                from m02_sampled_routing_recovery import detailed_route, finish_recovery
                capture_file = Path(result['inputs']['path']).with_name('capture.json')
                route = read(recovery/snapshot_side/'global-route.json')
                detail = detailed_route(recovery,snapshot_side,stage_timeout,route,snapshot=capture_file)
                with collect_after_stage(design_file.parent,True):
                    finish = finish_recovery(recovery,snapshot_side,stage_timeout,route,detail)
                    state = recovery_readback(sample_root,load(sample['design']),sample['point'],seed,
                                              handoff['library'],publish=True,**settings)
                result = dict(finish=finish,**state)
        print(json.dumps(result,indent=2),flush=True)
        return
    if marker_attempt is not None:
        from m02_route_marker_connections import connections
        attempt = marker_attempt.resolve(strict=True)
        if (attempt.parent.parent!=recovery or attempt.parent.name not in plan['branches']
                or not re.fullmatch(r'detail-attempt-[1-9][0-9]*',attempt.name)):
            raise ValueError('Marker attempt belongs to another routing plan')
        print(json.dumps(connections(attempt,marker_net),indent=2),flush=True)
        return
    if reset_d_view:
        from m02_dff_route_checkpoint import checkpoint
        result = checkpoint(plan_path,execute,include_met2=reset_d_view=='met23')
        if regenerate_guides:
            from m02_regenerate_d_guides import detail_from_guides, regenerate
            result = regenerate(plan_path,reset_d_view,result,execute,stage_timeout)
            if detail_guides:
                result = detail_from_guides(plan_path,result,execute,stage_timeout)
                if view_detail and 'connectivity' in result and 'database' in result:
                    from m02_global_route_preview import export_preview
                    detail_file = Path(result['globalRoute']['path']).parent/'detailed-route.json'
                    detail = result
                    result = export_preview(plan,'research',detail_file,detail,'detailed-route',execute)
                    if finish_guides and 'layout' in result:
                        from m02_regenerate_d_guides import finish_from_preview
                        result = finish_from_preview(plan_path,reset_d_view,result,detail,execute,stage_timeout)
        print(json.dumps(result,indent=2),flush=True)
        return
    if preview_side:
        from m02_global_route_preview import preview
        print(json.dumps(preview(plan_path,preview_side,execute),indent=2),flush=True)
        return
    state = recovery_readback(sample_root, load(sample['design']), sample['point'], seed,
                              handoff['library'], publish=execute, **settings)
    if state['plan'] != ref(plan_path) or read(plan_path) != plan:
        raise ValueError('Routing plan changed during verification')
    if not execute:
        from m02_global_route_preview import preview
        for side,branch in state['branches'].items():
            checkpoint = recovery/side/'global-route-preview/preview.json'
            if branch['verifiedThrough'] in ('global-route','detailed-route') and checkpoint.is_file():
                verified = preview(plan_path,side,False)
                branch['layoutPreview'] = dict(checkpoint=verified['checkpoint'], receipt=ref(checkpoint),
                                               gds=verified['gds'], layout=verified['layout'])
    for branch in state['branches'].values():
        attempt = branch.get('latestAttempt', {})
        timing = attempt.get('detailIterationTiming')
        if timing and branch.get('nextPinAccess', {}).get('mode') == 'resume':
            branch['detailReplayBudget'] = dict(
                previousIterationSeconds=timing['observedSeconds'], requestedStageSeconds=stage_timeout,
                shorterThanPriorIterationWork=stage_timeout < timing['observedSeconds'])
    pending = [side for side, branch in state['branches'].items() if branch['verifiedThrough']!='finish']
    stages = ('prepared', 'global-route', 'detailed-route', 'finish')
    remaining = {side: list(stages[stages.index(branch['verifiedThrough']) + 1:])
                 for side, branch in state['branches'].items()}
    resume = [sys.executable, str(Path(__file__).resolve()), str(design_file.parent.resolve()),
              '--point', point, '--through', 'ibex', '--seed', str(seed),
              '--resume-routing', str(plan_path), '--routing-stage-timeout', str(stage_timeout), '--execute']
    print(json.dumps(dict(point=point, seed=seed, stageTimeoutSeconds=stage_timeout,
                          remainingStages=remaining, resumeCommand=resume if pending else None,
                          **state), indent=2), flush=True)
    if execute and pending:
        selected = pending[0] if len(pending)==1 else 'both'
        run_branches(sample_root,recovery,plan,selected,'finish',stage_timeout)


def pending_latch_constraint_arcs(receipt):
    from m02_7t_latch_constraint import KITS, constraint_attempt
    from m02_ibex_finish_from_floorplan import checked

    acquisition = read(receipt)
    folder = receipt.parent.parent
    if acquisition['point'] != folder.name or acquisition['inputs'] != ref(folder/'extracted-latch.json'):
        return sorted(KITS)
    pending = set(acquisition['failedArcs'])
    for arc in KITS:
        record = acquisition['records'].get(arc)
        expected = constraint_attempt(receipt.parent,arc)/'result.json'
        if record is None or not expected.is_file() or Path(record['path']) != expected.resolve():
            pending.add(arc)
        else:
            if read(checked(record))['arc'] != arc:
                pending.add(arc)
    return sorted(pending)


def last_charge_failure(folder,plan,update):
    from m02_ibex_finish_from_floorplan import checked
    index,method = update.get('eventIndex'),update.get('method')
    if type(index) is not int or index<0 or method not in ('direct','independent'):
        return None
    prefix = f'event-{index:02d}-{method}-'
    statuses = [path for path in folder.glob(prefix+'*/ngspice.status.json')
                if path.parent.name[len(prefix):].isdecimal()]
    for status in sorted(statuses,key=lambda p:int(p.parent.name[len(prefix):]),reverse=True):
        record = read(status)
        if record['exitCode']==0 or not record.get('processGroupAbsent'):
            continue
        event = list(plan['events'])[index]
        deck = plan['events'][event][method]['deck']
        bench = status.parent/'bench.cir'
        simulator, = [item for item in plan['bindings'] if Path(item['path']).name=='ngspice']
        if (event!=update['event'] or deck!=update['deck'] or checked(deck)!=folder/f'event-{index:02d}-{method}.cir'
                or ref(bench)['sha256']!=deck['sha256']
                or record['argv']!=[str(checked(simulator)),'-b',str(bench)]
                or checked(record['log'])!=status.parent/'ngspice.log'):
            raise ValueError('Failed charge attempt differs from the active measurement')
        return dict(receipt=ref(status),log=record['log'],exitCode=record['exitCode'],
                    elapsedSeconds=record['elapsedSeconds'],timedOutOrMemoryGuard=record['timedOutOrMemoryGuard'])


def folded_charge_acquisition_complete(folder):
    charge = folder/'charge'
    progress = charge/'acquisition-progress.json'
    receipt = charge/'acquisition-readback.json'
    plan = charge/'prepared.json'
    inputs = [folder/'functional.json', folder/'extracted-latch.json']
    if not all(path.is_file() for path in (progress, receipt, plan, *inputs)):
        return False
    state = read(progress)
    if state.get('stage') != 'acquired' or state.get('readback') != ref(receipt):
        return False
    acquisition = read(receipt)
    prepared = read(plan)
    return (state.get('point') == acquisition.get('point') == prepared.get('point') == folder.name
            and state.get('plan') == acquisition.get('plan') == ref(plan)
            and all(ref(path) in prepared.get('bindings', []) for path in inputs))


def pending_latch_measurements(folder):
    pending = {}
    for receipt,stage in (('timing/timing-domain.json','latch-access-timing'),
                          ('leakage/receipt.json','latch-access-leakage'),
                          ('charge/acquisition-readback.json','latch-charge-acquire'),
                          ('constraints/acquisition.json','latch-constraints')):
        path=folder/receipt
        if (not path.is_file()
                or (stage=='latch-charge-acquire' and not folded_charge_acquisition_complete(folder))
                or (stage=='latch-constraints' and pending_latch_constraint_arcs(path))):
            pending[stage] = receipt
    return pending


def sampled_latch_functions(point, row, contact=False):
    parent=row.get('interdigitInverter',{}).get('route')
    if not parent:
        return []
    root=checked_artifact(parent).parent/'latch-layout'
    suffix=f'gds-export-*/pv-*/electrical/{point}/'
    suffix += f'contact-access/pad-pv-*/electrical/{point}/contact-route.json' if contact else 'functional.json'
    return sorted(path.with_name('functional.json') for layout in ('attempt-*','attempt-*/verified-feedback-*')
                  for path in root.glob(f'{layout}/{suffix}'))


def sampled_latch_physical_ready(design, point, row):
    """A qualified shared layout can start a point's own electrical measurement."""
    parent = row.get('interdigitInverter', {}).get('route')
    if not parent:
        return False
    root = checked_artifact(parent).parent
    path = root/'latch-source'/point/'schematic-latch.json'
    if not path.is_file():
        return False
    source = read(path)
    if (source['point'] != point or source['variables'] != row['variables']
            or source['design'] != ref(design) or source['parentRoutes']['inv'] != parent):
        raise ValueError('Latch source differs from the selected sample')
    checked_artifact(source['reference'])
    for layout in ('attempt-*', 'attempt-*/verified-feedback-*'):
        for pv in (root/'latch-layout').glob(layout+'/gds-export-*/pv-*/physical.json'):
            physical = read(pv)
            if (physical.get('physicalPass') is not True or physical.get('lvsPass') is not True
                    or physical['returnCode'] != 0 or physical['markersByRule']
                    or physical['source']['sha256'] != source['reference']['sha256']):
                continue
            route = read(pv.parents[2]/'detailed-route.json')
            if route['parentRoutes'] != source['parentRoutes'] or route['sourceSha256'] != source['reference']['sha256']:
                continue
            if load(physical['route'])['gds'] != physical['gds']:
                raise ValueError('Latch physical verification and routed GDS differ')
            checked_artifact(physical['gds'])
            return True
    return False


def contact_latch_functions(point, row):
    return sampled_latch_functions(point, row, contact=True)


def contact_latch_measurement_stages(folder):
    return ['latch-contact-'+stage.removeprefix('latch-').removeprefix('access-')
            for stage in pending_latch_measurements(folder)]


def contact_latch_progress(point, publication):
    from m02_7t_fold_inverter_measure import latch_leakage_readback
    from m02_sample_routed_latch_timing import read_waveform_progress
    from m02_sample_latch_charge_acquisition import read_progress
    from sequential_latch_promotion_v1 import leakage_value
    from m02_7t_latch_leakage_crosscheck import STATES

    folder=publication.parent
    sample,_,_=selected(point,publication)
    contact=read(folder/'contact-route.json')
    if contact['publication']!=ref(publication) or load(contact['access'])['route']!=sample['route']:
        raise ValueError('Latch progress belongs to another contact layout')
    progress=dict(functional=ref(publication),route=sample['route'],gds=sample['gds'])
    timing=read_waveform_progress(point,publication,folder/'timing')
    progress['timing']=dict(verified=len(timing['captures']),expected=timing['expectedCaptures'])
    watts={}
    from m02_latch_settling_retry import active_measurements
    measurements=active_measurements(folder)
    for state in STATES:
        comparison=measurements/(state+'-comparison.json')
        if not comparison.is_file():
            continue
        report=read(comparison)
        inputs=report['inputs']
        if (load(inputs['extraction'])['source']!=ref(folder/'extracted-latch.json')
                or load(inputs['function'])['functional']!=ref(publication)
                or inputs!=read(measurements/'inputs.json')
                or report['model']!=ref(measurements/'model.sp')
                or (measurements/'model.sp').read_text()!='.lib "'+sample['model']['path']+'" tt\n'):
            raise ValueError('Leakage state belongs to another latch')
        pair=dict(report=ref(comparison))
        for method,key in [('direct','direct'),('libcharx','independent')]:
            pair[key]=read(measurements/f'{state}-{method}-40-verified.json')['case']
        watts[state]=leakage_value(pair,state)
    progress['leakage']=dict(verifiedStatesWatts=watts,expectedStates=len(STATES))
    if (folder/'leakage/receipt.json').is_file():
        if latch_leakage_readback(folder)!=read(folder/'leakage/receipt.json'):
            raise ValueError('Leakage receipt differs from measured latch')
    if (folder/'charge/prepared.json').is_file():
        events=read_progress(point,publication,folder/'charge')['events']
        progress['charge']=dict(verifiedCaptures=sum(len(event['measurements']) for event in events.values()),
                                expectedCaptures=len(events)*2,passedPairs=sum(event['status']=='passed' for event in events.values()))
    if (folder/'constraints').is_dir():
        args=[sys.executable,TOOLS/'m02_sample_routed_latch_constraints.py',point,publication,
              folder/'extracted-latch.json',folder/'constraints','--read-progress']
        result=json.loads(subprocess.check_output(args,text=True))
        progress['constraints']={k:result[k] for k in ('pendingArcs','failedArcs','verifiedPrefixes','verifiedResults')}
    progress['pendingStages']=contact_latch_measurement_stages(folder)
    if not progress['pendingStages']:
        assembly=folded_assembly_progress(folder)
        progress['assembly']=assembly
        progress['pendingStages']=['latch-contact-publish' if assembly['status']=='awaiting-publication' else 'latch-contact-assemble']
    return progress


def folded_assembly_progress(folder):
    lock = folder/'assembly.lock'
    if lock.exists():
        with lock.open('rb') as handle:
            try:
                fcntl.flock(handle,fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return dict(status='assembling')
    target = folder/'assembly.json'
    if not target.is_file():
        return dict(status='awaiting-assembly')
    binding = ref(target)
    assembly = load(binding)
    inputs = assembly['inputs']
    function, _, _ = selected(folder.name,folder/'functional.json')
    domain = read(folder/'charge/charge-domain.json')
    if (assembly['point'] != folder.name or domain['point'] != folder.name
            or inputs['cellName'] != function['master'] or inputs['timing'] != ref(folder/'timing/timing-domain.json')
            or inputs['capacitanceRequest'] != domain['capacitanceRequest']
            or inputs['capacitanceResult'] != domain['capacitanceResult']):
        raise ValueError('Latch assembly belongs to another point or measurement')
    missing = assembly['result']['missing']
    if missing or assembly['failedArcs']:
        return dict(status='incomplete-assembly',receipt=binding,missing=missing,failedArcs=assembly['failedArcs'])
    manifest = load(assembly['producerManifest'])
    if (load(manifest['inputRequest']) != inputs or inputs['gds'] != function['gds']
            or inputs['extractedNetlist'] != function['input'] or load(manifest['outputs']['result']) != assembly['result']
            or manifest['pathComparison']['comparison'] != assembly['pairedLiberty']):
        raise ValueError('Latch producer differs from completed assembly')
    return dict(status='awaiting-publication',receipt=binding,producer=assembly['producerManifest'])


def cell_publication_plan(design_file, point, row, charge_timeout=(), runtime_source=None):
    published = row.get('publishedCells', {})
    commands = {}
    reused = []
    unavailable = []
    for cell in ('INV','NAND2','BUF','TIEHI','TIELO','DFF_RESET','DFF_SET','LATCH_N'):
        target = {'DFF_RESET':'reset-publish','DFF_SET':'set-publish','LATCH_N':'latch-publish'}.get(cell,cell.lower()+'-publish')
        if cell in published and not (cell == 'LATCH_N' and runtime_source):
            reused.append(cell)
            continue
        if cell=='LATCH_N' and not row.get('latchPhysicalStage') and row.get('variables',{}).get('tx_arrangement')=='interdigit':
            if runtime_source:
                raise ValueError('Sampled latch publication requires its measured model and runtime')
            if not (contact_latch_functions(point,row) or sampled_latch_functions(point,row)
                    or sampled_latch_physical_ready(design_file,point,row)):
                unavailable.append(cell)
                continue
            target='latch-contact-publish'
        if cell in ('DFF_RESET','DFF_SET') and row.get('variables',{}).get('tx_arrangement')=='interdigit':
            from m02_sampled_trigger_publication import marker
            characterized = marker(design_file.parent,point,cell)
            if not (characterized.is_file() or characterized.with_name('prepared.json').is_file()):
                unavailable.append(cell)
                continue
            target=cell.split('_')[1].lower()+'-access-publish'
        try:
            argv = command(design_file,point,row,target,None)
        except ValueError:
            unavailable.append(cell)
            continue
        if cell in ('DFF_RESET','DFF_SET','LATCH_N'):
            argv = [sys.executable,str(Path(__file__).resolve()),str(design_file.parent),
                    '--point',point,'--through',target,'--execute']
            if cell == 'LATCH_N':
                argv.extend(charge_timeout)
                if runtime_source:
                    argv.extend(['--runtime-source',str(runtime_source.resolve(strict=True))])
        commands[cell] = argv
    return dict(point=point,commands=commands,unavailablePublishers=sorted(unavailable),
                missingLibraryCells=sorted(LIBRARY_CELLS - published.keys()),reused=reused)


def last_interdigit_platform_attempt(prototype):
    directory = prototype.get('publicationDirectory')
    if not directory:
        return None
    receipts = [(int(p.parent.name[9:]), p) for p in Path(directory).glob('workflow-*/receipt.json')
                if p.parent.name[9:].isdigit()]
    if not receipts:
        return None
    attempt, receipt = max(receipts)
    binding = ref(receipt)
    run = load(binding)
    measured = load(prototype['measurement'])
    identity = run['identity']
    hashes = identity['sourceHashes']
    if (run['design'] != measured['design'] or run['pointId'] != measured['point']
            or identity['variables'] != measured['variables']
            or hashes['extractionEvidence'] != measured['extraction']['sha256']
            or hashes['liberty'] != measured['liberties'][0]['sha256']):
        return None
    workflow = run['workflow']
    return dict(attempt=attempt, receipt=binding, workflowId=workflow['id'], status=workflow['status'],
                stages=[dict(stage=s['kind'], status=s['status'], jobId=(s['job'] or {}).get('id'), error=s['error'])
                        for s in workflow['stages']])


def interdigit_publications(directory, execute, measured_only=False, cell="NAND2"):
    """Advance a single cell family across its supported interdigit samples."""
    stage = cell.lower() + "-publish"
    source = directory/'sampled-cell-identities.json'
    outcomes = {}
    points = create_design(41,[1,2,3])['points']
    for sample in sorted(points, key=lambda row: row['pointId']):
        if sample['variables']['tx_arrangement'] != 'interdigit':
            continue
        point = sample['pointId']
        try:
            row = index(source,directory,selected_point=point)[point]
            existing = row.get('publishedCells',{}).get(cell)
            if cell in ('INV','BUF','TIEHI','TIELO'):
                if cell=='INV':
                    route=row.get('interdigitInverter',{}).get('route')
                elif cell=='BUF':
                    route=row.get('interdigitBufferRoute')
                else:
                    route=row.get('interdigitTieRoutes',{}).get(cell)
                measurement = row.get('measuredCells',{}).get(cell)
                parent_route=row.get('nand2Prototype',{}).get('sampledRoute') if cell=='INV' else None
                parent_cell='NAND2'
                if cell=='BUF' and sample['variables']['cell_height_tracks']==7:
                    parent_cell='INV'
                    parent_route=row.get('interdigitInverter',{}).get('route')
                if cell in ('TIEHI','TIELO'):
                    parent_cell='BUF'
                    parent_route=row.get('interdigitBufferRoute')
                can_generate=parent_route or (cell=='BUF' and row.get('interdigitBufferSource'))
                prototype = dict(stages=[stage] if route or can_generate else [])
                if parent_route:
                    prototype['parentRoute']=parent_route
                if measurement:
                    prototype['measurement'] = measurement
                    route = load(measurement)['route']
                if route:
                    prototype['sampledRoute'] = route
                    workspace=Path(measurement['path']).parents[2] if measurement else Path(route['path']).parent
                    prototype['publicationDirectory'] = str(workspace/'platform'/point/'verified-window-profile')
            else:
                prototype = row['nand2Prototype']
            if existing:
                outcome = dict(status='published',publication=existing)
            elif 'parentRoute' in prototype and parent_cell not in row.get('publishedCells',{}):
                outcome=dict(status='awaiting-parent-publication',nextStage=parent_cell.lower()+'-publish',parentRoute=prototype['parentRoute'])
            elif stage not in prototype['stages']:
                outcome = dict(status='missing-physical-source',stages=prototype['stages'])
                if 'sharedPhysicalLayout' in prototype:
                    outcome.update(status='missing-sampled-access',sharedPhysicalLayout=prototype['sharedPhysicalLayout'],
                                   outstanding=prototype['outstanding'])
            else:
                argv = command(source,point,row,stage,None)
                outcome = dict(status='ready',command=argv,
                               nextStage=(stage if 'measurement' in prototype else
                                          ({'INV':'inv-access-measure','NAND2':'nand2-access-measure'}.get(cell,cell.lower())) if 'sampledRoute' in prototype else cell.lower()+'-access-route'),
                               outstanding=prototype.get('outstanding',[]))
                route = prototype.get('sampledRoute')
                owner = routing_lock_owner(Path(route['path']).parent/(point+'.lock')) if route else None
                if not owner and route and (cell in ('INV','TIEHI','TIELO') or (cell=='BUF' and sample['variables']['cell_height_tracks']==7)):
                    layout = Path(route['path']).parent
                    owner = routing_lock_owner(layout/(point+'-measurement.lock'))
                    shared = routing_lock_owner(layout/'measurement.lock') if not owner else None
                    if shared:
                        try:
                            argv_bytes=(Path('/proc')/str(shared['pid'])/'cmdline').read_bytes().split(b'\0')
                        except (FileNotFoundError,PermissionError,ProcessLookupError):
                            argv_bytes=[]
                        if point.encode() in argv_bytes: owner=shared
                if not owner and cell in ('INV','BUF','TIEHI','TIELO') and route:
                    owner = routing_lock_owner(Path(prototype['publicationDirectory'])/'publish.lock')
                if owner:
                    outcome.update(status='running',worker=owner)
                elif measured_only and 'measurement' not in prototype:
                    outcome.update(status='deferred')
                elif execute:
                    try:
                        subprocess.run(argv,check=True)
                    except subprocess.CalledProcessError as error:
                        outcome.update(status='failed', error=str(error))
                    else:
                        row = index(source,directory,selected_point=point)[point]
                        outcome = dict(status='published',publication=row['publishedCells'][cell])
                if outcome['status'] != 'published':
                    attempt = last_interdigit_platform_attempt(prototype)
                    if attempt:
                        outcome['lastCompletedPlatformAttempt'] = attempt
        except (OSError,ValueError,KeyError,TypeError,subprocess.CalledProcessError) as error:
            outcome = dict(status='failed',error=str(error))
        outcomes[point] = outcome
        if execute:
            print(json.dumps(dict(point=point,**outcome)),file=sys.stderr,flush=True)
    print(json.dumps(dict(design=ref(source),points=outcomes),indent=2),flush=True)
    accepted = {'published', 'deferred', 'awaiting-parent-publication', 'missing-physical-source', 'missing-sampled-access'} if measured_only else {'published'}
    if execute and any(row['status'] not in accepted for row in outcomes.values()):
        raise SystemExit(1)


def partial_pair_dispatch(directory, ready, assignments, resume_routes=False):
    from m02_architecture_doe import pending_detail_routes
    # The collection is a scheduling hint. Each dispatched seed still verifies
    # both native branches against its own floorplan and comparison policy.
    collection = directory/'admitted-pair-collection.json'
    if not collection.is_file():
        return {}, {}, {}
    partial = {}
    recovery = {}
    ambiguous = {}
    for row in read(collection)['results'].get('pairs', []):
        point, seed = row['pointId'], row['seed']
        if point not in ready or seed not in assignments[point] or row['status'] == 'verified':
            continue
        branches = row.get('pairedRowRouting', {}).get('branches', {})
        finished = [side for side in ('official', 'research') if branches.get(side, {}).get('finalResult')]
        if len(finished) == 1:
            partial.setdefault(point, {})[seed] = finished[0]
        if resume_routes:
            candidates = pending_detail_routes([row])
            if len(candidates) == 1:
                recovery.setdefault(point, {})[seed] = candidates[0]
                partial.setdefault(point, {})[seed] = 'official'
            elif candidates:
                ambiguous.setdefault(point, {})[seed] = [item['policy'] for item in candidates]
    return partial, recovery, ambiguous


def sampled_sequential_routes(row,published):
    if not row.get('interdigitInverter',{}).get('route'):
        return []
    return [stage for cell,stage in (('DFF_RESET','reset-source-gds'),('DFF_SET','set-source-gds'),
                                    ('LATCH_N','latch-source-gds')) if cell not in published]


def post_layout_stages(source_stage):
    stages = [source_stage.replace('source-gds','access-function')]
    if source_stage == 'latch-source-gds':
        stages.extend(('latch-access-pads','latch-contact-function','latch-contact-timing','latch-contact-leakage','latch-contact-charge-acquire','latch-contact-constraints','latch-contact-assemble','latch-contact-publish'))
    else:
        stages.extend(source_stage.replace('source-gds',stage) for stage in ('access-pads','access-contactchar','access-publish'))
    return stages


def sampled_physical_plan(row, published):
    prerequisite = {}
    prerequisite['nextStage'] = 'physical-source'
    if row.get('inverterSourceConstraint') and 'INV' not in published:
        prerequisite['inverterSourceConstraint'] = row['inverterSourceConstraint']
    if row.get('interdigitInverter'):
        prerequisite['interdigitInverter'] = row['interdigitInverter']
    if 'nand2Prototype' in row:
        prerequisite['nand2Prototype'] = row['nand2Prototype']
    stages = row.get('nand2Prototype', {}).get('stages', [])
    available = []
    if 'nand2-publish' in stages and 'NAND2' not in published:
        available.append('NAND2')
    if row.get('nand2Prototype',{}).get('sampledRoute') and ('NAND2' in published or 'NAND2' in available) and 'INV' not in published:
        available.append('INV')
    pair_source=row.get('variables',{}).get('cell_height_tracks')==7 and ('INV' in published or 'INV' in available)
    if (pair_source or row.get('interdigitBufferSource') or row.get('interdigitBufferRoute')) and 'BUF' not in published:
        if pair_source: prerequisite['bufferParent']='INV'
        available.append('BUF')
    available.extend(cell for cell in ('TIEHI','TIELO') if cell not in published and ('BUF' in published or 'BUF' in available))
    if row.get('interdigitBufferRoute') and 'BUF' not in published:
        pending = [cell.lower() for cell in ('TIEHI', 'TIELO')
                   if cell not in published and cell not in row.get('measuredCells', {})]
        if pending:
            prerequisite['constantMeasurementStages'] = pending
        if pair_source and 'INV' in available and 'BUF' not in row.get('measuredCells', {}):
            prerequisite['measureBufferDuringInverterPublication'] = True
    source_stages=sampled_sequential_routes(row,published)
    if source_stages:
        # Only a new native assembly invokes this guard. Cached routes can still be read.
        from m02_7t_latch_assembly_v1 import mem
        available_bytes = mem()
        prerequisite['nativeAssemblyMemory'] = dict(
            availableBytes=available_bytes, requiredBytes=64 * 1024**3,
            canStartNow=available_bytes >= 64 * 1024**3,
        )
        prerequisite['dffSourceStages']=[s for s in source_stages if s!='latch-source-gds']
        prerequisite['postLayoutStages']=[stage for source in source_stages for stage in post_layout_stages(source)]
        if 'latch-source-gds' in source_stages:
            prerequisite['latchSourceStage']='latch-source-gds'
    if available:
        prerequisite.update(nextStage=available[0].lower()+'-publish',
                            availablePublication=available[0], availablePublications=available)
    elif prerequisite.get('dffSourceStages') or prerequisite.get('latchSourceStage'):
        prerequisite['nextStage']=(prerequisite.get('dffSourceStages') or [prerequisite['latchSourceStage']])[0]
    return prerequisite


def advance_sampled_cells(directory, source, point, prerequisite, command, env, charge_options):
    publication_failures = []
    published = set(prerequisite['verifiedCellPublications'])
    source_stages=list(prerequisite.get('dffSourceStages',[]))
    if prerequisite.get('latchSourceStage'):
        source_stages.append(prerequisite['latchSourceStage'])
    measurement_errors = {}

    def check_measurement(stage, rc):
        if rc:
            measurement_errors[stage] = dict(returncode=rc)
            return
        try:
            refreshed = index(source, directory, selected_point=point)[point]
            if stage.upper() not in refreshed.get('measuredCells', {}):
                raise ValueError(f'Missing verified {stage.upper()} measurement after dispatch')
        except (OSError, ValueError, KeyError, TypeError) as error:
            measurement_errors[stage] = dict(error=str(error))

    for stage in prerequisite.get('constantMeasurementStages', []):
        check_measurement(stage, subprocess.run([*command, stage], env=env).returncode)
    if prerequisite.get('availablePublications'):
        parents={'INV':'NAND2','TIEHI':'BUF','TIELO':'BUF'}
        if prerequisite.get('bufferParent'): parents['BUF']=prerequisite['bufferParent']
        for cell in prerequisite['availablePublications']:
            if cell in published:
                continue
            parent=parents.get(cell)
            if parent and parent not in published:
                publication_failures.append(dict(point=point,stage=cell.lower()+'-publish',missingParent=parent))
                continue
            target = cell.lower()+'-publish'
            if cell == 'INV' and prerequisite.get('measureBufferDuringInverterPublication'):
                # The routed buffer has a separate extraction directory and measurement lock.
                with ThreadPoolExecutor(max_workers=1) as worker:
                    measurement = worker.submit(subprocess.run, [*command, 'buf'], env=env)
                    rc = subprocess.run([*command, target], env=env).returncode
                    check_measurement('buf', measurement.result().returncode)
            else:
                rc = subprocess.run([*command,target],env=env).returncode
            try:
                updated = index(source,directory,selected_point=point)[point]
                published = set(updated.get('publishedCells',{}))
                source_stages=sampled_sequential_routes(updated,published)
                if cell not in published:
                    if rc:
                        publication_failures.append(dict(point=point,stage=target,returncode=rc))
                    else:
                        raise ValueError(f'Missing verified {cell} publication after dispatch')
            except (OSError, ValueError, KeyError, TypeError) as error:
                publication_failures.append(dict(point=point,stage=target+'-readback',error=str(error)))
    for stage, reason in measurement_errors.items():
        if stage.upper() not in published:
            publication_failures.append(dict(point=point, stage=stage, **reason))
    for stage in source_stages:
        measurement_failed = False
        for target in [stage, *post_layout_stages(stage)]:
            if measurement_failed and (target.endswith('-assemble') or target=='latch-contact-publish'):
                continue
            options = charge_options if target in ('latch-charge-acquire','latch-contact-charge-acquire') else []
            run=subprocess.run([*command,target,*options],env=env)
            if run.returncode:
                publication_failures.append(dict(point=point,stage=target,returncode=run.returncode))
                measurement_failed = True
                if target == stage or target.endswith(('-function','-pads','-contactchar')):
                    break
            elif target.endswith('-access-publish') or target=='latch-contact-publish':
                cell='LATCH_N' if target=='latch-contact-publish' else 'DFF_'+target.split('-')[0].upper()
                refreshed=index(source,directory,selected_point=point)[point]
                if cell in refreshed.get('publishedCells',{}):
                    published.add(cell)
                else:
                    publication_failures.append(dict(point=point,stage=target+'-readback',error='Missing sampled sequential publication'))
    if publication_failures:
        return publication_failures
    if prerequisite.get('availablePublications') or source_stages:
        missing = sorted(LIBRARY_CELLS.difference(published))
        if missing:
            return [dict(point=point,stage='physical-source',missingCells=missing,
                         error='Additional physical masters required for floorplan')]
    return []


def run_ibex_campaign(directory, execute, point_workers=1, stage_timeout=None, charge_timeout_seconds=None, resume_routes=False):
    design = create_design(41,[1,2,3])
    source = directory/'sampled-cell-identities.json'
    identities = read(source)['points']
    if {r['pointId']:r['variables'] for r in identities} != {
            r['pointId']:r['variables'] for r in design['points']} or len(identities)!=len(design['points']):
        raise ValueError('Campaign cell identities differ from the frozen Ibex experiment')
    assignments = {}
    for pair in design['pairs']:
        assignments.setdefault(pair['pointId'],[]).append(pair['seed'])
    plan = dict(design=ref(source),assignments=assignments,pointWorkers=point_workers)
    charge_options = []
    if charge_timeout_seconds is not None:
        if charge_timeout_seconds < 1:
            raise ValueError("Charge timeout must be positive")
        plan["capacitanceTimeoutSeconds"] = charge_timeout_seconds
        charge_options = ["--capacitance-timeout-seconds", str(charge_timeout_seconds)]
    routing_options = []
    if stage_timeout is not None:
        plan['routingStageTimeoutSeconds'] = stage_timeout
        routing_options = ['--routing-stage-timeout',str(stage_timeout)]
    entry = [sys.executable,str(Path(__file__).resolve()),str(directory),'--execute']
    failures = []
    # First advance points that already have a physical design to compare.
    roots = collected_campaign_roots(directory)
    ready = set()
    prerequisites = {}
    eligible = []
    for point in assignments:
        try:
            row = index(source, directory, selected_point=point)[point]
            if admitted_floorplans(directory,row,point,roots=roots):
                ready.add(point)
            else:
                published = sorted(set(row.get('publishedCells',{})) & LIBRARY_CELLS)
                prerequisite = dict(workflow=row.get('workflow'), verifiedCellPublications=published,
                                    missingCellPublications=sorted(LIBRARY_CELLS.difference(published)))
                prerequisites[point] = prerequisite
                if prerequisite['missingCellPublications'] and row.get('workflow')=='requires-physical-source' and not row.get('latchPhysicalStage'):
                    prerequisite.update(sampled_physical_plan(row, published))
                    if prerequisite['nextStage'] == 'physical-source':
                        failures.append(dict(point=point,stage='physical-source',
                                             missingCells=prerequisite['missingCellPublications'],
                                             error='No matching physical masters for floorplan'))
                        continue
                else:
                    prerequisite['nextStage'] = 'floorplan-preparation'
                    if row.get('latchPhysicalStage'):
                        prerequisite['cellPublicationPlan'] = cell_publication_plan(source,point,row,charge_options)
        except (OSError, ValueError, KeyError, TypeError) as error:
            failure = dict(point=point,stage='floorplan-preflight',error=str(error))
            failures.append(failure)
            print(json.dumps(failure),file=sys.stderr,flush=True)
            continue
        eligible.append(point)
    partial, recovery, ambiguous = partial_pair_dispatch(directory, ready, assignments, resume_routes)
    if resume_routes:
        plan.update(resumeRoutingPlans=recovery, ambiguousRoutingPolicies=ambiguous)
    for point, seeds in partial.items():
        assignments[point].sort(key=lambda seed: seed not in seeds)
    def has_saved_access(point):
        return any(item.get('nextPinAccess', {}).get('mode') == 'resume'
                   for item in recovery.get(point, {}).values())

    ready_points = sorted(ready, key=lambda point: (not has_saved_access(point), point not in partial, point))
    pending_points = sorted(set(eligible) - ready)
    order = ready_points + pending_points
    if point_workers > 1:
        order = [point for pair in zip_longest(ready_points,pending_points) for point in pair if point]
    plan.update(pointsWithFloorplan=ready_points, pointsNeedingFloorplan=sorted(prerequisites),
                floorplanPrerequisites=prerequisites,
                preflightFailures=list(failures), dispatchOrder=order, partialPairFinishedSides=partial)
    work = [(point, list(partial[point])) for point in ready_points if point in partial]
    for point in order:
        remaining = [seed for seed in assignments[point] if seed not in partial.get(point, {})]
        if remaining:
            work.append((point, remaining))
    plan['dispatchBatches'] = [dict(point=point,seeds=seeds) for point,seeds in work]
    print(json.dumps(plan),flush=True)
    if not execute:
        return
    # A seed can finish hours before the campaign. Let each top-level stage publish
    # its verified outputs using the same collection lock as a single-point run.
    preparation_lock = Lock()

    def advance_point(point, seeds):
        command = [*entry,'--point',point,'--through']
        if point not in ready:
            env = dict(os.environ,M02_PARENT_COLLECTS_RESULTS='1')
            errors = advance_sampled_cells(directory, source, point, prerequisites[point], command, env, charge_options)
            if errors:
                return errors
            # Floorplan preparation can write shared cell inputs across points.
            with preparation_lock:
                rc = subprocess.run([*command,'floorplan',*charge_options],env=env).returncode
            if rc:
                return [dict(point=point,stage='floorplan',returncode=rc)]
        point_failures = []
        for seed in seeds:
            policies = ambiguous.get(point, {}).get(seed)
            if policies:
                point_failures.append(dict(point=point,seed=seed,stage='resume-routing',
                                           error='Multiple routing policies match',policies=policies))
                continue
            resume_options = []
            candidate = recovery.get(point, {}).get(seed)
            if candidate:
                try:
                    path = checked_artifact(candidate['plan'])
                except (OSError, ValueError) as exc:
                    point_failures.append(dict(point=point,seed=seed,stage='resume-routing',error=str(exc)))
                    continue
                resume_options = ['--resume-routing',str(path)]
            rc = subprocess.run([*command,'ibex',*routing_options,*resume_options,'--seed',str(seed)]).returncode
            if rc:
                point_failures.append(dict(point=point,seed=seed,stage='ibex',returncode=rc))
        return point_failures

    with collect_after_stage(directory,True):
        with ThreadPoolExecutor(max_workers=point_workers) as pool:
            def dispatch(point, seeds, previous):
                if previous is not None:
                    previous.result()
                return advance_point(point, seeds)

            # A later batch needs only its own point's previous writer to finish.
            previous_by_point = {}
            futures = []
            for point, seeds in work:
                future = pool.submit(dispatch, point, seeds, previous_by_point.get(point))
                previous_by_point[point] = future
                futures.append(future)
            for future in futures:
                failures.extend(future.result())
    results = read(directory/'admitted-pair-collection.json')['results']
    print(json.dumps(dict(failures=failures,verifiedPairs=results['verifiedPairs'],
                          expectedPairs=len(design['pairs']),completePoints=results['completePoints'],
                          expectedPoints=len(assignments))),flush=True)
    if failures or results['verifiedPairs']!=len(design['pairs']) or results['completePoints']!=len(assignments):
        raise SystemExit(1)


def run_folded_latch_measurements(folder, commands):
    def measure(sequence):
        failed = {}
        for stage, command in sequence:
            try:
                subprocess.run(command,check=True)
            except subprocess.CalledProcessError as error:
                failed[stage] = error.returncode
        return failed

    def has_extraction():
        return (folder/'functional.json').is_file() and (folder/'extracted-latch.json').is_file()

    preparation = []
    acquisitions = []
    for command in commands:
        stage = command[command.index('--through') + 1]
        if stage in ('latch-charge-acquire','latch-constraints','charge-acquire','constraints'):
            acquisitions.append([(stage,command)])
        else:
            preparation.append((stage,command))
    failures = {}
    if not has_extraction():
        failures.update(measure(preparation))
        preparation = []
        if not has_extraction():
            for group in acquisitions:
                failures.update(measure(group))
            return failures
    # Timing and leakage share preparation. The charge and constraint workers
    # validate their own inputs and write to independent acquisition directories.
    groups = ([preparation] if preparation else []) + acquisitions
    with ThreadPoolExecutor(max_workers=2) as pool:
        for failed in pool.map(measure,groups):
            failures.update(failed)
    return failures


def run_dual_latch_measurements(commands):
    # Acquisition writes charge waveforms. Leakage prepares the separate constraint inputs.
    def run_step(command):
        try:
            subprocess.run(command, check=True)
        except subprocess.CalledProcessError as error:
            return error.returncode
        return 0

    failed = {}
    with ThreadPoolExecutor(max_workers=1) as pool:
        acquisition = pool.submit(run_step, commands['latch-charge-acquire'])
        leakage = run_step(commands['latch-leakage'])
        constraint_inputs = leakage
        if leakage:
            failed['latch-leakage'] = leakage
            constraint_inputs = run_step([*commands['latch-leakage'], '--prepare-only'])
        constraints = constraint_inputs or run_step(commands['latch-constraints'])
        if constraints:
            failed['latch-constraints'] = constraints
        charge = acquisition.result()
    if charge:
        failed['latch-charge-acquire'] = charge
    if not charge and not leakage:
        assembled = run_step(commands['latch-charge'])
        if assembled:
            failed['latch-charge'] = assembled
    return failed


def admitted_queue_progress(handoff, design_file, point_id, variables):
    from m02_platform_environment import platform_env
    binding = read(handoff)
    admission = checked_artifact(binding['admission'])
    point = read(admission)['point']
    if (binding['design']!=ref(design_file) or binding['point']!=point_id
            or point['pointId']!=point_id or point['preparation']['variables']!=variables):
        raise ValueError('Library queue belongs to another sample')
    env = dict(platform_env(),M02_LIBRARY_ADMISSION=str(admission),M02_VERIFY_QUEUE_ONLY='1',
               M02_LIBRARY_OUT=str(admission.parent/'library'))
    query = subprocess.run(['node','--import','tsx',str(TOOLS/'run-real-library-preparation.mjs')],
                           env=env,cwd=TOOLS.parents[1],stdout=subprocess.PIPE,text=True,check=True)
    progress = json.loads(query.stdout)
    sources = selected_dff_timing_sources(binding.get('dualPublications', {}), progress['selectedLibraries'])
    if sources:
        progress['dffTimingSources'] = sources
    library_file = handoff.parent/'sampled-library.json'
    if progress['status']=='constructed' and library_file.is_file():
        from m02_architecture_doe import sampled_library_export
        from m02_sample_latch import verify_common_gds
        measurement = dict(point=point_id,design=ref(design_file),variables=variables)
        library_binding = ref(library_file)
        verified, _ = sampled_library_export(handoff.parent,measurement)
        if verified['id'] != progress['id']:
            raise ValueError('Exported library differs from the current queue')
        library = load(library_binding)
        progress['verifiedExport'] = dict(library=library_binding,views=library['views'],
                                          masters=library['masters'],gdsReader=verify_common_gds(library))
    return progress


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('--point')
    parser.add_argument('--measured-only',action='store_true',
                        help='With --interdigit-points, dispatch only points with verified measurements for the selected cell')
    parser.add_argument('--interdigit-points',action='store_true',
                        help='Plan or advance NAND2 or 9T BUF publication for supported interdigit samples, without running Ibex')
    parser.add_argument('--all-points',action='store_true',help='Plan or advance the entire frozen Ibex experiment')
    parser.add_argument('--point-workers',type=int,metavar='N',
                        help='Advance up to N Ibex points concurrently, with one floorplan preparation at a time (default 1)')
    parser.add_argument('--refresh-results',action='store_true',help='Verify all current measurements and atomically update the campaign report')
    parser.add_argument('--through',choices=('prepare','cells','reset-access-prepare','set-access-prepare','reset-access-timing','set-access-timing','reset-access-leakage','set-access-leakage','reset-access-assemble','set-access-assemble','reset-access-pads','set-access-pads','reset-access-contactchar','set-access-contactchar','reset-access-publish','set-access-publish','reset-source-gds','set-source-gds','latch-source-gds','reset-source-place','set-source-place','reset-source-route','set-source-route','reset-source-function','set-source-function','latch-source-function','latch-source-route','latch-assemble','reset-access-route','set-access-route','reset-access-extract','set-access-extract','reset-access-function','set-access-function','latch-access-route','latch-access-extract','latch-access-function','latch-access-pads','latch-contact-function','latch-contact-timing','latch-contact-leakage','latch-contact-constraints','latch-contact-charge-acquire','latch-contact-assemble','latch-contact-publish','latch-access-timing','latch-access-leakage','tiehi-access-route','tielo-access-route','buf-access-layout','buf-access-route','buf-native-route','nand2-access-layout','nand2-access-route','nand2-access-measure','inv-access-layout','inv-access-route','inv-access-measure','phase-zero-sequential-layouts','phase-zero-sequential-function','latch-timing','latch-leakage','latch-charge','latch-charge-acquire','latch-constraints','latch-publish','sequential-function','reset-prepare','set-prepare','reset-measure','set-measure','reset-publish','set-publish','inv-publish','buf','buf-publish','tiehi','tielo','tiehi-publish','tielo-publish','nand2','nand2-publish','nand2-placement','nand2-native-route','nand2-route-readback','library','floorplan','ibex'),default='prepare')
    parser.add_argument('--runtime-source',type=Path)
    parser.add_argument('--execute',action='store_true',help='Execute one selected point')
    parser.add_argument('--seed',type=int,choices=(1,2,3),help='Run both Ibex branches for one assigned seed')
    parser.add_argument('--paired-row-through',choices=('cts','grt','route','finish'),help='Advance the paired row-initialized placements through the selected native stage')
    parser.add_argument('--finish-track-alignment',type=Path,metavar='COMPARISON',
                        help='Resume a selected paired alignment through final GDS and comparison')
    parser.add_argument('--global-routing-timeout', type=int, metavar='SECONDS',
                        help='Override the global route time limit for --standard-clock-rules')
    parser.add_argument('--standard-clock-rules',action='store_true',
                        help='Run both aligned branches through final comparison using ordinary clock rules')
    parser.add_argument('--probe-track-alignment',action='store_true',
                        help='Test nearest-track placement on copies of both sampled CTS databases')
    parser.add_argument('--read-placement-vacancies',action='store_true',
                        help='Read the selected research resized checkpoint and screen placement vacancies')
    parser.add_argument('--paired-row-placement',action='store_true',help='Resume both sampled resized databases through native detailed placement with identical row initialization')
    parser.add_argument('--assemble-available',action='store_true',
                        help='Assemble already measured folded latch inputs while constraint acquisition continues')
    parser.add_argument('--read-library-progress',action='store_true',
                        help='Inspect indexed cell publications before admission or individual jobs in the admitted queue')
    parser.add_argument('--read-timing-progress',action='store_true',
                        help='Recompute completed sampled latch timing measurements from their raw waveforms')
    parser.add_argument('--read-constraint-progress',action='store_true',
                        help='Replay finished latch constraints while the worker runs')
    parser.add_argument('--capacitance-timeout-seconds',type=int,metavar='SECONDS',
                        help='Wall time per new latch charge simulation during acquisition or baseline construction')
    parser.add_argument('--read-charge-progress',action='store_true',
                        help='Verify completed latch charge captures without waiting for the worker')
    parser.add_argument('--include-energy',action='store_true',help='Include energy verification in latch charge progress')
    from m02_7t_latch_leakage_crosscheck import STATES
    leakage_options=parser.add_mutually_exclusive_group()
    leakage_options.add_argument('--diagnose-latch-gate',choices=STATES,help='Check whether gate-edge sampling explains a measured leakage rejection')
    leakage_options.add_argument('--latch-leakage-state',choices=(*STATES,'all'),help='Acquire one or all static states using the selected point and prepared leakage runtime')
    leakage_options.add_argument('--diagnose-latch-step',type=Path,metavar='FAILURE_RECEIPT',
                        help='Replay a failed sampled leakage comparison at 20 ps on both measurement paths')
    recovery_options=parser.add_mutually_exclusive_group()
    recovery_options.add_argument('--resume-floorplan',type=Path,metavar='HANDOFF_JSON',
                                  help='Continue an assigned Ibex seed from its admitted sampled floorplan')
    recovery_options.add_argument('--resume-routing', nargs='?', const=True, type=Path, metavar='PREPARED_JSON',
                                  help='Resume a selected plan, or discover the unique interrupted detailed route for the point and seed')
    parser.add_argument('--routing-stage-timeout', type=int, metavar='SECONDS',
                        help='Wall time in seconds for the selected Ibex routing stage or native NAND2 route (NAND2 default 150)')
    checkpoint_options=parser.add_mutually_exclusive_group()
    checkpoint_options.add_argument('--capture-detail-snapshots',choices=('official','research'),
                                    help='Run detailed routing from verified global guides in a separate snapshot directory')
    parser.add_argument('--finish-receiver-capture',type=Path,metavar='CAPTURE_JSON',
                        help='Resume final GDS, PPA and paired comparison from this receiver routing capture')
    parser.add_argument('--receiver-placement-trial','--research-routing-trial',type=Path,metavar='ROUTE_CHECK_JSON',
                        help='Use a verified receiver placement or targeted supply-row candidate in a separate research routing attempt')
    parser.add_argument('--restart-detail-snapshot',type=Path,metavar='CAPTURE_JSON_OR_latest',
                        help='Restart from a verified snapshot receipt or select the latest verified capture on this branch')
    checkpoint_options.add_argument('--read-marker-connections',type=Path,metavar='DETAIL_ATTEMPT',
                                    help='Trace frequent interval markers to the cells and pins connected to their nets')
    checkpoint_options.add_argument('--reset-d-routing-view',action='store_const',const='met3',help='Prepare a diagnostic research checkpoint with upper-metal D access')
    checkpoint_options.add_argument('--reset-d-met23-routing-view',dest='reset_d_routing_view',action='store_const',const='met23',
                                    help='Prepare a diagnostic research checkpoint retaining met2, via2 and met3 on D')
    checkpoint_options.add_argument("--preview-gds",choices=("official","research"),help="Read or export a global-route GDS preview for the selected branch")
    parser.add_argument('--nand2-alternate-pmos-fingers',action='store_true',help='Alternate all eight PMOS fingers in the sampled interdigit NAND2 route')
    parser.add_argument('--nand2-outer-nmos-pairs', action='store_true', help='Use the outermost aligned gate pairs for NMOS')
    parser.add_argument('--nand2-gap-columns', nargs='+', type=int, choices=range(1,8), help='Separate gate positions by inserting an empty column after each specified position')
    parser.add_argument('--nand2-internal-gaps',action='store_true',help='Add a gap after each aligned NMOS AB pair')
    parser.add_argument('--nand2-pad-edges',action='store_true',help='Add one empty placement column at each end of the NAND2 rows')
    parser.add_argument('--nand2-staged-routing',action='store_true',help='Enable native base, relaxed and negotiation stages for NAND2 routing; solver timeout applies to each stage')
    parser.add_argument('--nand2-standard-fixed-plan',action='store_true',help='Use the native standard fixed-layer planner for NAND2 routing')
    parser.add_argument('--nand2-share-series-diffusion', action='store_true')
    parser.add_argument('--nand2-row-offset-columns',type=int,help='Signed PMOS offset relative to NMOS in columns (negative is left)')
    parser.add_argument('--nand2-solver-timeout-ms', type=int, help='Native solver base timeout for the interdigit NAND2 route')
    parser.add_argument('--regenerate-d-guides',action='store_true',help='Recompute pin access and global guides on the selected diagnostic D view')
    parser.add_argument('--detail-d-guides',action='store_true',help='Continue the selected diagnostic D view through native detailed routing')
    parser.add_argument('--preview-d-detail-gds',action='store_true',help='Export and verify the routed GDS preview for the selected D view')
    parser.add_argument('--finish-d-guides',action='store_true',help='Continue regenerated whole-chip Ibex routing through final GDS, STA and power reports')
    parser.add_argument('--marker-net',nargs='?',const=True,help='Inspect the given net or automatically select a recurring signal-to-supply spacing pair')
    args=parser.parse_args()
    if args.global_routing_timeout is not None and (args.global_routing_timeout < 1 or not args.standard_clock_rules or not args.finish_track_alignment or args.all_points or args.interdigit_points):
        parser.error('--global-routing-timeout requires --standard-clock-rules and a positive duration')
    if args.measured_only and not args.interdigit_points:
        parser.error('--measured-only requires --interdigit-points')
    if args.interdigit_points and args.through=='library' and args.read_library_progress:
        allowed = {'campaign','through','interdigit_points','read_library_progress'}
        if any(value!=parser.get_default(name) for name,value in vars(args).items() if name not in allowed):
            parser.error('Batch library progress only accepts --interdigit-points --through library --read-library-progress')
        directory = args.campaign.resolve(strict=True)
        design = directory/'sampled-cell-identities.json'
        points = {}
        for point,row in index(design,directory).items():
            if row['variables']['tx_arrangement']=='interdigit':
                published = row.get('publishedCells',{})
                missing = sorted(LIBRARY_CELLS-published.keys())
                points[point] = dict(variables=row['variables'], published=published, missing=missing,
                                     measuredCells=sorted(row.get('measuredCells', {})))
                if missing and row.get('workflow') == 'requires-physical-source' and not row.get('latchPhysicalStage'):
                    plan = sampled_physical_plan(row, published)
                    points[point]['nextCellStage'] = plan['nextStage']
                    points[point]['queuedCellPublications'] = plan.get('availablePublications', [])
                    if plan['nextStage'] == 'inv-publish':
                        inverter = row.get('interdigitInverter', {})
                        measurement = row.get('measuredCells', {}).get('INV')
                        if measurement:
                            step = dict(stage='inv-publish', measurement=measurement)
                        elif inverter.get('route'):
                            step = dict(stage='inv-access-measure', route=inverter['route'])
                        else:
                            step = dict(stage='inv-access-route', parentRoute=row['nand2Prototype']['sampledRoute'])
                        points[point]['inverterInput'] = step
        counts = {cell:sum(cell in row['published'] for row in points.values()) for cell in sorted(LIBRARY_CELLS)}
        print(json.dumps(dict(design=ref(design),indexer=ref(Path(__file__).resolve()),
                              publishedCounts=counts,points=points),indent=2))
        return
    if args.interdigit_points:
        extra = [name for name,value in vars(args).items()
                 if name not in ('campaign','through','execute','interdigit_points','measured_only') and value!=parser.get_default(name)]
        if args.through not in ('inv-publish','nand2-publish','buf-publish','tiehi-publish','tielo-publish') or extra:
            parser.error('--interdigit-points requires a supported cell publication stage and accepts --execute and --measured-only')
        interdigit_publications(args.campaign.resolve(strict=True),args.execute,args.measured_only,
                               cell=args.through.split('-')[0].upper())
        return
    if args.point_workers is not None and (not args.all_points or args.point_workers < 1):
        parser.error('--point-workers requires --all-points and a positive integer')
    if args.all_points:
        others = [name for name,value in vars(args).items()
                  if name not in ('campaign','through','all_points','execute','point_workers','routing_stage_timeout','capacitance_timeout_seconds') and value!=parser.get_default(name)]
        if args.resume_routing is True:
            others.remove('resume_routing')
        if args.through!='ibex' or others:
            parser.error('--all-points requires --through ibex and accepts --execute, --point-workers, --routing-stage-timeout, --capacitance-timeout-seconds and optional --resume-routing without a path')
        if args.routing_stage_timeout is not None and args.routing_stage_timeout < 1:
            parser.error('--routing-stage-timeout requires a positive limit')
        if args.capacitance_timeout_seconds is not None and args.capacitance_timeout_seconds < 1:
            parser.error('--capacitance-timeout-seconds requires a positive limit')
        run_ibex_campaign(args.campaign.resolve(strict=True),args.execute,args.point_workers or 1,
                          args.routing_stage_timeout,args.capacitance_timeout_seconds, resume_routes=args.resume_routing is True)
        return
    if args.finish_receiver_capture and (not args.receiver_placement_trial or args.restart_detail_snapshot):
        parser.error('--finish-receiver-capture requires --receiver-placement-trial and accepts a completed capture')
    if args.receiver_placement_trial and args.capture_detail_snapshots != 'research':
        parser.error('--receiver-placement-trial requires --capture-detail-snapshots research')
    if args.restart_detail_snapshot and not args.capture_detail_snapshots:
        parser.error('--restart-detail-snapshot requires --capture-detail-snapshots')
    if args.capture_detail_snapshots and (not args.resume_routing or not args.point):
        parser.error('--capture-detail-snapshots requires a point and a routing plan')
    if args.marker_net and not args.read_marker_connections:
        parser.error('--marker-net requires --read-marker-connections')
    if args.read_marker_connections and (not args.resume_routing or args.execute or args.routing_stage_timeout):
        parser.error('--read-marker-connections requires a read-only routing resume')
    if args.finish_d_guides:
        args.preview_d_detail_gds = True
    if args.preview_d_detail_gds:
        args.detail_d_guides = True
    if args.detail_d_guides:
        args.regenerate_d_guides = True
    if args.regenerate_d_guides and not args.reset_d_routing_view:
        parser.error('--regenerate-d-guides requires a reset D routing view')
    if args.nand2_gap_columns and (args.nand2_internal_gaps or len(args.nand2_gap_columns)!=len(set(args.nand2_gap_columns))):
        parser.error('Choose distinct explicit gap columns or use the preset internal gaps')
    if args.nand2_outer_nmos_pairs and args.nand2_internal_gaps:
        parser.error('Outer NMOS pairs require an eight-column core without inserted gaps')
    if (args.nand2_gap_columns or args.nand2_internal_gaps or args.nand2_outer_nmos_pairs) and not (args.point and args.through == 'nand2-native-route' and
            args.nand2_row_offset_columns == 0 and args.nand2_alternate_pmos_fingers and args.nand2_share_series_diffusion):
        parser.error('The requested NMOS placement requires an aligned, shared-series, alternating NAND2 route')
    if args.nand2_pad_edges and (not args.point or args.through != 'nand2-native-route'):
        parser.error('--nand2-pad-edges requires a point and the native NAND2 route')
    if args.nand2_staged_routing and (not args.point or args.through != 'nand2-native-route'):
        parser.error('--nand2-staged-routing requires a point and the native NAND2 route')
    if args.nand2_standard_fixed_plan and (not args.point or args.through != 'nand2-native-route'):
        parser.error('--nand2-standard-fixed-plan requires a point and the native NAND2 route')
    if args.nand2_alternate_pmos_fingers and (not args.point or args.through != 'nand2-native-route'):
        parser.error('--nand2-alternate-pmos-fingers requires a point and the native NAND2 route')
    if args.nand2_share_series_diffusion and (not args.point or args.through != 'nand2-native-route'):
        parser.error('--nand2-share-series-diffusion requires a point and the native NAND2 route')
    if args.nand2_row_offset_columns is not None and (not args.point
                                                      or args.through != 'nand2-native-route'):
        parser.error('--nand2-row-offset-columns requires a point and the native NAND2 route')
    if args.nand2_row_offset_columns == 0 and not (args.nand2_share_series_diffusion and args.nand2_alternate_pmos_fingers):
        parser.error('Aligned rows require --nand2-share-series-diffusion and --nand2-alternate-pmos-fingers')
    if args.nand2_solver_timeout_ms is not None and (args.nand2_solver_timeout_ms < 1 or not args.point
                                                     or args.through != 'nand2-native-route'):
        parser.error('--nand2-solver-timeout-ms requires a positive value and a point with --through nand2-native-route')
    discover_floorplan = (args.through=='ibex' and args.point and args.seed is not None
                          and not args.resume_routing and not args.runtime_source)
    if args.paired_row_through:
        args.paired_row_placement = True
    if args.standard_clock_rules and not args.finish_track_alignment:
        parser.error('--standard-clock-rules requires --finish-track-alignment')
    if args.finish_track_alignment and (not discover_floorplan or args.probe_track_alignment
            or args.paired_row_placement or args.read_placement_vacancies or args.refresh_results):
        parser.error('--finish-track-alignment requires one sampled Ibex point and seed')
    if args.probe_track_alignment and (not discover_floorplan or args.paired_row_placement or args.read_placement_vacancies
                                        or args.refresh_results or args.routing_stage_timeout is not None):
        parser.error('--probe-track-alignment requires a sampled Ibex point and seed')
    if args.read_placement_vacancies and (not discover_floorplan or args.execute or args.paired_row_placement
                                          or args.routing_stage_timeout is not None or args.refresh_results):
        parser.error('--read-placement-vacancies requires a read-only Ibex point and seed')
    if args.paired_row_placement and not discover_floorplan:
        parser.error('--paired-row-placement requires a point, Ibex seed and archived floorplan runtime')
    native_route = args.point and args.through == 'nand2-native-route'
    if args.routing_stage_timeout is not None and (args.routing_stage_timeout < 1
            or not (native_route or args.resume_floorplan or args.resume_routing or discover_floorplan)
            or args.preview_gds or (args.reset_d_routing_view and not args.regenerate_d_guides)):
        parser.error('--routing-stage-timeout requires a positive limit and either a native NAND2 route or an Ibex routing resume without --preview-gds')
    if (args.preview_gds or args.reset_d_routing_view) and not (args.resume_routing and args.point):
        parser.error("Checkpoint export requires --resume-routing and --point")
    if args.assemble_available and (not args.point or args.through!='latch-assemble' or args.refresh_results or args.runtime_source):
        parser.error('--assemble-available requires one point and --through latch-assemble')
    if args.read_timing_progress and (not args.point or args.through not in ('latch-access-timing','latch-contact-timing')
                                      or args.execute or args.refresh_results or args.runtime_source):
        parser.error('--read-timing-progress requires one point and --through latch-access-timing or latch-contact-timing')
    if args.read_library_progress and (not args.point or args.through!='library' or args.execute
                                       or args.refresh_results or args.runtime_source):
        parser.error('--read-library-progress requires one point and --through library')
    if args.read_constraint_progress and (not args.point or args.through not in ('latch-constraints','latch-contact-constraints') or args.execute
                                          or args.refresh_results or args.runtime_source):
        parser.error('--read-constraint-progress requires one point and --through latch-constraints or latch-contact-constraints')
    if args.include_energy and not args.read_charge_progress:
        parser.error('--include-energy requires --read-charge-progress')
    if args.read_charge_progress and (not args.point or args.through not in ('latch-charge-acquire','latch-contact-charge-acquire') or args.execute
                                      or args.refresh_results or args.runtime_source):
        parser.error('--read-charge-progress requires one point and --through latch-charge-acquire or latch-contact-charge-acquire')
    if (args.latch_leakage_state or args.diagnose_latch_gate) and (not args.point or args.through!='latch-leakage' or args.runtime_source):
        parser.error('Select one point and its latch-leakage stage for static state measurements')
    if args.diagnose_latch_step and (not args.point or args.through not in ('latch-leakage','latch-access-leakage') or args.runtime_source):
        parser.error('--diagnose-latch-step requires a point and the latch-leakage stage with its recorded runtime')
    if args.resume_routing and (args.seed is None or args.runtime_source):
        parser.error('--resume-routing requires a seed and uses the archived runtime')
    if args.resume_floorplan and (args.seed is None or args.runtime_source):
        parser.error('--resume-floorplan requires a seed and uses the archived runtime')
    if args.seed is not None and args.through!='ibex':
        parser.error('--seed requires the ibex stage')
    if args.execute and not args.point:
        parser.error('--execute requires one selected point')
    charge_timeout = []
    if args.capacitance_timeout_seconds is not None:
        if (args.capacitance_timeout_seconds<=0 or not args.point or args.read_charge_progress
                or args.read_library_progress or args.resume_floorplan or args.resume_routing
                or args.through not in ('latch-charge-acquire','latch-contact-charge-acquire','latch-contact-publish','latch-assemble','latch-publish','cells','library','floorplan','ibex')):
            parser.error('Charge timeout requires a positive limit and a selected acquisition or construction stage')
        charge_timeout = ['--capacitance-timeout-seconds',str(args.capacitance_timeout_seconds)]
    directory=args.campaign.resolve(strict=True)
    if args.refresh_results:
        if args.point or args.through!='prepare' or args.execute or args.seed or args.resume_routing or args.runtime_source:
            parser.error('--refresh-results operates on the whole campaign')
        publish_results(directory)
        return
    design_file=directory/'sampled-cell-identities.json'
    rows = index(design_file, directory, selected_point=args.point)
    if args.seed is not None and not args.point:
        parser.error('--seed requires one point')
    if not args.point:
        print(json.dumps(dict(design=ref(design_file),points=rows),indent=2))
        return
    if args.point not in rows:
        parser.error('Unknown DOE point: '+args.point)
    workflow = rows[args.point].get('workflow') if args.point else None
    if charge_timeout and args.through not in ('latch-charge-acquire','latch-contact-charge-acquire'):
        baseline_build = workflow == 'baseline' and args.through in ('library','floorplan','ibex')
        folded_build = bool(rows[args.point].get('latchPhysicalStage'))
        if args.through=='latch-assemble' and (not folded_build or args.assemble_available):
            parser.error('A charge timeout requires assembly with charge acquisition enabled')
        sampled_build = rows[args.point].get('variables',{}).get('tx_arrangement')=='interdigit' and args.through in ('latch-contact-publish','cells','library','floorplan','ibex')
        if workflow != 'dual-routed' and not baseline_build and not folded_build and not sampled_build:
            parser.error('This construction workflow supports a charge timeout at --through latch-charge-acquire')
    try:
        if args.read_timing_progress or ((args.read_constraint_progress or args.read_charge_progress) and
                rows[args.point].get('variables', {}).get('tx_arrangement') == 'interdigit'):
            from m02_7t_fold_inverter import access_directory
            from m02_sample_routed_latch_timing import read_waveform_progress
            row = rows[args.point]
            if row.get('variables',{}).get('tx_arrangement')=='interdigit':
                captures=sampled_latch_functions(args.point,row,contact=args.through.startswith('latch-contact-'))
            elif row.get('latchPhysicalStage'):
                source=access_directory(directory,args.point,'LATCH_N')/'electrical'/args.point/'functional.json'
                captures=[source] if source.is_file() else []
            else:
                raise ValueError('Select a sampled latch with supported pin access')
            if not captures:
                progress=dict(point=args.point,status='awaiting-function')
            else:
                if args.read_charge_progress:
                    from m02_sample_latch_charge_acquisition import read_progress
                    attempts = [read_progress(args.point, path, path.parent/'charge',
                                              include_energy=args.include_energy) for path in captures]
                elif args.read_constraint_progress:
                    worker = TOOLS/'m02_sample_routed_latch_constraints.py'
                    attempts = [json.loads(subprocess.check_output([
                        sys.executable, worker, args.point, path, path.with_name('extracted-latch.json'),
                        path.parent/'constraints', '--read-progress'], text=True)) for path in captures]
                else:
                    attempts=[read_waveform_progress(args.point,path,path.parent/'timing') for path in captures]
                progress=attempts[0] if len(attempts)==1 else dict(point=args.point,attempts=[
                    dict(functional=ref(path),progress=item) for path,item in zip(captures,attempts)])
            print(json.dumps(progress,indent=2))
            return
        if args.read_library_progress:
            row = rows[args.point]
            source = Path(row['directory']) if row['directory'] else None
            candidates = [root/'latch-admission.json' for root in collected_campaign_roots(directory)
                          if source in (root, root.parent) and (root/'latch-admission.json').is_file()]
            if not candidates:
                published = row.get('publishedCells', {})
                progress = dict(point=args.point, design=ref(design_file), status='awaiting-admission',
                                indexedPublications=published,
                                cellsWithoutIndexedPublication=sorted(LIBRARY_CELLS - published.keys()))
                active = live_library_measurements(args.point, row, read(design_file))
                if active:
                    progress['activeMeasurements'] = active
                    full_rc = {cell: data for cell, data in active.items() if data['retainAll']}
                    if full_rc:
                        progress['activeFullRcMeasurements'] = full_rc
                if row.get('inverterSourceConstraint') and 'INV' not in published:
                    progress['inverterSourceConstraint'] = row['inverterSourceConstraint']
                if row.get('interdigitInverter'):
                    progress['interdigitInverter'] = row['interdigitInverter']
                    measurement = row.get('measuredCells', {}).get('INV')
                    if measurement:
                        progress['inverterPlatform'] = interdigit_platform_progress(
                            args.point, 'INV', measurement, published.get('INV'))
                if row.get('nand2Prototype', {}).get('measurement'):
                    details = interdigit_platform_progress(args.point, 'NAND2',
                        row['nand2Prototype']['measurement'], published.get('NAND2'))
                    for key, legacy in (('attemptWithoutReceipt','nand2AttemptWithoutReceipt'),
                                        ('selectedConfiguration','nand2SelectedConfiguration'),
                                        ('lastUnsuccessfulAttempt','lastUnsuccessfulNand2Attempt'),
                                        ('measurementComparison','nand2MeasurementComparison')):
                        if key in details:
                            progress[legacy] = details[key]
                pending_constants = {}
                for cell, route in row.get('interdigitTieRoutes', {}).items():
                    if cell in published:
                        continue
                    state = dict(route=route)
                    measurement = row.get('measuredCells', {}).get(cell)
                    if measurement:
                        state['offlineMeasurement'] = measurement
                    if 'BUF' in published:
                        state['bufferPublication'] = published['BUF']
                    else:
                        state['missingParentPublication'] = 'BUF'
                    pending_constants[cell] = state
                if pending_constants:
                    progress['pendingConstantPublications'] = pending_constants
                if row.get('interdigitBufferRoute') and 'BUF' in row.get('measuredCells', {}):
                    progress['bufferPlatform'] = interdigit_platform_progress(
                        args.point, 'BUF', row['measuredCells']['BUF'], published.get('BUF'))
                if row.get('variables',{}).get('tx_arrangement')=='interdigit':
                    from m02_sampled_trigger_publication import physical_progress, progress as trigger_progress
                    pending={}
                    for cell in ('DFF_RESET','DFF_SET'):
                        if cell not in published:
                            state=trigger_progress(directory,args.point,cell) or physical_progress(directory,args.point,cell,row)
                            if state:
                                pending[cell]=state
                    if pending:
                        progress['pendingDffPublications']=pending
                    if 'LATCH_N' not in published:
                        captures=contact_latch_functions(args.point,row)
                        if captures:
                            progress['pendingLatchPublications']=[contact_latch_progress(args.point,p) for p in captures]
                if row.get('latchPhysicalStage'):
                    dff_progress = {}
                    for cell in ('DFF_RESET', 'DFF_SET'):
                        if cell in published:
                            continue
                        receipts = row.get('foldedDffs', {}).get(cell, {})
                        stages = ('route', 'extraction', 'functional', 'measurement')
                        verified = {stage: receipts[stage] for stage in stages if stage in receipts}
                        next_stage = next((stage for stage in stages if stage not in verified), 'publication')
                        dff_progress[cell] = dict(verified=verified, nextStage=next_stage)
                    if dff_progress:
                        progress['pendingDffPublications'] = dff_progress
                if row.get('latchPhysicalStage') and 'LATCH_N' not in published:
                    from m02_7t_fold_inverter import access_directory
                    folder = access_directory(directory,args.point,'LATCH_N')/'electrical'/args.point
                    progress['pendingLatchMeasurements'] = pending_latch_measurements(folder)
                    if not progress['pendingLatchMeasurements']:
                        progress['latchAssembly'] = folded_assembly_progress(folder)
                    charge = folder/'charge/acquisition-progress.json'
                    if charge.is_file() and 'latch-charge-acquire' in progress['pendingLatchMeasurements']:
                        update = read(charge)
                        plan_file = folder/'charge/prepared.json'
                        if (update['point'] != args.point or update['plan'] != ref(plan_file)
                                or read(plan_file)['point'] != args.point):
                            raise ValueError('Charge acquisition progress belongs to another point or plan')
                        progress['reportedChargeAcquisition'] = {
                            key: update[key] for key in ('stage','eventIndex','event','method','error') if key in update
                        }
                        failure = last_charge_failure(charge.parent,read(plan_file),update)
                        if failure:
                            progress['reportedChargeAcquisition']['lastFailedAttempt'] = failure
                    constraints = folder/'constraints/acquisition.json'
                    if constraints.is_file() and 'latch-constraints' in progress['pendingLatchMeasurements']:
                        progress['pendingLatchConstraintArcs'] = pending_latch_constraint_arcs(constraints)
                print(json.dumps(progress,indent=2))
                return
            if len(candidates) != 1:
                raise ValueError('Ambiguous library admissions for '+args.point)
            handoff, = candidates
            progress = admitted_queue_progress(handoff, design_file, args.point, row['variables'])
            from m02_architecture_doe import buffer_grid_directories
            from m02_buffer_load_handoff import verify_grid_baseline
            variants = []
            for parent, candidate in buffer_grid_directories([handoff.parent], 'latch-admission.json'):
                plan = verify_grid_baseline(parent, candidate)
                variant_handoff = candidate/'latch-admission.json'
                admission_path = checked_artifact(read(variant_handoff)['admission'])
                admission = read(admission_path)
                selected = read(candidate/'platform-refs.json')
                if (admission_path != candidate/'library-admission.json'
                        or any(admission[key] != selected[key] for key in ('catalog','recipe'))):
                    raise ValueError('Buffer grid queue differs from its submitted library')
                grid = read(candidate/'request.json')['scanLibcharConfig']
                cell_spec, = grid['cells']
                catalog = read(checked_artifact(selected['catalog']))
                cell, = [entry for entry in catalog['cells'] if entry['master'] == cell_spec['name']]
                config = read(checked_artifact(cell['config']))
                template = read(checked_artifact(config['charRuntime']['bridgeTemplate']))['scanLibcharConfig']
                if (cell['function'] != 'BUF' or cell['config'] != ref(candidate/'platform-config.json')
                        or any(template[key] != grid[key] for key in ('loadFarads', 'slewSeconds'))
                        or plan['loadFarads'] != grid['loadFarads']
                        or plan.get('slewSeconds', grid['slewSeconds']) != grid['slewSeconds']):
                    raise ValueError('Buffer grid axes differ from the admitted BUF configuration')
                variants.append(dict(sourceLibrary=ref(parent/'sampled-library.json'),
                                     plan=ref(candidate/'plan.json'), loadFarads=grid['loadFarads'], slewSeconds=grid['slewSeconds'],
                                     queue=admitted_queue_progress(variant_handoff,design_file,args.point,row['variables'])))
            if variants:
                progress['bufferGridVariants'] = variants
            print(json.dumps(progress))
            return
        if args.through=='cells':
            published = rows[args.point].get('publishedCells', {})
            plan = cell_publication_plan(design_file,args.point,rows[args.point],charge_timeout,args.runtime_source)
            pending = plan['commands']
            if not pending and not published:
                raise ValueError('No individual access-cell publisher for this point')
            required = LIBRARY_CELLS
            print(json.dumps(plan,indent=2),flush=True)
            if args.execute:
                failures = {}
                attempted = set()
                while True:
                    for name, argv in pending.items():
                        attempted.add(name)
                        try:
                            subprocess.run(argv, check=True)
                        except (subprocess.CalledProcessError, OSError) as error:
                            failures[name] = str(error)
                    current = index(design_file, directory, selected_point=args.point)[args.point]
                    verified = current.get('publishedCells', {})
                    if not (required - verified.keys() - attempted):
                        break
                    # A newly verified parent can expose a publisher absent from the original plan.
                    refreshed = cell_publication_plan(design_file, args.point, current, charge_timeout, args.runtime_source)
                    pending = {cell: argv for cell, argv in refreshed['commands'].items() if cell not in attempted}
                    if not pending:
                        break
                missing = sorted(required - verified.keys())
                # Another publisher can finish a failed cell while the remaining cells run.
                recovered = [name for name in failures if name in verified and name not in published
                             and not (name == 'LATCH_N' and args.runtime_source)]
                print(json.dumps(dict(point=args.point, publishedCells=verified, recovered=recovered,
                                      missingLibraryCells=sorted(required - verified.keys()),
                                      failures=failures, missing=missing), indent=2), flush=True)
                if failures.keys() - set(recovered) or missing:
                    raise ValueError('Cell publication incomplete for ' + args.point)
            return
        with ExitStack() as stages:
            prepared_here = False
            path = args.resume_floorplan
            if path is None and discover_floorplan:
                row = rows[args.point]
                candidates = admitted_floorplans(directory,row,args.point)
                if not candidates and (args.read_placement_vacancies or args.probe_track_alignment or args.finish_track_alignment):
                    raise ValueError('No admitted floorplan exists for the selected placement snapshot')
                if not candidates:
                    # Run the normal floorplan workflow first so every cell prerequisite is preserved.
                    command(design_file,args.point,row,'floorplan',None)
                    prepare = [sys.executable,str(Path(__file__).resolve()),str(directory),
                               '--point',args.point,'--through','floorplan','--execute',*charge_timeout]
                    print(json.dumps(dict(point=args.point,seed=args.seed,prepareFloorplan=prepare,
                                          routingStageTimeoutSeconds=args.routing_stage_timeout or 21600),indent=2),flush=True)
                    if not args.execute:
                        return
                    prepared_here = True
                    stages.enter_context(collect_after_stage(directory, True))
                    subprocess.run(prepare,check=True,env=dict(os.environ,M02_PARENT_COLLECTS_RESULTS='1'))
                    candidates = admitted_floorplans(directory,index(design_file, directory, selected_point=args.point)[args.point],args.point)
                if len(candidates)==1:
                    path = candidates[0]
                else:
                    raise ValueError('Expected one admitted floorplan, found '+str(len(candidates)))
            if path:
                from m02_sampled_ibex_pairs import assigned_pairs
                path = path.resolve(strict=True)
                if path.name != 'sampled-ibex-floorplan.json' or not path.is_relative_to(directory):
                    raise ValueError('Expected a sampled floorplan handoff from this campaign')
                handoff, layout_file, pairs = assigned_pairs(path.parent)
                if (handoff['design'] != ref(design_file) or handoff['point'] != args.point
                        or handoff['variables'] != rows[args.point]['variables']
                        or args.seed not in {sample['seed'] for sample, _ in pairs}):
                    raise ValueError('Stored floorplan differs from the selected campaign point or seed')
                sample, = [sample for sample,_ in pairs if sample['seed']==args.seed]
                if args.finish_track_alignment:
                    from m02_replay_paired_detail_place import sampled_replay
                    from m02_route_sampled_alignment import resume_pair
                    manifest = sampled_replay(path.parent,args.seed,None,verify_only=True)
                    if args.standard_clock_rules:
                        from m02_paired_clock_rules import campaign_control
                        result = campaign_control(args.finish_track_alignment.resolve(strict=True),manifest,
                                                  execute=args.execute,timeout=args.routing_stage_timeout or 1800,
                                                  global_timeout=args.global_routing_timeout)
                        print(json.dumps(result,indent=2),flush=True)
                        return
                    with collect_after_stage(directory,args.execute):
                        result = resume_pair(args.finish_track_alignment.resolve(strict=True),manifest,
                                             execute=args.execute,timeout=args.routing_stage_timeout or 1800)
                    print(json.dumps(result,indent=2),flush=True)
                    return
                if args.probe_track_alignment:
                    from m02_replay_paired_detail_place import sampled_replay
                    from m02_sampled_alignment import measure
                    manifest=sampled_replay(path.parent,args.seed,None,verify_only=True)
                    inputs=read(manifest)
                    summary=dict(point=args.point,seed=args.seed,placement=ref(manifest),
                                 checkpoints={side:ref(checked_artifact(binding).parent/'cts.json')
                                              for side,binding in inputs['branches'].items()})
                    from m02_route_sampled_alignment import attempts
                    comparisons = []
                    for receipt in sorted(manifest.parent.glob('paired-alignment-*/comparison.json')):
                        previous=read(receipt)
                        if (previous['placement']==summary['placement'] and previous['point']==args.point
                                and previous['seed']==args.seed):
                            comparisons.append(dict(comparison=ref(receipt),routing={
                                side:attempts(receipt,side) for side in inputs['branches']}))
                    summary['priorAlignments']=comparisons
                    if args.execute:
                        summary['alignmentComparison']=measure(manifest,manifest.parent)
                    print(json.dumps(summary,indent=2),flush=True)
                    return
                if args.read_placement_vacancies:
                    from m02_ibex_finish_from_floorplan import checked, paired_settings
                    from m02_placement_vacancies import inspect_snapshot
                    layout = read(layout_file)
                    synthesis = checked(layout['source'])
                    inputs = read(checked(read(synthesis)['inputs']))
                    settings, expected = paired_settings(inputs,sample)
                    pair = next(config for item, config in pairs if item['seed']==args.seed)
                    branch = pair_directory(path.parent,handoff)/f'seed-{args.seed}'/'research'
                    if pair != expected or read(branch/'pair-settings.json') != dict(pair,resolved=settings):
                        raise ValueError('Research checkpoint settings differ from the assigned seed')
                    variant = checked(layout['database']).parent.relative_to(synthesis.parent/'work/results')
                    odb = branch/'work/results'/variant/'3_4_place_resized.odb'
                    executable, = [arg.split('=',1)[1] for arg in layout['command'] if arg.startswith('OPENROAD_EXE=')]
                    report = inspect_snapshot(odb,executable,[500,1000,2000],100,True)
                    print(json.dumps(dict(point=args.point,seed=args.seed,branch='research',floorplan=ref(path),
                                          placementVacancies=report),indent=2))
                    return
                if args.paired_row_placement:
                    from m02_replay_paired_detail_place import sampled_replay, sampled_routing_progress
                    summary = dict(point=args.point,seed=args.seed,stage=args.paired_row_through or 'paired-row-placement',
                                   floorplan=ref(path))
                    if not args.execute:
                        selected = pair_directory(path.parent,handoff)/f'seed-{args.seed}'
                        progress = sampled_routing_progress(selected,handoff,args.seed)
                        if progress:
                            summary['progress'] = progress
                        scheduler = paired_routing_owner(selected)
                        if scheduler:
                            summary.update(state='running',scheduler=scheduler)
                    print(json.dumps(summary),flush=True)
                    if args.execute:
                        manifest=sampled_replay(path.parent,args.seed,args.routing_stage_timeout or 240)
                        print(manifest,flush=True)
                        if args.paired_row_through:
                            from m02_finish_replayed_pair import run_pair
                            collect = args.paired_row_through == 'finish' and not prepared_here
                            with collect_after_stage(directory,collect):
                                run_pair(manifest.parent,through=args.paired_row_through,sampled=read(manifest),
                                         stage_timeout=args.routing_stage_timeout,
                                         refresh_partial=lambda: refresh_results(directory))
                    return
                operation = floorplan_resume_command(path.parent,handoff,sample,args.routing_stage_timeout)
                print(json.dumps(dict(point=args.point,seed=args.seed,floorplan=ref(path),**operation),indent=2),flush=True)
                if args.execute:
                    with collect_after_stage(directory, not prepared_here and needs_floorplan_collection(directory,args.point,args.seed,operation)):
                        execute_floorplan(path.parent,handoff,sample,args.routing_stage_timeout,operation)
                return
        if args.resume_routing:
            if args.resume_routing is True:
                args.resume_routing = collected_route_plan(directory, args.point, args.seed)
            refresh = args.finish_d_guides or not (args.preview_gds or args.reset_d_routing_view or args.capture_detail_snapshots)
            with collect_after_stage(directory, args.execute and refresh):
                resume_routing(design_file,args.point,rows[args.point],args.seed,args.resume_routing,args.execute,args.preview_gds,
                               args.routing_stage_timeout or 21600, args.reset_d_routing_view,args.regenerate_d_guides,args.detail_d_guides,args.preview_d_detail_gds,args.finish_d_guides,
                               **(dict(marker_attempt=args.read_marker_connections,marker_net=args.marker_net) if args.read_marker_connections else {}),
                               **(dict(snapshot_side=args.capture_detail_snapshots) if args.capture_detail_snapshots else {}),
                               **(dict(finish_receiver=args.finish_receiver_capture) if args.finish_receiver_capture else {}),
                               **(dict(receiver_trial=args.receiver_placement_trial) if args.receiver_placement_trial else {}),
                               **(dict(restart_snapshot=args.restart_detail_snapshot) if args.restart_detail_snapshot else {}))
            return
        argv=command(design_file,args.point,rows[args.point],args.through,
                     args.runtime_source.resolve(strict=True) if args.runtime_source else None)
    except ValueError as error:
        parser.exit(2,str(error)+'\n')
    if workflow == 'baseline' or args.through in ('latch-charge-acquire','latch-contact-charge-acquire'):
        argv.extend(charge_timeout)
    if args.through in ('latch-constraints','latch-charge-acquire','latch-contact-constraints','latch-contact-charge-acquire') and Path(argv[1]).name == 'm02_sampled_sequential_pv.py':
        # The sampled worker verifies the GDS, extraction and functional handoff in order.
        print(json.dumps(dict(point=args.point, command=argv, prerequisites=[]), indent=2), flush=True)
        if args.execute:
            subprocess.run(argv, check=True)
        return
    if (args.through=='latch-constraints' and workflow=='dual-routed' and not args.read_constraint_progress
            and Path(argv[1]).name=='m02_sample_routed_latch_constraints.py' and Path(argv[-2]).is_file()):
        # The constraint worker checks the prepared handoff against the selected extraction and model.
        # It can consume this input while the leakage worker still owns its measurement lock.
        print(json.dumps(dict(point=args.point,command=argv,preparedConstraintInputs=ref(Path(argv[-2])),
                              prerequisites=[]),indent=2),flush=True)
        if args.execute:
            subprocess.run(argv,check=True)
        return
    if args.read_constraint_progress:
        if Path(argv[1]).name not in ('m02_sample_routed_latch_constraints.py','m02_sample_latch.py'):
            parser.error('The constraint inputs for this point have not yet been prepared')
        subprocess.run([*argv,'--read-progress'],check=True)
        return
    if args.read_charge_progress:
        options = ['--include-energy'] if args.include_energy else []
        subprocess.run([*argv,'--read-progress',*options],check=True)
        return
    if args.through=='latch-leakage' and rows[args.point]['workflow']=='baseline':
        if args.diagnose_latch_gate or args.diagnose_latch_step or args.latch_leakage_state not in (None,'all'):
            parser.error('The baseline latch measures all six leakage states together. Use --through latch-leakage.')
        print(json.dumps(dict(point=args.point,command=argv),indent=2),flush=True)
        if args.execute:
            subprocess.run(argv,check=True)
        return
    if args.latch_leakage_state or args.diagnose_latch_gate:
        if args.diagnose_latch_gate:
            argv.extend(['--diagnose-gate',args.diagnose_latch_gate])
        else:
            argv.extend(['--acquire-state',args.latch_leakage_state])
        print(json.dumps(dict(point=args.point,command=argv),indent=2),flush=True)
        if args.execute:
            subprocess.run(argv,check=True)
        return
    if args.diagnose_latch_step:
        argv.extend(['--diagnose-step',str(args.diagnose_latch_step.resolve(strict=True))])
        print(json.dumps(dict(point=args.point,command=argv),indent=2),flush=True)
        if args.execute:
            subprocess.run(argv,check=True)
        return
    if args.seed is not None:
        argv.extend(['--seed',str(args.seed)])
    if native_route and args.routing_stage_timeout is not None:
        argv.extend(['--timeout-seconds',str(args.routing_stage_timeout)])
    if args.nand2_outer_nmos_pairs:
        argv.append('--outer-nmos-pairs')
    if args.nand2_gap_columns:
        argv.extend(['--gap-columns',*map(str,sorted(args.nand2_gap_columns))])
    if args.nand2_internal_gaps:
        argv.append('--internal-gaps')
    if args.nand2_pad_edges:
        argv.append('--pad-edges')
    if args.nand2_staged_routing:
        argv.append('--staged-routing')
    if args.nand2_standard_fixed_plan:
        argv.append('--standard-fixed-plan')
    if args.nand2_alternate_pmos_fingers:
        argv.append('--alternate-pmos-fingers')
    if args.nand2_share_series_diffusion:
        argv.append('--share-series-diffusion')
    if args.nand2_row_offset_columns is not None:
        argv.extend(['--row-offset-columns',str(args.nand2_row_offset_columns)])
    if args.nand2_solver_timeout_ms is not None:
        argv.extend(['--solver-timeout-ms',str(args.nand2_solver_timeout_ms)])
    prerequisites = []
    contact_measurements = []
    row = rows[args.point]
    if args.assemble_available and args.execute:
        folder = Path(argv[-1])
        required_inputs = ('timing/timing-domain.json','leakage/receipt.json','charge/acquisition-readback.json')
        pending = [name for name in required_inputs if not (folder/name).is_file()]
        if pending:
            print(json.dumps(dict(point=args.point,status='awaiting-measurements',pendingInputs=pending,
                                  eligibleForFlow=False)),flush=True)
            parser.exit(2)
    if args.through=='latch-assemble' and not args.assemble_available:
        folder=Path(argv[-1])
        for stage in pending_latch_measurements(folder):
            prerequisites.append([sys.executable,str(Path(__file__).resolve()),str(directory),
                                      '--point',args.point,'--through',stage,'--execute',
                                      *(charge_timeout if stage=='latch-charge-acquire' else [])])
        argv.append('--require-complete')
    if args.through == 'nand2-native-route':
        from m02_interdigit_route_readback import previous_route_result
        previous = previous_route_result(Path(argv[2]),row['variables']['cell_height_tracks'],
                                         args.nand2_row_offset_columns,args.nand2_solver_timeout_ms,args.nand2_share_series_diffusion,
                                         **(dict(alternate_pmos=True) if args.nand2_alternate_pmos_fingers else {}),
                                         **(dict(staged=True) if args.nand2_staged_routing else {}),
                                         **(dict(standard_fixed_plan=True) if args.nand2_standard_fixed_plan else {}),
                                         **(dict(spread_pairs=True) if args.nand2_outer_nmos_pairs else {}),
                                         **(dict(gap_columns=args.nand2_gap_columns) if args.nand2_gap_columns else {}),
                                         **(dict(internal_gaps=True) if args.nand2_internal_gaps else {}),
                                         **(dict(pad_edges=True) if args.nand2_pad_edges else {}))
        if previous:
            if previous.get('status') == 'solver-proved-infeasible':
                print(json.dumps(dict(point=args.point,reusedSolverRejection=previous,eligibleForFlow=False),indent=2),flush=True)
                if args.execute:
                    parser.exit(2,'The configured routing formulation was verified infeasible.\n')
                return
            routed = 'routedGds' in previous
            key = 'reusedRoutedGds' if routed else 'reusedGeometryRejection'
            print(json.dumps(dict(point=args.point,eligibleForFlow=False,**{key:previous}),indent=2),flush=True)
            if args.execute and not routed:
                parser.exit(load(previous['execution'])['returnCode'],'Native placement geometry was already rejected before solver entry.\n')
            return
    if args.through in ('nand2-native-route','nand2-route-readback'):
        prerequisites.append(command(design_file,args.point,row,'nand2-placement',None))
    phase=row.get('variables',{}).get('pin_offset_phase',1)
    phase_zero_stages=('phase-zero-sequential-function','sequential-function','reset-prepare','set-prepare',
                      'reset-measure','set-measure','reset-publish','set-publish','latch-timing','latch-leakage',
                      'latch-charge','latch-charge-acquire','latch-constraints','latch-publish')
    folded_measurement = bool(row.get('latchPhysicalStage')) and args.through in ('latch-charge','latch-charge-acquire','latch-constraints','latch-publish')
    folded_dff=bool(row.get('latchPhysicalStage')) and args.through in ('reset-prepare','set-prepare','reset-measure','set-measure','reset-publish','set-publish')
    if folded_dff:
        kind=args.through.split('-')[0]
        if not row.get('foldedDffs',{}).get('DFF_'+kind.upper(),{}).get('functional'):
            prerequisites.append(command(design_file,args.point,row,kind+'-access-function',None))
        if args.through.endswith('-publish') and not row.get('foldedDffs',{}).get('DFF_'+kind.upper(),{}).get('measurement'):
            prerequisites.append(command(design_file,args.point,row,kind+'-measure',None))
    elif folded_measurement and args.through=='latch-publish':
        prerequisites.append([sys.executable,str(Path(__file__).resolve()),str(directory),'--point',args.point,
                              '--through','latch-assemble','--execute',*charge_timeout])
    elif folded_measurement:
        # Both acquisition workers validate the archived extraction and replay the functional waveform.
        archived = (args.through in ('latch-charge-acquire','latch-constraints')
                    and Path(argv[3]).is_file() and Path(argv[3]).with_name('extracted-latch.json').is_file())
        if not archived:
            prerequisites.append(command(design_file,args.point,row,'latch-access-function',None))
        if args.through=='latch-charge':
            prerequisites.append(command(design_file,args.point,row,'latch-charge-acquire',None))
    elif phase==0 and row['workflow']!='baseline' and args.through in phase_zero_stages:
        prerequisites.append(command(design_file,args.point,row,'phase-zero-sequential-layouts',None))
    required = set()
    if (row['workflow']=='dual-routed' or row.get('latchPhysicalStage')) and args.through in ('library','floorplan','ibex'):
        required = LIBRARY_CELLS
        if required.difference(row.get('publishedCells', {})):
            publish = [sys.executable, str(Path(__file__).resolve()), str(directory),
                       '--point', args.point, '--through', 'cells', '--execute', *charge_timeout]
            if args.runtime_source and 'LATCH_N' not in row.get('publishedCells', {}):
                publish.extend(['--runtime-source', str(args.runtime_source.resolve(strict=True))])
            prerequisites.append(publish)
    if (args.through in ('floorplan', 'ibex') and row.get('variables', {}).get('tx_arrangement') == 'interdigit'
            and LIBRARY_CELLS.difference(row.get('publishedCells', {}))):
        if args.runtime_source:
            parser.error('Sampled publications require their point-specific measured model and runtime')
        required = LIBRARY_CELLS
        prerequisites.append([sys.executable, str(Path(__file__).resolve()), str(directory),
                              '--point', args.point, '--through', 'library', '--execute', *charge_timeout])
    if args.through == 'library' and row.get('variables', {}).get('tx_arrangement') == 'interdigit':
        published = sorted(LIBRARY_CELLS.intersection(row.get('publishedCells', {})))
        missing = LIBRARY_CELLS.difference(published)
        if missing and (missing != {'LATCH_N'} or not contact_latch_functions(args.point, row)):
            if args.runtime_source:
                parser.error('Sampled publications require their point-specific measured model and runtime')
            plan = sampled_physical_plan(row, published)
            plan.update(verifiedCellPublications=published, missingCellPublications=sorted(missing))
            print(json.dumps(dict(point=args.point, cellPrerequisites=plan, libraryCommand=argv)), flush=True)
            if not args.execute:
                return
            entry = [sys.executable, str(Path(__file__).resolve()), str(directory),
                     '--execute', '--point', args.point, '--through']
            errors = advance_sampled_cells(directory, design_file, args.point, plan, entry,
                                           dict(os.environ, M02_PARENT_COLLECTS_RESULTS='1'), charge_timeout)
            if errors:
                parser.exit(2, json.dumps(errors) + '\n')
            current = index(design_file, directory, selected_point=args.point)[args.point]
            missing = LIBRARY_CELLS.difference(current.get('publishedCells', {}))
            if missing:
                parser.exit(2, 'Missing cell publications: ' + ', '.join(sorted(missing)) + '\n')
            argv = command(design_file, args.point, current, 'library', None)
    if (row.get('variables',{}).get('tx_arrangement')=='interdigit' and (args.through=='latch-contact-publish'
            or (args.through=='library' and LIBRARY_CELLS.difference(row.get('publishedCells',{}))=={'LATCH_N'}))):
        captures=contact_latch_functions(args.point,row)
        if len(captures)>1:
            parser.error('Multiple measured contact layouts for the same point')
        if args.runtime_source:
            parser.error('Sampled latch publication requires its measured model and runtime')
        if not captures and args.through=='latch-contact-publish':
            bootstrap=command(design_file,args.point,row,'latch-contact-function',None)
            print(json.dumps(dict(point=args.point,contactFunctionCommand=bootstrap,
                                  nextStage='latch-contact-publish'),indent=2),flush=True)
            if not args.execute:
                return
            subprocess.run(bootstrap,check=True)
            captures=contact_latch_functions(args.point,row)
            if len(captures)!=1:
                parser.exit(2,'Expected one verified contact layout after function verification\n')
            argv=command(design_file,args.point,row,args.through,None)
        if captures:
            folder=captures[0].parent
            pending=contact_latch_measurement_stages(folder)
            steps=[*pending,'latch-contact-assemble']
            if args.through=='library':
                steps.append('latch-contact-publish')
                required=LIBRARY_CELLS
            for step in steps:
                cmd=command(design_file,args.point,row,step,None)
                if step=='latch-contact-charge-acquire':
                    cmd.extend(charge_timeout)
                if step in pending:
                    contact_measurements.append(cmd)
                prerequisites.append(cmd)
    print(json.dumps(dict(point=args.point,**row,command=argv,prerequisites=prerequisites),indent=2),flush=True)
    if args.execute:
        failed_measurements = {}
        if args.through == 'latch-assemble' and prerequisites:
            failed_measurements = run_folded_latch_measurements(folder,prerequisites)
        else:
            for prerequisite in prerequisites:
                if prerequisite in contact_measurements:
                    if prerequisite == contact_measurements[0]:
                        failed_measurements = run_folded_latch_measurements(folder, contact_measurements)
                        if failed_measurements:
                            break
                    continue
                subprocess.run(prerequisite, check=True)
        if native_route or args.through=='buf-native-route':
            run = subprocess.run(argv)
            if run.returncode:
                parser.exit(run.returncode if run.returncode > 0 else 128 - run.returncode)
            return
        if failed_measurements:
            parser.exit(1, 'Incomplete latch measurements: ' + json.dumps(failed_measurements) + '\n')
        if required and prerequisites:
            missing = required.difference(index(design_file, directory, selected_point=args.point)[args.point].get('publishedCells', {}))
            if missing:
                parser.exit(2, 'Missing cell publications: ' + ', '.join(sorted(missing)) + '\n')
        if not folded_measurement and row['workflow'] not in ('routed','baseline') and args.through in ('latch-timing','latch-leakage','latch-charge','latch-charge-acquire','latch-constraints','latch-publish'):
            functional=command(design_file,args.point,rows[args.point],'sequential-function',None)
            subprocess.run([*functional,'--master','research_hierarchical_latch'],check=True)
            if args.through not in ('latch-timing','latch-charge-acquire'):
                subprocess.run([*functional,'--master','research_nand_dff_reset_v1'],check=True)
                subprocess.run(command(design_file,args.point,rows[args.point],'reset-prepare',None),check=True)
                if args.through=='latch-constraints':
                    leakage=command(design_file,args.point,rows[args.point],'latch-leakage',None)
                    subprocess.run([*leakage,'--prepare-only'],check=True)
                else:
                    subprocess.run(command(design_file,args.point,rows[args.point],'latch-timing',None),check=True)
                    if args.through=='latch-charge':
                        subprocess.run(command(design_file,args.point,row,'latch-charge-acquire',None),check=True)
                        subprocess.run(command(design_file,args.point,row,'latch-leakage',None),check=True)
                    if args.through=='latch-publish':
                        measurements = {stage: command(design_file,args.point,row,stage,None)
                                        for stage in ('latch-charge-acquire','latch-leakage','latch-charge','latch-constraints')}
                        measurements['latch-charge-acquire'].extend(charge_timeout)
                        failed = run_dual_latch_measurements(measurements)
                        if failed:
                            parser.exit(1,'Incomplete latch measurements: '+json.dumps(failed)+'\n')
                        subprocess.run([sys.executable,directory/'m02-48-cell-access/prepare-windowed-layouts.py',
                                        directory/'m02-dual-sequential-v1'/platform_folder(phase),'--dual-access','--phase',str(phase)],check=True)
        if not folded_dff and args.through in ('reset-prepare','set-prepare','reset-measure','set-measure','reset-publish','set-publish'):
            kind=args.through.split('-')[0]
            prerequisite=command(design_file,args.point,rows[args.point],'sequential-function',None)
            subprocess.run([*prerequisite,'--master',f'research_nand_dff_{kind}_v1'],check=True)
            if args.through.endswith('-publish'):
                subprocess.run(command(design_file,args.point,rows[args.point],kind+'-measure',None),check=True)
                subprocess.run([sys.executable,directory/'m02-48-cell-access/prepare-windowed-layouts.py',
                                directory/'m02-dual-sequential-v1'/platform_folder(phase),'--dual-access','--phase',str(phase)],check=True)
        with collect_after_stage(directory, args.through in ('library','floorplan','ibex')):
            subprocess.run(argv,check=True)


if __name__=='__main__':
    main()
