"""Publish the measured folded 7T inverter via the normal platform workflow."""
import fcntl
import os
from pathlib import Path
from m02_7t_fold_inverter import access_directory
import subprocess
import sys
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref, save
from m02_ibex_finish_from_floorplan import checked
from m02_archive_runtime_catalog import reuse_inventory
from m02_access_platform_publication import verify_platform_run
from retained_routed_cell import materialize

tools=Path(__file__).resolve().parent


def folded_latch_publication(out, point, entry, catalog, assembly, manifest, design, *, execute):
    from m02_verify_latch_publication import check

    target = out/'publication.json'
    producer = checked(assembly['producerManifest']).parent
    request = load(manifest['inputRequest'])
    selected, = [row for row in load(catalog)['cells'] if row['id']==entry['id']]
    if selected!=entry or entry['function']!='LATCH_N':
        raise ValueError('Catalog differs from the selected latch')
    if (assembly['point'] != point or assembly['inputs'] != request or assembly['failedArcs']
            or load(entry['config'])['charRuntime']['bridgeTemplate'] != manifest['inputRequest']):
        raise ValueError('Folded latch publication differs from measured assembly')
    record = publication_workflow(out, point, entry, catalog, design, execute)
    stored = read(target) if target.is_file() else None
    verified = check(record.parent, producer)
    check_file = record.parent.parent/'published-check.json'
    if target.is_file():
        if (read(check_file) != verified or stored != dict(catalog=catalog,entry=entry,workflow=ref(record),
                verified=ref(check_file),producerManifest=assembly['producerManifest'])):
            raise ValueError('Stored publication differs from the measured latch')
    else:
        save(target,dict(catalog=catalog,entry=entry,workflow=ref(record),
                         verified=save(check_file,verified),producerManifest=assembly['producerManifest']))
    return ref(target)


def publication_workflow(out, point, entry, catalog, design, execute):
    from m02_platform_environment import platform_env
    target = out/'publication.json'
    if target.is_file():
        record = checked(read(target)['workflow'])
    elif execute:
        attempt = 1
        while (out/f'attempt-{attempt}').exists():
            record = out/f'attempt-{attempt}'/'workflow/receipt.json'
            if record.is_file():
                previous=read(record)
                if (previous['workflow']['status']=='awaiting-qualification' and previous['catalog']==catalog
                        and previous['design']==design and previous['cell']==entry['id'] and previous['pointId']==point):
                    break
            attempt += 1
        else:
            work = out/f'attempt-{attempt}'/'workflow'
            work.mkdir(parents=True)
            env = dict(platform_env(), M02_STANDALONE_CATALOG=catalog['path'], M02_CELL=entry['id'],
                       M02_CELL_POINT=point, M02_CELL_DESIGN=design['path'], M02_KEEP_WORK='1',
                       M02_CELL_WORKFLOW_OUT=str(work))
            subprocess.run(['node','--import','tsx',str(tools/'run-real-cell-workflow.mjs')],
                           env=env,cwd=tools.parents[1],check=True)
            record = work/'receipt.json'
    else:
        raise ValueError('Missing folded sequential publication')
    actual = read(record)
    if (actual['design'] != design or actual['pointId'] != point or actual['catalog'] != catalog or actual['cell'] != entry['id']
            or actual['identity']['variables'] != next(p['variables'] for p in load(design)['points'] if p['pointId']==point)):
        raise ValueError('Workflow used a different cell or coordinate')
    return record


def folded_dff_publication(out, point, entry, catalog, measured, design, execute):
    import runpy
    manifest = load(measured['producer'])
    selected, = [cell for cell in load(catalog)['cells'] if cell['id'] == entry['id']]
    if (selected != entry or selected['function'] != measured['function'] or measured['point'] != point
            or manifest['inputRequest'] != measured['request']
            or load(entry['config'])['charRuntime']['bridgeTemplate'] != measured['request']):
        raise ValueError('Catalog differs from measured DFF')
    record = publication_workflow(out, point, entry, catalog, design, execute)
    validation = out/'measured'
    if execute:
        validation.mkdir(exist_ok=True)
    for name, target in [('request.json', checked(measured['request'])), ('producer', checked(measured['producer']).parent)]:
        link = validation/name
        if execute and not link.exists():
            link.symlink_to(target)
        if link.resolve(strict=True) != target:
            raise ValueError('Stored verification input differs from measured DFF')
    checker = tools.parents[1]/'evidence/acg-m02-7t-dff-extracted-v1/check-published.py'
    verified = runpy.run_path(str(checker))['check'](record.parent, validation)
    proof = record.parent.parent/'published-check.json'
    publication = out/'publication.json'
    if publication.is_file():
        if read(proof) != verified:
            raise ValueError('Stored DFF readback differs from platform artifacts')
    else:
        save(proof, verified)
    result = dict(catalog=catalog, entry=entry, workflow=ref(record), verified=ref(proof), producerManifest=measured['producer'])
    if publication.is_file():
        if read(publication) != result:
            raise ValueError('Stored DFF publication differs from measurement')
    else:
        save(publication, result)
    return ref(publication)


