"""Assemble the available folded-latch measurements for a single campaign point."""
import argparse
from decimal import Decimal
import fcntl
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref
from m02_7t_fold_inverter_measure import latch_leakage_readback
from m02_folded_latch_charge_domain import verify
from m02_ibex_finish_from_floorplan import checked, save
from m02_sample_routed_latch_constraints import advance
from m02_sample_routed_latch_timing import selected
from sequential_latch_promotion_v1 import assemble


def geometry(physical, function):
    evidence = load(physical['lefEvidence'])
    lef = checked(physical['lef'])
    if (evidence['subckt'] != function['master'] or evidence['gdsSha256'] != function['gds']['sha256']
            or evidence['lefSha256'] != ref(lef)['sha256']):
        raise ValueError('Cell dimensions belong to another layout')
    x0, y0, x1, y1 = evidence['boundaryDbu']
    scale = Decimal(evidence['dbuUm'])
    if x1 <= x0 or y1 <= y0 or scale <= 0:
        raise ValueError('Invalid cell boundary')
    return float((x1 - x0) * (y1 - y0) * scale ** 2)


def coordinate_provenance(folder, function, request):
    import model_variant
    from m02_latch_coordinate_evidence import verify_measurements

    catalog = load(load(function['design'])['catalog'])
    entry, = [row for row in catalog['cells'] if row['height'] == function['variables']['cell_height_tracks'] and row['function'] == 'LATCH_N']
    assets = load(entry['config'])['assets']
    scale = str(function['variables']['vth0Scale'])
    if assets['modelVariant']['sha256'] != ref(Path(model_variant.__file__))['sha256']:
        raise ValueError('Folded latch model writer differs from catalog')
    with TemporaryDirectory(dir=folder) as scratch:
        regenerated = Path(scratch) / 'model'
        model_variant.create(checked(assets['modelEntry']).parent, checked(assets['modelInventory']),
                             assets['modelInventory']['sha256'], scale, regenerated)
        manifest = read(regenerated / 'variant-manifest.json')
        if manifest != load(function['modelManifest']):
            raise ValueError('Folded latch threshold differs from the regenerated variant')
    model_root = checked(function['model']).parent
    expected_files = sorted((str(model_root / item['path']), item['sha256']) for item in manifest['files'])
    declared_files = sorted((item['path'], item['sha256']) for item in function['models'])
    if declared_files != expected_files:
        raise ValueError('Latch publication model inventory differs from the regenerated variant')
    variant = dict(scale=scale, platformManifest=function['modelManifest'], validatedBinCount=manifest['binCount'],
                   sourceInventory=assets['modelInventory'], selectedOrdinaryNfet=ref(checked(function['model']).parent / model_variant.TARGET))
    model_request = folder / 'measured-model.json'
    save(model_request, dict(modelEntry=function['model'], models=function['models'],
                             sourceProvenance=dict(thresholdVariant=variant)))
    proof = verify_measurements(model_request, function['input'], request['timing'], request['leakage'])
    if proof['modelEntry'] != function['model']:
        raise ValueError('Latch publication model entry differs from the measured deck')
    return dict(thresholdVariant=variant, latchMeasurements=proof)


def produce_views(folder, request, result):
    from m02_latch_paired_liberty import compare_paths
    from m02_paired_latch_producer import produce
    from m02_verify_latch_publication import paired_scope_matches

    digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
    stage = folder / 'assembled-views' / digest
    stage.mkdir(parents=True, exist_ok=True)
    request_path = stage / 'request.json'
    save(request_path, request)
    output = stage / 'producer'
    reuse = output.exists()
    if not reuse:
        produce(request_path, output)
    manifest_path = output / 'manifest.json'
    manifest = read(manifest_path)
    paths = manifest['pathComparison']
    comparison = load(paths['comparison'])
    liberty = checked(manifest['outputs']['liberty'])
    if (manifest['inputRequest'] != ref(request_path) or manifest['recordCount'] != len(result['records'])
            or load(manifest['outputs']['result']) != result or liberty.read_text() != result['liberty']
            or comparison['request'] != ref(request_path) or not paired_scope_matches(request, comparison)):
        raise ValueError('Folded latch producer output differs from measured assembly')
    for method in ('direct', 'independent'):
        if checked(paths[method]) != output / 'paired' / (method + '.lib') or comparison['views'][method] != paths[method]:
            raise ValueError('Paired Liberty does not match the producer manifest')
    if reuse:
        with TemporaryDirectory(dir=stage) as scratch:
            compare_paths(request_path, manifest['outputs']['liberty']['sha256'], Path(scratch), {})
            rebuilt = read(Path(scratch) / 'comparison.json')
            if (dict(rebuilt, views=comparison['views']) != comparison
                    or any(rebuilt['views'][key]['sha256'] != paths[key]['sha256'] for key in comparison['views'])):
                raise ValueError('Archived Liberty differs from measured replay')
    return dict(producerManifest=ref(manifest_path), pairedLiberty=paths['comparison'])


