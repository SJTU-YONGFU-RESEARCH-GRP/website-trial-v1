"""Publish a catalog snapshot containing measured sequential-cell requests at selected thresholds."""
import argparse
import subprocess
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref, save, verify


def latch_netlists_match(reference, layout):
    """The LEF emitter may add this pin-direction comment to the LVS source."""
    from sequential_latch_capacitance_v1 import checked
    original, annotated = checked(reference), checked(layout)
    if original == annotated:
        return True
    marker = b"*.PININFO D:I GATE_N:I Q:O VDD:B VSS:B"
    rows = annotated.splitlines(keepends=True)
    if len(rows) < 2 or rows[1].rstrip(b"\r\n") != marker:
        return False
    return b"".join(rows[:1] + rows[2:]) == original


def latch_power_upgrade(previous, current):
    roles=('capacitanceRequest','capacitanceResult')
    if {k:v for k,v in previous.items() if k not in roles}!={k:v for k,v in current.items() if k not in roles}:
        return False
    def source_ids(value):
        if isinstance(value,dict):
            if set(value)=={'path','sha256'}:
                verify(value)
                return {'sha256':value['sha256']}
            return {k:source_ids(v) for k,v in value.items()}
        if isinstance(value,list):
            return [source_ids(v) for v in value]
        return value
    for role in roles:
        old,new=load(previous[role]),load(current[role])
        if role=='capacitanceRequest':
            if 'powerStateReference' in old or new.pop('powerStateReference',None)!='output-pin':
                return False
        if source_ids(old)!=source_ids(new):
            return False
    return True


def bind_geometry(cfg, audit):
    cell = cfg['cell']
    source = load(cfg['charRuntime']['bridgeTemplate'])['gds']
    proof = load(cell['extractionEvidence'])
    if proof.get('extractionScope') == 'parasitic-rc' and proof['gdsSha256'] != source['sha256']:
        if source['sha256'] != cell['gds']['sha256']:
            raise ValueError('Measurement, extraction and published layout require separate audits')
        command = proof['command']
        if command.count('--gds') != 1:
            raise ValueError('Missing unique source GDS in extraction command')
        source = ref(Path(command[command.index('--gds') + 1]))
        if source['sha256'] != proof['gdsSha256']:
            raise ValueError('Extraction source GDS digest differs')
    if source['sha256'] != cell['gds']['sha256']:
        verify(source)
        verify(cell['gds'])
        subprocess.run(['klayout', '-b', '-r', str(Path(__file__).with_name('m02_compare_row_layouts.py')),
                        '-rd', 'source_gds=' + source['path'], '-rd', 'published_gds=' + cell['gds']['path'],
                        '-rd', 'output=' + str(audit)], check=True)
        cfg['charRuntime']['coordinateGeometryAudit'] = ref(audit)


