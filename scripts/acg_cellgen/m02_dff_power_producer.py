"""Publish measured normal-operation power for a DFF using its sixteen authenticated events."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import ref, require, sha
from m02_7t_dff_catalog import load, read, save
from m02_dff_load_producer import produce as produce_load
from m02_dff_normal_power_view import probe, render
from m02_ibex_finish_from_floorplan import checked


def bind(verification):
    proof = read(verification)
    coverage = load(proof['coverage'])
    require(len(coverage['results']) == 16 and not coverage['missingNormalEventIndices']
            and not coverage.get('failedEvents'), 'Incomplete normal-operation event coverage')
    require(proof['baseLiberty'] == coverage['platformLiberty'], 'Power and load used different base libraries')
    return dict(publication=coverage['publication'], baseLiberty=proof['baseLiberty'],
                pins=proof['inputLoadStates'], normalPower=ref(verification))


def power_tables(request, binding, base):
    receipt = binding['normalPower']
    require(bind(checked(receipt)) == binding, 'Power evidence differs from bound load data')
    proof = load(receipt)
    coverage = load(proof['coverage'])
    events, energies = [], {}
    pairs = [s['comparison'] for group in binding['pins'].values() for s in group['states']]
    used = set()
    for row in coverage['results'].values():
        pair = load(row['receipt'])
        key = pair['event']['id']
        require(row['receipt'] in pairs and key not in used and row['event'] == key
                and pair['agreed'], 'Power event differs from replayed pin load')
        used.add(key)
        events.append(pair['event'])
        energies[key] = pair['results']['direct']['measurement']['deembeddedEnergyJ']
        require(energies[key] == row['energyJ'], 'Power energy differs from waveform')
    require(len(used) == len(pairs) == 16, 'Expected sixteen unique normal events')
    text, allocation = render(base, request, events, energies)
    require(json.loads(json.dumps(allocation['ledger'])) == proof['events'], 'Published energy allocation differs')
    return text, events, allocation


def observed_power(request, library, events, allocation):
    with TemporaryDirectory() as tmp:
        rows = probe(library, request, events, allocation, Path(tmp))
    return [{k:v for k,v in row.items() if k != 'log'} for row in rows]


def verify_power(request, library, stored):
    binding = load(request['extractedInputLoadEvidence'])
    proof = load(binding['normalPower'])
    _, events, allocation = power_tables(request, binding, checked(proof['baseLiberty']).read_text())
    rows = observed_power(request, library, events, allocation)
    require(stored.get('normalPower') == dict(source=binding['normalPower'], opensta=rows),
            'Stored normal-operation power differs from selected library')
    return rows


def produce(request_file, output):
    request = read(request_file)
    require(not output.exists(), 'Producer destination exists')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp)/'stage'
        produce_load(request_file, stage)
        binding = load(request['extractedInputLoadEvidence']) if 'extractedInputLoadEvidence' in request else {}
        result, manifest = read(stage/'result.json'), read(stage/'manifest.json')
        library = stage/'candidate.lib'
        if 'normalPower' in binding:
            text, events, allocation = power_tables(request, binding, library.read_text())
            library.write_text(text)
            rows = observed_power(request, library, events, allocation)
            proof = load(binding['normalPower'])
            require(rows == [{k:v for k,v in row.items() if k != 'log'} for row in proof['opensta']],
                    'Prepublication and producer power readbacks differ')
            result['measurement']['normalPower'] = dict(source=binding['normalPower'], opensta=rows)
            manifest['measurementSources']['normalPower'] = binding['normalPower']
        manifest['producer'] = result['producer'] = ref(Path(__file__))
        result['liberty'] = dict(path=str(output/'candidate.lib'), sha256=sha(library))
        save(stage/'result.json', result)
        manifest['outputs'] = dict(liberty=result['liberty'],
            result=dict(path=str(output/'result.json'), sha256=sha(stage/'result.json')))
        save(stage/'manifest.json', manifest)
        stage.rename(output)
    print(json.dumps(dict(status='DFF_PRODUCER_READY', manifest=ref(output/'manifest.json'))))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    produce(args.input.resolve(), args.output.resolve())