def assemble_point(point, folder):
    publication = folder / 'functional.json'
    function, _, _ = selected(point, publication)
    physical = load(load(function['route'])['source'])
    timing = folder / 'timing/timing-domain.json'
    domain = read(timing)
    sweep = load(domain['sweep'])
    if (domain['extractedNetlist'] != function['input'] or domain['gdsSha256'] != function['gds']['sha256']
            or sweep['point'] != point or sweep['publication'] != ref(publication)
            or sweep['model'] != function['modelManifest']):
        raise ValueError('Timing measurements belong to another folded latch')
    leakage = latch_leakage_readback(folder)
    if leakage != read(folder / 'leakage/receipt.json'):
        raise ValueError('Leakage receipt differs from replay')
    charge = load(verify(point, publication, folder / 'charge'))
    constraints = advance(point, publication, folder / 'extracted-latch.json', folder / 'constraints',
                          prepare_only=False, read_progress=True, completed_only=True)
    arcs = dict(constraints['records'])
    high = arcs.pop('pulse_G_high', None)
    request = dict(cellName=function['master'], areaUm2=geometry(physical, function),
                   contract=load(charge['capacitanceRequest'])['contract'], timing=ref(timing),
                   capacitanceRequest=charge['capacitanceRequest'], capacitanceResult=charge['capacitanceResult'],
                   constraints=arcs, leakage=load(leakage['measurements']))
    if high:
        request['testedHighPulse'] = high
    result = assemble(request)
    for name in ('records', 'provenance'):
        result[name] = dict(sorted(result[name].items()))
    delivery = dict(point=point, inputs=request, result=result, failedArcs=constraints['failedArcs'])
    if not result['missing']:
        area_evidence = load(physical['lefEvidence'])
        request_name = 'request.json' if function['variables']['tx_arrangement']=='interdigit' else 'lef-request.json'
        lef_request_path = checked(physical['lefEvidence']).with_name(request_name)
        if ref(lef_request_path)['sha256'] != area_evidence['requestSha256']:
            raise ValueError('LEF generation request differs from the measured layout')
        lef_request = read(lef_request_path)
        netlist = ref(Path(lef_request['netlist']))
        if netlist['sha256'] != area_evidence['netlistSha256']:
            raise ValueError('Layout netlist differs from the measured cell')
        request.update(schemaVersion='acg.latch-producer-request.v1', areaEvidence=physical['lefEvidence'],
                       extractedNetlist=function['input'], extractionEvidence=function['extraction'],
                       netlist=netlist, gds=function['gds'], lef=physical['lef'])
        request['sourceProvenance'] = coordinate_provenance(folder, function, request)
        if function['variables']['tx_arrangement']=='interdigit':
            request['sourceProvenance'].update(point=point,design=function['design'],
                routedAccess=read(folder/'contact-route.json')['access'],postLayoutFunction=ref(publication))
        delivery.update(produce_views(folder, request, result))
    limits = sorted(set(result['missing']) | ({'pulse_G_high'} if high else set()))
    delivery['unmeasuredLimits'] = limits
    target = folder / 'assembly.json'
    save(target, delivery)
    return dict(receipt=ref(target), status=result['status'], populated=len(result['records']),
                measured=len(result['records']) - int(bool(high)), missing=result['missing'],
                unmeasuredLimits=limits, eligibleForFlow=result['eligibleForFlow'], pulseScope=result['pulseScope'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point')
    parser.add_argument('folder', type=Path)
    parser.add_argument('--require-complete', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve(strict=True)
    with (folder / 'assembly.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        summary = assemble_point(args.point, folder)
        print(json.dumps(summary))
        if args.require_complete and summary['missing']:
            parser.exit(2, 'Missing latch measurements: ' + ', '.join(summary['missing']) + '\n')
