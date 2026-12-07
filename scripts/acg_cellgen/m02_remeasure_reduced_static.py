"""Characterize an existing sampled constant on its reproducible KPEX database replay."""
import argparse
import fcntl
import runpy
from pathlib import Path
from m02_buffer_placement import checked, load, read, ref, save
from m02_replay_static_ties import verify_static
from pex_kpex import measured_database


def static_workspace(layout, point):
    suffix = Path('platform')/point/'verified-window-profile/publication.json'
    if (layout/suffix).is_file():
        return layout
    legacy = layout/'reduced-db-v1'
    physical = layout/'physical-merge-v1'
    replay = legacy if (legacy/suffix).is_file() or not (physical/'electrical'/point/'receipt.json').is_file() else physical
    sample = replay/'electrical'/point/'receipt.json'
    original = layout/'electrical'/point/'receipt.json'
    if not sample.is_file():
        return layout
    current, prior = read(sample), read(original)
    if (any(current[k] != prior[k] for k in ('design','point','variables','route','model'))
            or current['point'] != point or load(current['extraction'])['measuredExtraction'] != prior['extraction']):
        raise ValueError('Reduced static baseline differs from the original sample')
    if replay == physical and load(current['extraction']).get('capacitanceMergeOrder') != 'physical-v1':
        raise ValueError('Missing physical merge order on selected static extraction')
    return replay


def prepare_reduced_static(campaign, layout, point):
    from m02_interdigit_composed_access import bind_full_rc
    sample_path = layout/'electrical'/point/'receipt.json'
    sample = read(sample_path)
    if (sample['point'] != point or checked(sample['design']) != campaign/'sampled-cell-identities.json'
            or checked(sample['route']) != layout/'route.json'):
        raise ValueError('Static baseline does not belong to the selected campaign route')
    stage = runpy.run_path(str(campaign/'m02-30-dual-nand-v1/characterize.py'))['stage']
    runtime = {}
    bind_full_rc(runtime,campaign/'m02-physical-merge-runtime-v1')
    source = checked(sample['extraction'])
    original = read(source)
    request = read(source.parents[1]/'request.json')
    request.update(measuredExtraction=sample['extraction'],preserveSmallCapacitances=False,capacitanceMergeOrder='physical-v1')
    measured_database(request)
    interpreter = original['command'][0]
    if Path(interpreter).resolve() != checked(original['pythonExecutable']).resolve():
        raise ValueError('Original KPEX interpreter differs from its receipt')
    folder = layout/'physical-merge-v1/electrical'/point
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'measurement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        extraction = stage(folder,'pex',request,interpreter,runtime['pexDriver'],'extraction-evidence.json',300)
        data = read(extraction)
        if data.get('capacitanceMergeOrder') != 'physical-v1' or data['extractor'] != runtime['pexDriver']:
            raise ValueError('Extraction did not use the selected physical merge runtime')
        return remeasure(sample_path,extraction,folder)


def remeasure(sample_path, extraction_path, output):
    sample = read(sample_path)
    result_path = checked(sample['result'])
    request = read(result_path.parents[1]/'request.json')
    extraction = read(extraction_path)
    original = load(sample['extraction'])
    pex_request = read(checked(sample['extraction']).parents[1]/'request.json')
    pex_request.update(measuredExtraction=sample['extraction'], preserveSmallCapacitances=False)
    net = ref(extraction_path.parent/'extracted.rc.spice')
    if (extraction['status'] != 'PASS' or extraction['extractionScope'] != 'parasitic-rc'
            or extraction['parasiticsIncluded'] is not True or 'capacitanceReduction' in extraction
            or extraction['gdsSha256'] != request['gds']['sha256']
            or extraction['extractedNetlistSha256'] != net['sha256']
            or request['extractionEvidence'] != sample['extraction']
            or extraction['measuredExtraction'] != sample['extraction']
            or extraction['inputLvsDatabase'] != ref(measured_database(pex_request))
            or type(extraction.get('workerPythonHashSeed')) is not int or extraction['workerPythonHashSeed'] != 0
            or any(original['summary'][k] != extraction['summary'][k] for k in ('devices','resistors','capacitors'))):
        raise ValueError('Reduced extraction differs from the selected physical sample')
    checked(extraction['extractor'])
    definition, = request['scanLibcharConfig']['cells']
    if definition['inputs'] or definition['truthTable'] not in ({'':0},{'':1}):
        raise ValueError('Expected a static constant')
    measured = ref(extraction_path)
    definition['netlist'] = net
    request.update(extractedNetlist=net,extractionEvidence=measured)
    campaign = checked(sample['design']).parent
    design = load(sample['design'])
    role = 'TIEHI' if definition['truthTable'][''] else 'TIELO'
    entry, = [c for c in load(design['catalog'])['cells'] if c['function']==role and c['height']==sample['variables']['cell_height_tracks']]
    runtime = load(entry['config'])['charRuntime']
    stage = runpy.run_path(str(campaign/'m02-30-dual-nand-v1/characterize.py'))['stage']
    output.mkdir(parents=True,exist_ok=True)
    produced = stage(output,'char',request,runtime['charInterpreter'],runtime['staticChar'],'result.json',600)
    data = read(produced)
    static = verify_static(ref(produced),data['artifacts']['scanLibcharLiberty'],definition['name'])
    if not data['accepted'] or data['code'] != 'PASS' or any(len(data['kpi_snapshot'][k])!=1 for k in ('directMetrics','libcharxMetrics')):
        raise ValueError('Static characterization was not accepted')
    record = dict(sample,extraction=measured,result=ref(produced),static=static,
                liberties=[ref(produced.parent/name) for name in ('direct-characterized.lib','libcharx/characterized.lib')])
    receipt = output/'receipt.json'
    if receipt.is_file() and read(receipt) != record:
        raise ValueError('Previous measurement differs from replay')
    if not receipt.is_file():
        save(receipt,record)
    return ref(receipt)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('sample','extraction','output'):
        parser.add_argument(name,type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with (args.output/'measurement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        print(remeasure(args.sample.resolve(),args.extraction.resolve(),args.output.resolve()))
