"""Apply measured input loads and optional normal power to a published paired-clock view."""
import argparse
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require, sha
from m02_7t_dff_catalog import read, ref, save, load
from m02_dff_input_load import readback
from m02_dff_load_producer import measured_loads
from m02_dff_paired_clock_producer import produce as paired_clock
from m02_dff_power_producer import observed_power, power_tables


def load_context(full, conventional):
    evidence = full.get('extractedInputLoadEvidence')
    if evidence and 'pairedClockEvidence' in full:
        publication = load(load(evidence)['publication'])
        base = load(load(publication['characterization'])['request'])
        if 'pairedClockEvidence' in base:
            require(all(full.get(k)==v for k,v in base.items()), 'Input load and selected clock request differ')
            return {**base, 'extractedInputLoadEvidence':evidence}
    return conventional


def produce(request_file, output):
    request = read(request_file)
    if not ('pairedClockEvidence' in request and 'extractedInputLoadEvidence' in request):
        paired_clock(request_file, output)
        result = read(output/'result.json')
        manifest = read(output/'manifest.json')
        result['producer'] = manifest['producer'] = ref(Path(__file__))
        save(output/'result.json', result)
        manifest['outputs']['result'] = ref(output/'result.json')
        save(output/'manifest.json', manifest)
        return
    base = dict(request)
    evidence = base.pop('extractedInputLoadEvidence')
    binding = load(evidence)
    require(not output.exists(), 'Producer destination exists')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        source = Path(tmp)/'base.json'
        stage = Path(tmp)/'stage'
        save(source, base)
        with contextlib.redirect_stdout(io.StringIO()):
            paired_clock(source, stage)
        lib = stage/'candidate.lib'
        require(sha(lib) == binding['baseLiberty']['sha256'], 'Input loads belong to another clock release')
        result = read(stage/'result.json')
        manifest = read(stage/'manifest.json')
        text, loads = measured_loads(request, lib.read_text())
        lib.write_text(text)
        readback(lib, request['master'], loads)
        result['measurement']['extractedInputLoad'] = loads
        manifest['measurementSources']['extractedInputLoadEvidence'] = evidence
        if 'normalPower' in binding:
            text, events, allocation = power_tables(request, binding, text)
            lib.write_text(text)
            rows = observed_power(request, lib, events, allocation)
            expected = load(binding['normalPower'])['opensta']
            require(rows == [{k:v for k,v in r.items() if k!='log'} for r in expected], 'Inconsistent power readback')
            result['measurement']['normalPower'] = dict(source=binding['normalPower'], opensta=rows)
            manifest['measurementSources']['normalPower'] = binding['normalPower']
        result['request'] = manifest['inputRequest'] = ref(request_file)
        result['producer'] = manifest['producer'] = ref(Path(__file__))
        result['liberty'] = dict(path=str(output/'candidate.lib'), sha256=sha(lib))
        save(stage/'result.json', result)
        manifest['outputs'] = dict(liberty=result['liberty'], result=dict(path=str(output/'result.json'), sha256=sha(stage/'result.json')))
        save(stage/'manifest.json', manifest)
        stage.rename(output)
    print(json.dumps(dict(status='DFF_PRODUCER_READY',manifest=ref(output/'manifest.json'))))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    produce(args.input.resolve(), args.output.resolve())