def replay_folded_static(out,entry,run,artifacts,result):
    import runpy
    campaign = checked(result['design']).parent
    archive = campaign/'m02-dual-ties-v1'
    sys.path.insert(0,str(archive))
    original, details = runpy.run_path(str(archive/'publish.py'))['replay_static'](out,entry,run,artifacts,result)
    return replay_static_extraction(out,entry,run,artifacts,result,original,details,
                                    require_network='inputLvsDatabase' in load(result['extraction']))


class StaticNetworkMismatch(ValueError):
    pass


def replay_static_extraction(out,entry,run,artifacts,result,original,details,*,require_network=False):
    import json
    import runpy
    campaign = checked(result['design']).parent
    actual = read(artifacts['characterization'])
    if not require_network and all(original['kpi_snapshot'][key]==actual['kpi_snapshot'][key] for key in ('directMetrics','libcharxMetrics')):
        return original, details
    from m02_kpex_network import network
    stage=runpy.run_path(str(campaign/'m02-30-dual-nand-v1/characterize.py'))['stage']
    from m02_replay_static_ties import verify_static
    request = read(checked(result['result']).parents[1]/'request.json')
    source = network(checked(request['extractedNetlist']))
    netlist = ref(artifacts['extractedNetlist'])
    extract = ref(artifacts['extractionEvidence'])
    published = network(checked(netlist))
    evidence = load(extract)
    same_network=source[:2]==published[:2]
    if not same_network:
        from m02_kpex_equivalence import equivalent
        same_network=equivalent(checked(request['extractedNetlist']),checked(netlist))
    if (evidence['status']!='PASS'
            or evidence['gdsSha256']!=request['gds']['sha256'] or evidence['extractedNetlistSha256']!=netlist['sha256']):
        raise ValueError('Static platform extraction differs from sampled geometry')
    if not same_network:
        from m02_rc_endpoint_diagnosis import mismatch_summary
        reason = mismatch_summary(checked(request['extractedNetlist']), checked(netlist))
        raise StaticNetworkMismatch(f'Static platform extraction differs from sampled geometry ({reason})')
    request.update(extractedNetlist=netlist,extractionEvidence=extract)
    cell, = request['scanLibcharConfig']['cells']
    cell['netlist']=netlist
    runtime=load(entry['config'])['charRuntime']
    work=Path(run['storageRoot'])/'jobs'/run['workflow']['stages'][-1]['job']['id']/'work/static-runtime'
    producer=ref(work/'acg_cellgen/static_char.py')
    repeated=stage(out,'published-static-pex',request,runtime['charInterpreter'],producer,'result.json',180)
    measured=read(repeated)
    if (not measured['accepted'] or measured['code']!='PASS' or measured['artifacts']['extractedNetlist']!=netlist
            or json.loads(measured['artifacts']['characterizationConditionsCanonicalJson']) !=
               json.loads(actual['artifacts']['characterizationConditionsCanonicalJson'])):
        raise ValueError('Replayed static measurement uses different inputs or conditions')
    kernel=dict(bridge=ref(work/'acg_cellgen/char_bridge.py'),scanLibchar=ref(work/'dtco/scan_libchar.py'))
    verify_static(ref(repeated),measured['artifacts']['scanLibcharLiberty'],entry['master'],kernel=kernel)
    details.update(publishedExtractionReplay=ref(repeated),publishedCharacterization=ref(artifacts['characterization']),
                   comparedNodes=published[3],comparedParasitics=sum(published[1].values()))
    return measured, details


def expose_verified_publication(published, canonical):
    canonical.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=canonical.parent) as temp:
        snapshot=Path(temp)/'publication.json'
        snapshot.write_bytes(published.read_bytes())
        try:
            os.link(snapshot,canonical)
        except FileExistsError:
            if canonical.read_bytes()!=snapshot.read_bytes():
                raise ValueError('A different inverter publication already exists')


