"""Attach paired event power and input loads to the selected async-to-Q timing publication."""
import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_full_load_producer import inputs, verify
from m02_dff_full_power_view import build
from m02_dff_selected_assertion_producer import produce as produce_timing
from m02_ibex_finish_from_floorplan import checked


def produce(request_file, output):
    request = read(request_file)
    require(not output.exists(), 'Producer destination exists')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        root = Path(temp)
        stage = root/'stage'
        combined = 'selectedAssertionEvidence' in request and 'fullEventLoadEvidence' in request
        parent = request_file
        if combined:
            _, row, cell, direct = inputs(request)
            parent = checked(row['template'])
        produce_timing(parent, stage)
        result = read(stage/'result.json')
        manifest = read(stage/'manifest.json')
        library = stage/'candidate.lib'
        if combined:
            require(ref(library)['sha256'] == cell['baseLiberty']['sha256'],
                    'Selected timing parent differs from the event measurements')
            event = next(iter(row['replayed'].values()))
            comparison = load(load(event['eventEnergy'])['source'])
            analyzer = checked(comparison.get('analyzer') or comparison['inputs']['analyzer'])
            require(analyzer.parents[2].name == 'dtco-m2-inputs', 'Unexpected waveform analyzer location')
            subprocess.run([sys.executable, str(Path(__file__).with_name('m02_dff_full_load_producer.py')),
                            '--replay-input', str(request_file), '--output', str(root)],
                           env=dict(os.environ, HOME=str(analyzer.parents[3])), check=True)
            library.write_bytes((root/direct.name).read_bytes())
            binding = request['fullEventLoadEvidence']
            measurement = result['measurement']
            measurement['fullEventLoads'] = dict(source=binding, openstaPf=cell['views']['direct']['openstaPf'])
            verify(request, library, measurement)
            manifest['measurementSources']['fullEventLoadEvidence'] = binding
            build(checked(binding), request['master'], root/'power')
            proof = read(root/'power/verification.json')
            paired = stage/'paired'
            paired.mkdir()
            views, records = {}, {}
            for side, view in proof['views'].items():
                dest = paired/(side+'.lib')
                dest.write_bytes(checked(view['liberty']).read_bytes())
                views[side] = dict(sha256=ref(dest)['sha256'])
                records[side] = {eid:event['joules'] for eid,event in view['events'].items()}
            comparison = save(paired/'comparison.json', dict(schemaVersion='acg.dff-event-power-comparison.v1',
                master=request['master'], requestSha256=ref(request_file)['sha256'], loadEvidenceSha256=binding['sha256'],
                selectedLibertySha256=ref(library)['sha256'], eligibleForFlow=False, views=views,
                pathRecords=records, relativeDifferences=proof['relativeEnergyDifferences']))
            manifest['pathComparison'] = dict(**views, comparison=dict(sha256=comparison['sha256']))
            measurement['pairedEventPower'] = dict(source=binding, events=36)
        result['request'] = manifest['inputRequest'] = ref(request_file)
        result['producer'] = manifest['producer'] = ref(Path(__file__).resolve())
        result['liberty'] = dict(ref(library), path=str(output/library.name))
        receipt = save(stage/'result.json', result)
        manifest['outputs'] = dict(liberty=result['liberty'], result=dict(receipt, path=str(output/'result.json')))
        save(stage/'manifest.json', manifest)
        stage.rename(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    produce(args.input.resolve(), args.output.resolve())