def publish(source, out, measurements, *, refresh_unselected_latches=True):
    catalog = read(source / 'experimental-catalog.json')
    updates = {}
    for directory in measurements:
        directory = directory.resolve(strict=True)
        request_file = directory / 'request.json'
        request = read(request_file)
        verify(request)
        variant = request['sourceProvenance']['thresholdVariant']
        scale = variant['scale']
        manifest = load(variant['platformManifest'])
        if (not isinstance(scale,str) or not 0.95 <= float(scale) <= 1.05 or float(scale) == 1
                or str(float(scale)) != scale or manifest['scale'] != scale):
            raise ValueError('threshold mismatch')
        latch = request['schemaVersion']=='acg.latch-producer-request.v1'
        master, function = (request['cellName'], 'LATCH_N') if latch else (request['master'], request['function'])
        matches = [c for c in catalog['cells'] if c['master']==master and c['function']==function]
        if len(matches) > 1:
            matches = [c for c in matches if load(c['config'])['cell']['pex']['sha256']==request['extractedNetlist']['sha256']]
        entry, = matches
        cfg = updates.setdefault(entry['id'], load(entry['config']))
        nominal = load(cfg['charRuntime']['bridgeTemplate'])
        shared = ('netlist','gds','extractedNetlist')
        if latch and not latch_netlists_match(nominal['netlist'], request['netlist']):
            raise ValueError('latch schematic differs from the characterized source')
        keys = ('gds','extractedNetlist','contract') if latch else shared + ('conditions','pins')
        if any(request[k] != nominal[k] for k in keys):
            raise ValueError('physical cell or test conditions differ')
        result = read(directory/'producer/result.json')
        if latch:
            from m02_latch_coordinate_evidence import verify_measurements
            proof = request['sourceProvenance']['latchMeasurements']
            recomputed = verify_measurements(Path(proof['modelRequest']['path']),request['extractedNetlist'],
                                             request['timing'],request['leakage'])
            if proof != recomputed or proof['platformManifest'] != variant['platformManifest']:
                raise ValueError('latch model provenance differs')
            if result['status'] != 'SCOPED_DIAGNOSTIC_LIBERTY_READY' or result['missing']:
                raise ValueError('incomplete latch producer result')
        else:
            timing = load(request['timingEvidence'])
            leakage = load(request['leakageEvidence'])
            if timing['modelFiles'] != {r['path']: r['sha256'] for r in request['models']} or leakage['models'] != request['models']:
                raise ValueError('measurements use different threshold models')
            if not result['accepted']:
                raise ValueError('producer failed to accept measurements')
        templates = cfg['charRuntime'].setdefault('coordinateTemplates', {})
        paired_upgrade = False
        if latch:
            manifest = read(directory/'producer/manifest.json')
            paired = ref(Path(__file__).with_name('m02_paired_latch_producer.py'))
            if manifest['producer'] == paired:
                from m02_verify_latch_publication import paired_scope_matches
                comparison = load(manifest['pathComparison']['comparison'])
                if (comparison['request']['sha256'] != ref(request_file)['sha256']
                        or not paired_scope_matches(request,comparison)
                        or manifest['outputs']['liberty']['sha256'] != ref(directory/'producer/candidate.lib')['sha256']
                        or not all(0 <= v <= .05 for v in comparison['relativeDifferences'].values())):
                    raise ValueError('Incomplete paired latch comparison')
                for role in ('direct','independent'):
                    actual = ref(directory/'producer/paired'/(role+'.lib'))
                    if actual != comparison['views'][role] or actual != manifest['pathComparison'][role]:
                        raise ValueError('Unbound paired latch Liberty')
                paired_upgrade = (scale in templates and load(templates[scale]) == request
                                  and cfg['charRuntime']['latchProducer'] != paired)
                if 'measuredHighPulse' in request and scale in templates:
                    paired_upgrade = load(templates[scale]) in (request,{k:v for k,v in request.items() if k!='measuredHighPulse'})
                cfg['charRuntime']['latchProducer'] = paired
                entry['charSemantics']['producer'] = paired

        if not latch and 'stateDataEvidence' in request:
            from m02_dff_state_producer import produce
            from m02_verify_paired_width_product import verify_outputs
            producer = ref(Path(__file__).with_name('m02_dff_state_producer.py'))
            parent = {key:value for key,value in request.items() if key != 'stateDataEvidence'}
            if 'asyncStateEvidence' in request:
                from m02_dff_async_state_producer import produce
                producer = ref(Path(__file__).with_name('m02_dff_async_state_producer.py'))
                parent = {key:value for key,value in request.items() if key != 'asyncStateEvidence'}
            if 'clockStateEvidence' in request:
                from m02_dff_clock_state_producer import produce
                producer = ref(Path(__file__).with_name('m02_dff_clock_state_producer.py'))
                parent = {key:value for key,value in request.items() if key != 'clockStateEvidence'}
            if 'releaseStateEvidence' in request:
                from m02_dff_release_state_producer import produce
                from m02_release_state_binding import resolve
                producer = ref(Path(__file__).with_name('m02_dff_release_state_producer.py'))
                parent,_ = resolve(request,result['measurement'])
            if load(templates[scale]) not in (parent, request) or result['producer'] != producer:
                raise ValueError('State-data publication differs from its measured coordinate')
            verify_outputs(request_file, directory/'producer', producer=produce)
            cfg['charRuntime'].setdefault('coordinateSequentialProducers', {})[scale] = producer
        elif not latch and 'selectedEventPower' in result['measurement']:
            from m02_verify_paired_width_product import verify_outputs
            from m02_dff_selected_event_producer import produce
            producer=ref(Path(__file__).with_name('m02_dff_selected_event_producer.py'))
            if load(templates[scale])!=request or result['producer']!=producer:
                raise ValueError('Selected power publication must retain the measured coordinate request')
            verify_outputs(request_file,directory/'producer',producer=produce)
            cfg['charRuntime']['sequentialProducer']=producer
            entry['charSemantics']['producer']=producer
        elif 'selectedQuietEvidence' in request and not latch:
            from m02_dff_selected_quiet_producer import verify_outputs
            previous=load(templates[scale])
            from m02_dff_paired_width_producer import extends_paired
            paired_width=extends_paired(request)
            extension='clockWidthEvidence' if paired_width else 'selectedQuietEvidence'
            if previous!=request and previous!={k:v for k,v in request.items() if k!=extension}:
                raise ValueError('Quiet-state release differs from selected coordinate template')
            if paired_width:
                from m02_verify_paired_width_product import verify_outputs
            verify_outputs(request_file,directory/'producer')
            producer=ref(Path(__file__).with_name('m02_dff_paired_width_producer.py' if paired_width
                                                   else 'm02_dff_selected_quiet_producer.py'))
            cfg['charRuntime']['sequentialProducer']=producer
            entry['charSemantics']['producer']=producer
        elif 'selectedAssertionEvidence' in request and 'fullEventLoadEvidence' in request and not latch:
            from tempfile import TemporaryDirectory
            from m02_dff_full_load_producer import inputs, verify as verify_loads
            from m02_dff_full_power_view import build
            from m02_dff_selected_assertion_producer import verify as verify_assertion
            from m02_ibex_finish_from_floorplan import checked
            parent = {k:v for k,v in request.items() if k != 'fullEventLoadEvidence'}
            _, event_row, _, _ = inputs(request)
            if load(templates[scale]) != parent or load(event_row['template']) != parent:
                raise ValueError('Full-event publication must extend the selected timing measurement')
            pub = load(event_row['publication'])
            before = load(pub['characterization'])
            measured = result['measurement']
            binding = request['fullEventLoadEvidence']
            library = directory/'producer/candidate.lib'
            loads = verify_loads(request, library, measured)
            if (measured != dict(before['measurement'], fullEventLoads=loads,
                                 pairedEventPower=dict(source=binding, events=36))
                    or result['records'] != before['records']):
                raise ValueError('Full-event publication changed parent measurements')
            producer = ref(Path(__file__).with_name('m02_dff_assertion_event_producer.py'))
            manifest = read(directory/'producer/manifest.json')
            pair = read(directory/'producer/paired/comparison.json')
            if (result['producer'] != producer or manifest['producer'] != producer
                    or pair['requestSha256'] != ref(request_file)['sha256']
                    or pair['loadEvidenceSha256'] != binding['sha256']
                    or pair['selectedLibertySha256'] != ref(library)['sha256']
                    or pair['master'] != master or pair['eligibleForFlow'] is not False
                    or manifest['pathComparison']['comparison']['sha256'] != ref(directory/'producer/paired/comparison.json')['sha256']):
                raise ValueError('Unexpected paired event publication identity')
            with TemporaryDirectory() as work:
                verify_assertion(parent,library,measured,Path(work)/'assertion')
                views = Path(work)/'power'
                build(checked(binding), master, views)
                proof = read(views/'verification.json')
                if pair['relativeDifferences'] != proof['relativeEnergyDifferences']:
                    raise ValueError('Different paired event energies')
                for side, row in proof['views'].items():
                    digest = ref(directory/'producer/paired'/(side+'.lib'))['sha256']
                    if (digest != row['liberty']['sha256'] or pair['views'][side] != dict(sha256=digest)
                            or manifest['pathComparison'][side] != dict(sha256=digest)
                            or pair['pathRecords'][side] != {k:v['joules'] for k,v in row['events'].items()}):
                        raise ValueError('Different paired event view for '+side)
            cfg['charRuntime']['sequentialProducer'] = producer
            entry['charSemantics']['producer'] = producer
        elif 'selectedAssertionEvidence' in request and not latch:
            from tempfile import TemporaryDirectory
            from m02_dff_selected_assertion_producer import verify as verify_selected_assertion
            previous=load(templates[scale])
            if previous!={k:v for k,v in request.items() if k!='selectedAssertionEvidence'}:
                raise ValueError('Assertion publication must extend the selected parent')
            with TemporaryDirectory() as temp:
                verify_selected_assertion(request,directory/'producer/candidate.lib',result['measurement'],Path(temp))
                from m02_async_output_arc import add_arc
                from m02_dff_clock_width_producer import produce as reproduce_parent
                parent_dir=Path(temp)/'parent'
                reproduce_parent(Path(templates[scale]['path']),parent_dir)
                parent_result=read(parent_dir/'result.json')
                arc=result['measurement']['selectedAssertion']
                if (dict(parent_result['measurement'],selectedAssertion=arc)!=result['measurement']
                        or result['records']!=parent_result['records']+2
                        or add_arc(request,parent_dir/'candidate.lib',arc)!=(directory/'producer/candidate.lib').read_text()):
                    raise ValueError('Assertion publication changed its measured parent')

            producer=ref(Path(__file__).with_name('m02_dff_selected_assertion_producer.py'))
            if result['producer']!=producer:
                raise ValueError('Unexpected assertion producer')
            cfg['charRuntime']['sequentialProducer']=producer
            entry['charSemantics']['producer']=producer
        elif request.get('releaseEvidence') and not latch:
            full_request=request
            if 'fullEventLoadEvidence' in request:
                from m02_dff_full_load_producer import verify as verify_full_load
                verify_full_load(request,directory/'producer/candidate.lib',result['measurement'])
                request={k:v for k,v in request.items() if k!='fullEventLoadEvidence'}
            width_request=request
            if 'clockWidthEvidence' in request:
                from m02_dff_clock_width_producer import verify as verify_clock_widths
                if 'fullEventLoadEvidence' in full_request:
                    from m02_archive_library_views import selected_clock_widths
                    selected_clock_widths(full_request,directory/'producer/candidate.lib',result['measurement'])
                else:
                    verify_clock_widths(request,directory/'producer/candidate.lib',result['measurement'])
                request={k:v for k,v in request.items() if k!='clockWidthEvidence'}
            paired_request=request
            if 'pairedClockEvidence' in request:
                from m02_dff_paired_clock_producer import verify_paired
                verify_paired(request,directory/'producer/candidate.lib',result['measurement'])
                request={k:v for k,v in request.items() if k!='pairedClockEvidence'}
            wide_request=request
            if 'wideAssertionEvidence' in request:
                from m02_dff_wide_assertion_producer import verify_wide
                from tempfile import TemporaryDirectory
                with TemporaryDirectory() as temp:
                    verify_wide(request,directory/'producer/candidate.lib',result['measurement'],Path(temp))
                request={k:v for k,v in request.items() if k!='wideAssertionEvidence'}
            quiet_request=request
            if 'extractedQuietEvidence' in request:
                from m02_dff_quiet_producer import verify_quiet
                verify_quiet(request,directory/'producer/candidate.lib',result['measurement'])
                request={k:v for k,v in request.items() if k!='extractedQuietEvidence'}
            load_request=request
            request={k:v for k,v in request.items() if k!='extractedInputLoadEvidence'}
            if 'extractedInputLoadEvidence' in load_request:
                from m02_archive_library_views import selected_loads
                from m02_dff_loaded_clock_producer import load_context
                load_request=load_context(paired_request,load_request)
                selected_loads(full_request,load_request,directory/'producer/candidate.lib',result['measurement'])
                if 'normalPower' in load(load_request['extractedInputLoadEvidence']):
                    from m02_dff_power_producer import verify_power
                    verify_power(load_request,directory/'producer/candidate.lib',result['measurement'])
            from m02_dff_release_constraints import constraints
            release_request={k:v for k,v in request.items() if k not in ('extractedPulseEvidence','extractedDataEvidence','extractedClockEvidence','extractedAssertionEvidence')}
            producers=['dff_producer.py','m02_dff_pulse_producer.py','m02_dff_data_producer.py','m02_dff_clock_producer.py','m02_dff_assertion_producer.py','m02_dff_load_producer.py','m02_dff_power_producer.py','m02_dff_quiet_producer.py','m02_dff_wide_assertion_producer.py','m02_dff_paired_clock_producer.py','m02_dff_loaded_clock_producer.py','m02_dff_clock_width_producer.py','m02_dff_full_load_producer.py','m02_dff_paired_power_producer.py','m02_dff_selected_quiet_producer.py']
            def level(template):
                if 'selectedQuietEvidence' in template: return 14
                if 'fullEventLoadEvidence' in template: return 12
                if 'clockWidthEvidence' in template: return 11
                if 'pairedClockEvidence' in template: return 10 if 'extractedInputLoadEvidence' in template else 9
                if 'wideAssertionEvidence' in template: return 8
                if 'extractedQuietEvidence' in template: return 7
                if 'extractedInputLoadEvidence' in template:
                    return 6 if 'normalPower' in load(template['extractedInputLoadEvidence']) else 5
                if 'extractedAssertionEvidence' in template: return 4
                if 'extractedClockEvidence' in template: return 3
                if 'extractedDataEvidence' in template: return 2
                return int('extractedPulseEvidence' in template)
            if 'extractedPulseEvidence' in request:
                from m02_verify_async_pulse import verify_sweep
                original={k:v for k,v in release_request.items() if k!='releaseEvidence'}
                if result['measurement'].get('extractedPulse')!=verify_sweep(original,request['extractedPulseEvidence']):
                    raise ValueError('Pulse evidence differs from selected DFF')
            if 'extractedDataEvidence' in request:
                from m02_dff_data_producer import data_proof
                if result['measurement'].get('extractedData') != data_proof({k:v for k,v in request.items() if k not in ('extractedClockEvidence','extractedAssertionEvidence')}):
                    raise ValueError('Data constraints differ from the selected DFF')
            if 'extractedClockEvidence' in request:
                from m02_dff_clock_producer import verify_clock
                verify_clock({k:v for k,v in request.items() if k!='extractedAssertionEvidence'},directory/'producer/candidate.lib',result['measurement']['extractedClock'])
            if 'extractedAssertionEvidence' in request:
                from m02_async_output_arc import verify_assertion
                from tempfile import TemporaryDirectory
                with TemporaryDirectory() as temp:
                    verify_assertion(request,directory/'producer/candidate.lib',result['measurement'],Path(temp))
            supported=[ref(Path(__file__).with_name(name)) for name in producers]
            if (result['measurement'].get('extractedRelease') != constraints(release_request)
                    or result['producer'] not in supported[level(full_request):]):
                raise ValueError('Release constraints do not match the selected DFF producer')
            if scale in templates:
                previous = load(templates[scale])
                prior_full=previous.pop('fullEventLoadEvidence',None)
                if prior_full and prior_full!=full_request.get('fullEventLoadEvidence'):
                    raise ValueError('Cannot replace full event load evidence')
                prior_width=previous.pop('clockWidthEvidence',None)
                if prior_width and prior_width!=width_request.get('clockWidthEvidence'):
                    raise ValueError('Cannot replace previous clock width evidence')
                prior_paired=previous.pop('pairedClockEvidence',None)
                if prior_paired and prior_paired!=paired_request.get('pairedClockEvidence'):
                    raise ValueError('Cannot replace paired clock evidence')
                prior_wide=previous.pop('wideAssertionEvidence',None)
                if prior_wide and prior_wide!=wide_request.get('wideAssertionEvidence'):
                    raise ValueError('Cannot replace prior wide assertion evidence')
                prior_quiet=previous.pop('extractedQuietEvidence',None)
                if prior_quiet and prior_quiet!=quiet_request.get('extractedQuietEvidence'):
                    raise ValueError('Cannot replace prior quiet-state evidence')
                prior_load=previous.pop('extractedInputLoadEvidence',None)
                if prior_load and prior_load!=load_request.get('extractedInputLoadEvidence'):
                    from m02_dff_input_load import verify_extension
                    verify_extension(prior_load,load_request.get('extractedInputLoadEvidence'))
                prior_release = previous.pop('releaseEvidence', {})
                prior_assertion=previous.pop('extractedAssertionEvidence',None)
                if prior_assertion and prior_assertion!=request.get('extractedAssertionEvidence'):
                    raise ValueError('Cannot replace prior assertion evidence')
                prior_clock=previous.pop('extractedClockEvidence',None)
                if prior_clock and prior_clock!=request.get('extractedClockEvidence'):
                    raise ValueError('Cannot replace prior clock evidence')
                prior_data=previous.pop('extractedDataEvidence',None)
                if prior_data and prior_data!=request.get('extractedDataEvidence'):
                    raise ValueError('Cannot replace prior data evidence')
                prior_pulse=previous.pop('extractedPulseEvidence',None)
                if prior_pulse and prior_pulse!=request.get('extractedPulseEvidence'):
                    raise ValueError('Cannot replace prior pulse evidence')
                if previous != {k:v for k,v in release_request.items() if k!='releaseEvidence'}:
                    raise ValueError('Release measurement differs from the existing DFF coordinate')
                if any(request['releaseEvidence'].get(k)!=v for k,v in prior_release.items()):
                    raise ValueError('Replacing published DFF release evidence requires a fresh source catalog')
            runtime_level=max([supported.index(result['producer']),*(level(load(t)) for t in templates.values())])
            cfg['charRuntime']['sequentialProducer'] = supported[runtime_level]
            entry['charSemantics']['producer'] = supported[runtime_level]
        elif scale in templates and not paired_upgrade and not (latch and latch_power_upgrade(load(templates[scale]),request)):
            raise ValueError('duplicate characterization coordinate')
        templates[scale] = ref(request_file)
    out.mkdir()
    for entry in catalog['cells']:
        if refresh_unselected_latches and entry['function']=='LATCH_N' and entry['id'] not in updates and entry.get('config'):
            cfg = load(entry['config'])
            runtime = cfg['charRuntime']
            if runtime.get('coordinateTemplates') and not runtime.get('coordinateGeometryAudit'):
                extraction = load(cfg['cell']['extractionEvidence'])
                if extraction.get('extractionScope')=='parasitic-rc' and extraction['gdsSha256']!=cfg['cell']['gds']['sha256']:
                    updates[entry['id']] = cfg
        if entry['id'] in updates:
            cfg = updates[entry['id']]
            bind_geometry(cfg, out / (entry['id'] + '-geometry.json'))
            entry['config'] = save(out / (entry['id'] + '.json'), cfg)
    save(out / 'experimental-catalog.json', catalog)
    save(out / 'recipe.json', read(source / 'recipe.json'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('measurements', nargs='*', type=Path, help='Omit to refresh geometry bindings on previously measured latch entries')
    args = parser.parse_args()
    publish(args.source.resolve(), args.out.resolve(), args.measurements)