def publish(campaign, point, function='INV', **options):
    try:
        return publish_selected(campaign,point,function,**options)
    except StaticNetworkMismatch:
        tie = options.get('tie_root')
        from m02_remeasure_reduced_static import prepare_reduced_static, static_workspace
        if tie is None:
            raise
        selected = static_workspace(tie, point)
        if (selected == tie/'physical-merge-v1'
                or (selected/'platform'/point/'verified-window-profile/publication.json').exists()):
            raise
        source = read(tie/'electrical'/point/'receipt.json')
        if 'capacitanceReduction' in load(source['extraction']):
            raise
        prepare_reduced_static(campaign,tie,point)
    return publish_selected(campaign,point,function,**options)


def publish_selected(campaign,point,function='INV',*,composed_root=None,buffer_root=None,tie_root=None,inverter_root=None,trigger_measurement=None,latch_function=None):
    if trigger_measurement:
        from m02_sampled_trigger_publication import measured as sampled_measurement
        measured_dff,result,producer_manifest,trigger_proof=sampled_measurement(campaign,point,function,trigger_measurement)
        trigger_layout=checked(result['route']).parent
    else:
        trigger_layout=None
    latch_layout=None
    if latch_function:
        from m02_sample_routed_latch_timing import selected
        if function!='LATCH_N':
            raise ValueError('Contact latch publication requires LATCH_N')
        sampled,_,_=selected(point,latch_function)
        latch_layout=checked(sampled['route']).parent
        access=read(latch_function.parent/'contact-route.json')['access']
        source=load(load(access)['inputs'][0])['sourceProvenance']
        geometry=checked(load(source['physical'])['route'])
        layout_record=read(geometry.parent.parent/'detailed-route.json')
        inv=checked(layout_record['parentRoutes']['inv']).parent
        schematic=ref(inv/'latch-source'/point/'schematic-latch.json')
        parent=read(inv/'platform'/point/'verified-window-profile/publication.json')
        if (load(schematic)['reference']['sha256']!=load(sampled['physical'])['source']['sha256']
                or load(parent['workflow'])['pointId']!=point or parent['entry']['function']!='INV'
                or sampled['design']!=ref(campaign/'sampled-cell-identities.json')):
            raise ValueError('Latch characterization belongs to another source or point')
        latch_proof=dict(schematic=schematic,inverterConfig=parent['entry']['config'],physical=sampled['physical'],access=access)
    layout=latch_layout or trigger_layout or inverter_root or tie_root or buffer_root or composed_root or access_directory(campaign,point,function)
    metric_count=20 if function=='NAND2' else 10
    is_dff = function in ('DFF_RESET','DFF_SET')
    if function in ('TIEHI','TIELO'):
        replay_metrics=replay_folded_static
        metric_count=1
    elif function!='LATCH_N' and not is_dff:
        sys.path.insert(0,str(campaign/'m02-30-dual-nand-v1'))
        from replay_extraction import replay as replay_metrics
    workspace=layout
    if inverter_root or composed_root:
        from m02_interdigit_composed_access import derived_inverter_workspace, electrical_workspace, bind_composed_extraction
        variables, = [r['variables'] for r in read(campaign/'sampled-cell-identities.json')['points'] if r['pointId']==point]
        workspace=derived_inverter_workspace(layout,variables,point) if inverter_root else electrical_workspace(layout,variables,point)
    pair=buffer_root is not None and 'bufferPair' in load(read(layout/'physical.json')['plan'])
    if pair:
        workspace=layout/'kpex-full-rc-v1'
    if tie_root:
        from m02_remeasure_reduced_static import static_workspace
        workspace = static_workspace(layout, point)
    reduced_static = bool(tie_root and workspace != layout)
    measured=workspace/'electrical'/point/'receipt.json'
    if function=='LATCH_N':
        measurement=latch_function.parent if latch_function else measured.parent
        if latch_function and not (measurement/'assembly.json').is_file():
            required=('timing/timing-domain.json','leakage/receipt.json','charge/acquisition-readback.json','constraints/acquisition.json')
            missing=[name for name in required if not (measurement/name).is_file()]
            raise ValueError('Awaiting latch assembly: '+(', '.join(missing) if missing else 'run latch-contact-assemble'))
        assembly=read(measurement/'assembly.json')
        if latch_function and (assembly['result']['missing'] or assembly['failedArcs'] or 'producerManifest' not in assembly):
            raise ValueError('Latch assembly lacks verified timing, charge or constraint evidence')
        producer_manifest=load(assembly['producerManifest'])
        result=dict(read(measurement/'extracted-latch.json'),liberties=[producer_manifest['outputs']['liberty']])
        if latch_function:
            if (assembly['point']!=point or assembly['result']['missing'] or assembly['failedArcs']
                    or assembly['inputs']['sourceProvenance']['routedAccess']!=access):
                raise ValueError('Latch assembly is incomplete or belongs to another contact layout')
            result['route']=sampled['route']
    elif is_dff and not trigger_measurement:
        from m02_folded_dff_characterization import measured_receipt
        directory=measured.parent
        receipt=layout/'characterization'/point/'receipt.json'
        measured_dff=load(measured_receipt(receipt,point,function,ref(directory/'extracted-dff.json'),
                                           ref(directory/'functional.json'),replay_timing=True))
        producer_manifest=load(measured_dff['producer'])
        result=dict(read(directory/'extracted-dff.json'),liberties=[producer_manifest['outputs']['liberty']])
    elif not trigger_measurement:
        result=read(measured)
    route=load(result['route'])
    physical=load(route['source'])
    design=load(result['design'])
    catalog=load(design['catalog'])
    height=result['variables']['cell_height_tracks']
    arrangement=result['variables']['tx_arrangement']
    if composed_root and ((function,arrangement)!=('NAND2','interdigit') or height not in (7,9) or load(physical['lefEvidence'])['siteHeightNm']!=300*height or result['variables']['pin_access_count'] not in (1,2) or result['variables']['pin_offset_phase'] not in (0,1)):
        raise ValueError('Unexpected composed NAND2 publication scope')
    orig,=[c for c in catalog['cells'] if c['height']==height and c['function']==function]
    cfg=load(orig['config'])
    if workspace!=layout:
        if reduced_static:
            from m02_interdigit_composed_access import bind_full_rc
            runtime_dir = 'm02-physical-merge-runtime-v1' if workspace == layout/'physical-merge-v1' else 'm02-reduced-db-runtime-v1'
            bind_full_rc(cfg['charRuntime'],campaign/runtime_dir)
        elif pair or inverter_root:
            from m02_interdigit_buffer_pair import bind_pair_extraction
            bind_pair_extraction(campaign,cfg['charRuntime'])
        else:
            bind_composed_extraction(campaign,cfg['charRuntime'])
        cfg['assets']['pexDriver']=cfg['charRuntime']['pexDriver']
    if pair:
        from m02_interdigit_buffer_pair import verify_pair
        plan=load(physical['plan'])
        verify_pair(layout,campaign/'sampled-cell-identities.json',design,result['variables'],route,physical,plan)
        final=load(plan['bufferPair'])
        parent=checked(final['route']).parent
        donor_ref=read(parent/'platform'/point/'verified-window-profile/publication.json')['entry']['config']
        donor=load(donor_ref)['cell']
        if (function!='BUF' or result['point']!=point or result['route']!=ref(layout/'route.json')
                or donor['gds']!=load(load(final['route'])['source'])['gds'] or donor['netlist']['sha256']!=final['source']['sha256']):
            raise ValueError('Buffer pair requires its sampled published inverter')
    elif buffer_root:
        if composed_root or (function,height,arrangement)!=('BUF',9,'interdigit'):
            raise ValueError('Expected an isolated interdigit buffer')
        from m02_7t_fold_inverter_measure import verify_buffer_layout_point
        source_plan=load(physical['plan'])
        verify_buffer_layout_point(campaign/'sampled-cell-identities.json',source_plan,physical,point)
        final_gds=checked(physical['gds'])
        final_pv=read(final_gds.parent/'physical.json')
        native=load(final_pv['route'])
        source=checked(native['inputs'][3])
        variant=read(source.parent/'source.json')
        placement=load(native['inputs'][4])
        gates=[v['gate'] for v in placement['grid']['rows'][0]['pmos'] if v['name']!='dummy']
        if (variant['variant']!=ref(source) or variant['formalCatalogMember'] is not False
                or checked(variant['original']).read_bytes()!=checked(load(cfg['nativeProfile'])['generation']['netlist']).read_bytes()
                or gates!=['net_1','A','net_1','A'] or native['routedGds']['stream']!=source_plan['source']['gds']
                or final_pv['gds']!=physical['gds'] or not final_pv['physicalPass']
                or final_pv['summary']!=physical['pv'] or result['route']!=ref(layout/'route.json')):
            raise ValueError('Width variant or interdigit route provenance differs')
    if tie_root:
        if composed_root or buffer_root or function not in ('TIEHI','TIELO') or height not in (7,9) or arrangement!='interdigit':
            raise ValueError('Unexpected constant publication scope')
        plan=load(physical['plan'])
        constant=load(plan['constant'])
        parent=checked(constant['route'])
        parent_workspace=parent.parent/'kpex-full-rc-v1' if 'bufferPair' in load(read(parent)['plan']) else parent.parent
        buffer_config=read(parent_workspace/'platform'/point/'verified-window-profile/publication.json')['entry']['config']
        donor=load(buffer_config)
        if (result['point']!=point or result['route']!=ref(layout/'route.json') or plan['constant']!=ref(layout.parent/'physical.json')
                or physical['pv']!=constant['summary'] or physical['gds']!=constant['gds']
                or read(parent)['gds']!=donor['cell']['gds'] or checked(constant['source']).read_bytes()!=checked(donor['cell']['netlist']).read_bytes()):
            raise ValueError('Constant does not derive from the sampled buffer')
    if inverter_root:
        from m02_7t_fold_inverter_measure import verify_derived_inverter
        from m02_interdigit_composed_access import electrical_workspace, bind_composed_extraction
        plan=load(physical['plan'])
        _,parent=verify_derived_inverter(layout,campaign/'sampled-cell-identities.json',design,result['variables'],route,physical,plan)
        donor_workspace=electrical_workspace(parent,result['variables'],point)
        if donor_workspace!=parent:
            bind_composed_extraction(campaign,cfg['charRuntime'])
            cfg['assets']['pexDriver']=cfg['charRuntime']['pexDriver']
        donor_ref=read(donor_workspace/'platform'/point/'verified-window-profile/publication.json')['entry']['config']
        donor=load(donor_ref)['cell']
        original=load(plan['inverter'])
        if (function!='INV' or result['point']!=point or result['route']!=ref(layout/'route.json')
                or donor['gds']!=load(original['route'])['gds'] or donor['netlist']['sha256']!=original['source']['sha256']):
            raise ValueError('Derived inverter requires its sampled published NAND')
    interdigit_layout = bool(composed_root or buffer_root or tie_root or inverter_root or trigger_measurement or latch_function)
    meta={k:orig[k] for k in ('master','subckt','height','charCategory')}
    count=result['variables']['pin_access_count']
    phase=result['variables']['pin_offset_phase']
    evidence_path=checked(physical['lefEvidence'])
    lef_request=read(evidence_path.parent/('request.json' if buffer_root or tie_root or inverter_root or trigger_measurement or latch_function else 'lef-request.json'))
    meta['master']=read(evidence_path)['topcell']
    if interdigit_layout:
        meta['subckt']=lef_request['subckt']
    cell=dict(**meta,gds=physical['gds'],lef=physical['lef'],pv=physical['pv'],
              lefEvidence=ref(evidence_path),netlist=ref(Path(lef_request['netlist'])),
              extractionEvidence=result['extraction'],pex=ref(checked(result['extraction']).parent/'extracted.rc.spice'),
              liberty=result['liberties'][0])
    if is_dff:
        schematic=load(measured_dff['request'])['netlist']
        if checked(schematic).read_bytes()!=checked(cell['netlist']).read_bytes():
            raise ValueError('Routed source differs from measured schematic')
        cell['netlist']=schematic
    archived=read(campaign/'m02-48-cell-access/platform-latch-v1/publication.json')
    inventory=load(archived['entry']['config'])['charRuntime']['charInventory']
    archive_file=Path(inventory['path']).with_name('runtime-source.json')
    cfg['charRuntime']['charInventory']=reuse_inventory(cfg['charRuntime'],archive_file)
    if cfg['charRuntime']['charInventory']!=inventory:
        raise ValueError('Archive differs from published runtime')
    out=workspace/'platform'/point/'verified-window-profile'
    out.mkdir(exist_ok=True,parents=True)
    with (out/'publish.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        # Keep earlier publications reproducible and failed attempts' catalogs intact.
        pex_archive = out/'pex-inventory-archived.json'
        archived_driver = (interdigit_layout and workspace == layout
                           and (not inverter_root or donor_workspace==parent)
                           and (pex_archive.exists() or not (out/'publication.json').exists()))
        if archived_driver:
            from m02_archive_runtime_catalog import pin_pex_driver
            pin_pex_driver(cfg['charRuntime'], pex_archive)
        centers=route['coveredCentersNm']
        if count==1:
            case,=route['cases'].values()
            if checked(case['drc']).stat().st_size: raise ValueError('Router reported violations')
            detected=[]
            for control in case['openChecks']:
                text=checked(control).read_text().splitlines()
                detected.extend(pin for pin in centers if 'Detected open signal '+pin in text)
            landings={}
            for pin,((x,y),) in centers.items():
                landings[pin]=dict(localNm=[x,y],windowNm=[x-160,y-130,x+160,y+130])
            proof=dict(master=meta['master'],physical=physical['gds'],abstract=physical['lef'],
                       layout=case['layout'],database=case['database'],routerViolations=0,
                       detectedOpenControls=sorted(detected),landings=landings)
        else:
            source=save(out/'routed-source.json',dict(physical,count=count,phase=phase,centersNm=centers))
            proof=dict(route,source=source)
        if interdigit_layout:
            from reference_parallel_deck import prepare
            base = cfg['assets']['pdkLvsDeck']
            deck, _, provenance = prepare(checked(base).read_bytes(), {
                'lvs_runner': 'libs.tech/klayout/lvs/sky130.lvs', 'assets': {'lvs_deck': base}})
            if provenance['derivedDeckSha256'] != load(physical['pv'])['lvs']['deck_sha256']:
                raise ValueError('Standalone and platform LVS decks differ')
            deck_file = out/'sky130-reference-parallel.lvs'
            deck_file.write_bytes(deck)
            cfg['assets']['pvParallelLvsDeck'] = ref(deck_file)
            if trigger_measurement:
                proof['sampledTrigger']=save(out/'trigger-source.json',trigger_proof)
            elif latch_function:
                proof['sampledLatch']=save(out/'latch-source.json',latch_proof)
            elif pair:
                proof['bufferPair']=plan['bufferPair']
                proof['assembly']=ref(layout.parent/'assembly.json')
                proof['inverterCatalogConfig']=donor_ref
            elif buffer_root:
                proof['arrangementReadback']=save(out/'buffer-arrangement.json',dict(
                    placement=native['inputs'][4],nativeRoute=final_pv['route'],preWindowGds=source_plan['source']['gds'],
                    finalPhysical=ref(final_gds.parent/'physical.json'),gds=physical['gds'],pv=physical['pv']))
                proof['alternativeSource']=ref(checked(native['inputs'][3]).parent/'source.json')
            elif inverter_root:
                proof['inverterPhysical']=plan['inverter']
                proof['nandCatalogConfig']=donor_ref
            elif tie_root:
                proof['constantPhysical']=plan['constant']
                proof['bufferCatalogConfig']=ref(checked(buffer_config))
            else:
                proof['arrangementReadback']=ref(layout/'pad-readback.json')
        binding=save(out/'routed-proof.json',dict(proof,sampledRoute=result['route']))
        request=save(out/'layout-request.json',dict(schemaVersion='acg.retained-layout-generation.v1',cell=cell,
                     routedManifest=ref(Path(lef_request['manifest'])),request=binding))
        evidence=load(cell['lefEvidence'])
        writer=ref(campaign/'m02-48-cell-access/windowed-lef-writer.py')
        if writer['sha256']!=evidence['writerSha256']:
            raise ValueError('LEF writer differs from physical evidence')
        cfg['assets']['lefWriter']=writer
        cfg['assets']['lefLayerMap']=ref(Path(lef_request['layerMap']))
        if cfg['assets']['lefLayerMap']['sha256']!=evidence['layerMapSha256']:
            raise ValueError('Layer map differs from measured source')
        if 'compositeBoundary' in lef_request:
            boundary=ref(Path(lef_request['compositeBoundary']))
            if boundary['sha256']!=evidence['compositeBoundary']['sha256']: raise ValueError('Composite boundary differs')
            cfg['assets']['lefCompositeBoundary']=boundary
        windows_path=Path(lef_request['pinWindows'])
        windows=read(windows_path)
        if (ref(windows_path)['sha256']!=evidence['pinWindows']['sha256']
                or windows['manifestSha256']!=evidence['manifestSha256']
                or windows['gdsSha256']!=cell['gds']['sha256']):
            raise ValueError('Pin windows differ from physically tested source')
        producer=tools/'retained_routed_cell.py'
        with TemporaryDirectory(dir=out) as scratch:
            temp=Path(scratch)
            generated_gds=checked(cell['gds'])
            if function=='LATCH_N' and evidence['dbuUm']=='0.001':
                producer=tools/'retained_layout_producer.py'
                subprocess.run([sys.executable,str(producer),'--input',request['path'],
                                '--output',str(temp/'generation')],check=True)
                generated_gds=temp/'generation/gds'/(meta['master']+'.gds')
                geometry=out/'generated.gds'
                geometry.write_bytes(generated_gds.read_bytes())
                generated_gds=geometry
                subprocess.run(['klayout','-b','-r',str(tools/'m02_compare_row_layouts.py'),
                                '-rd','source_gds='+cell['gds']['path'],'-rd','published_gds='+str(geometry),
                                '-rd','output='+str(out/'generated-geometry.json')],check=True)
                boundary=load(cfg['assets']['lefCompositeBoundary'])
                if (boundary['dbuUm']!=windows['dbuUm'] or boundary['dbuUm']!='0.001'
                        or boundary['sourceGdsSha256']!=cell['gds']['sha256']):
                    raise ValueError('Latch window and composite boundary grids differ')
                for key in ('sourceOriginDbu','sizeDbu'):
                    boundary[key]=[4*x for x in boundary[key]]
                boundary.update(dbuUm='0.00025',sourceGdsSha256=ref(geometry)['sha256'])
                cfg['assets']['lefCompositeBoundary']=save(out/'generated-boundary.json',boundary)
                lef_request['compositeBoundary']=cfg['assets']['lefCompositeBoundary']['path']
                windows.update(dbuUm='0.00025',gdsSha256=ref(geometry)['sha256'],
                               signals={pin:[[4*x for x in box] for box in boxes]
                                        for pin,boxes in windows['signals'].items()})
            else:
                materialize(load(request),temp/'generation')
            manifest,=(temp/'generation/route').glob('*.lvs1_manifest.json')
            windows['manifestSha256']=ref(manifest)['sha256']
            spec=save(temp/'windows.json',windows)
            replay=dict(lef_request,gds=str(generated_gds),manifest=str(manifest),pinWindows=spec['path'],
                        lef=str(temp/'cell.lef'),evidence=str(temp/'evidence.json'))
            replay_request=save(temp/'request.json',replay)
            subprocess.run(['klayout','-b','-r',str(checked(cfg['assets']['lefWriter'])),
                            '-rd','request='+replay_request['path']],check=True)
            if ref(temp/'cell.lef')['sha256']!=cell['lef']['sha256']:
                raise ValueError('Window profile does not reproduce the routed LEF')
        lef_profile=load(cfg['assets']['lefProfile'])
        if interdigit_layout:
            lef_profile['subckt']=meta['subckt']
        lef_profile['pinWindows']=windows
        cfg['assets']['lefProfile']=save(out/'lef-profile.json',lef_profile)
        profile=save(out/'profile.json',dict(schemaVersion='acg.retained-layout-profile.v1',profile='sky130-legacy',
                     referenceScale=1,substrate='VSS',cell=meta,routedAccess=binding,
                     sourceHashes={k:v['sha256'] for k,v in cell.items() if isinstance(v,dict)}))
        cfg.update(schemaVersion='acg.retained-layout-config.v1',cell=cell,nativeProfile=profile,provenance=binding,
                   layoutGeneration=dict(producer=ref(producer),request=request),
                   limitations=[f"{'Interdigit' if interdigit_layout else 'Folded'} R0 {height}T {'inverter' if function=='INV' else function} with {count} routed contacts per signal, phase {phase}."])
        entry=dict(orig,master=meta['master'],subckt=meta['subckt'],id=orig['id']+f'_{arrangement}_{count}_{phase}',generationSource='retained-layout',
                   controls=dict(arrangements=[arrangement],accessCombinations=[[count,phase]]))
        if buffer_root and not pair:
            entry['id']+='_w084'
            cfg['limitations'].append('Isolated 0.84 um PMOS width variant. The original research catalog uses 0.79 um.')
        if function=='LATCH_N' or is_dff:
            manifest=producer_manifest
            request=load(manifest['inputRequest'])
            if any(request[k] != cell[v] for k,v in [('gds','gds'),('lef','lef'),('netlist','netlist'),
                                                       ('extractedNetlist','pex'),('extractionEvidence','extractionEvidence')]):
                raise ValueError(f'Platform layout differs from {function} producer inputs')
            cfg['charRuntime'].pop('coordinateGeometryAudit',None)
            cfg['charRuntime'].update(bridgeTemplate=manifest['inputRequest'],
                                      coordinateTemplates={str(result['variables']['vth0Scale']):manifest['inputRequest']},
                                      **{('sequentialProducer' if is_dff else 'latchProducer'):manifest['producer']})
            entry['charSemantics']=dict(orig['charSemantics'],producer=manifest['producer'])
        if interdigit_layout and not is_dff and function!='LATCH_N':
            bridge=checked(result['result']).parents[1]/'request.json'
            measured_bridge=read(bridge)
            measured_cell,=measured_bridge['scanLibcharConfig']['cells']
            if (measured_cell['name']!=meta['subckt'] or measured_bridge['gds']!=cell['gds']
                    or measured_bridge['extractedNetlist']!=cell['pex'] or measured_cell['netlist']!=cell['pex']):
                raise ValueError('Composed NAND2 template differs from its measured circuit')
            cfg['charRuntime']['bridgeTemplate']=ref(bridge)
        config_name = 'config-archived-pex.json' if archived_driver else 'config.json'
        catalog_name = 'catalog-archived-pex.json' if archived_driver else 'catalog.json'
        existing_config = out/'config-measured-db.json'
        measured_candidate = ((inverter_root or pair) and workspace != layout and height == 7
                              and count in (1, 2) and phase == 1)
        if (measured_candidate and (existing_config.is_file() or not (out/'publication.json').exists())
                and load(cell['extractionEvidence']).get('capacitanceReduction')
                == {'mode': 'retain-all', 'minimumFf': 0.0}):
            from m02_interdigit_composed_access import bind_full_rc
            runtime = cfg['charRuntime']
            bind_full_rc(runtime, campaign/'m02-measured-db-runtime-v1')
            template = load(runtime['pexTemplate'])
            template['measuredExtraction'] = cell['extractionEvidence']
            runtime['pexTemplate'] = save(out/'pex-template-measured-db.json', template)
            if existing_config.is_file():
                # Previously submitted workflows must keep their frozen template.
                runtime['bridgeTemplate'] = read(existing_config)['charRuntime']['bridgeTemplate']
                checked(runtime['bridgeTemplate'])
            else:
                bridge = load(runtime['bridgeTemplate'])
                bridge['expectedMeasuredExtraction'] = cell['extractionEvidence']
                runtime['bridgeTemplate'] = save(out/'bridge-template-measured-db.json', bridge)
            cfg['assets']['pexDriver'] = runtime['pexDriver']
            config_name, catalog_name = 'config-measured-db.json', 'catalog-measured-db.json'
        if reduced_static:
            runtime = cfg['charRuntime']
            measurement = load(cell['extractionEvidence'])
            if measurement['extractor'] != runtime['pexDriver']:
                raise ValueError('Reduced measurement uses a different driver from the selected runtime')
            source = measurement['measuredExtraction']
            template = load(runtime['pexTemplate'])
            template.update(preserveSmallCapacitances=False, measuredExtraction=source)
            if 'capacitanceMergeOrder' in measurement:
                template['capacitanceMergeOrder'] = measurement['capacitanceMergeOrder']
            runtime['pexTemplate'] = save(out/'pex-template-reduced-db.json',template)
            bridge = load(runtime['bridgeTemplate'])
            bridge['expectedMeasuredExtraction'] = source
            runtime['bridgeTemplate'] = save(out/'bridge-template-reduced-db.json',bridge)
        entry['config'] = save(out/config_name, cfg)
        catalog['cells'].append(entry)
        frozen = save(out/catalog_name, catalog)
        if is_dff or function=='LATCH_N':
            from m02_sample_dff_requests import pin_catalog_latches
            frozen=ref(pin_catalog_latches(checked(frozen),out/('catalog-latches-'+frozen['sha256'])))
            if is_dff:
                return folded_dff_publication(out,point,entry,frozen,measured_dff,result['design'],True)
            return folded_latch_publication(out,point,entry,frozen,assembly,manifest,result['design'],execute=True)
        verify_platform_run(out,point,entry,frozen,result,physical,measured,metric_count,replay_metrics)
        if inverter_root and workspace!=layout:
            # Downstream cells use the original route directory to find their parent.
            published=out/'publication.json'
            canonical=layout/'platform'/point/'verified-window-profile/publication.json'
            expose_verified_publication(published,canonical)


if __name__=='__main__':
    from m02_7t_fold_inverter_measure import run_measurement
    campaign=Path(sys.argv[1]).resolve()
    point=sys.argv[2]
    function=sys.argv[3] if len(sys.argv)>3 else 'INV'
    if function not in ('INV','NAND2','BUF','TIEHI','TIELO','LATCH_N','DFF_RESET','DFF_SET'): raise ValueError('Unsupported sampled cell')
    if len(sys.argv)==6 and sys.argv[4] in ('--interdigit-tie','--interdigit-inverter'):
        from m02_7t_fold_inverter_measure import measure, sampled_measurement_lock
        root=Path(sys.argv[5]).resolve(strict=True)
        options={'inverter_root' if sys.argv[4]=='--interdigit-inverter' else 'tie_root':root}
        with sampled_measurement_lock(root,point):
            measure(campaign,point,function,**options)
        publish(campaign,point,function,**options)
        raise SystemExit(0)
    if len(sys.argv)>4: raise ValueError('Unexpected publication arguments')
    if function not in ('LATCH_N','DFF_RESET','DFF_SET'):
        run_measurement(campaign,point,function)
    publish(campaign,point,function)
