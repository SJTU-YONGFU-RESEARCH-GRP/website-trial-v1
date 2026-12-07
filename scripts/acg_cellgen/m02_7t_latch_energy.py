"""Replay nominal latch event energy from measured supply current and native integrals."""
import argparse
import json
import re
from pathlib import Path

from m02_7t_latch_capacitance import a, assemble, checked, difference, expected_metrics, integral, measured, require, trace, window


def replay(record, meta, path, pins):
    measured(record, meta, path, pins)
    item = json.loads(checked(record['measurement']))
    spec = json.loads(checked(record['spec']))
    process = json.loads(checked(record['process']))
    log = checked(process['log']).decode()
    column, label = ('i(vsup)', 'sd_charge_vsup') if path == 'direct' else ('i(vdd)', 'charge_supply')
    native, = re.findall(r'(?m)^' + label + r'\s*=\s*([-+0-9.Ee]+)', log)
    native = float(native)
    names, rows = trace(record['waveform'])
    index = names.index(column)
    gap = spec['maximumStepSeconds']
    start, end = spec['plan']['energyInterval']
    center = item['measuredInputT50Seconds']
    saved = integral(window(rows, start, end, gap), index)
    require(difference(native, saved) <= .05, 'native/saved supply integral mismatch')
    baseline = 0
    for phase, duration in [('before', center-start), ('after', end-center)]:
        lo, hi = spec['baselineWindows'][phase][0]
        baseline += integral(window(rows, lo, hi, gap), index) * duration / (hi-lo)
    span = meta['condition']['vddV'] - meta['condition']['vssV']
    supply = (baseline-native) * span
    event = meta['event']
    subtract = meta['coordinates'][1]*span**2 if event['after']['Q'] > event['before']['Q'] else 0
    item['rawCharges'][column] = dict(nativeCoulombs=native, savedCoulombs=saved)
    item.update(supplyLog=process['log'], baselineSupplyChargeCoulombs=baseline,
                risingLoadSubtractionJoules=subtract, signedDiagnosticSupplyEnergyJoules=supply,
                signedDiagnosticInternalEnergyJoules=supply-subtract)
    return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    request = json.loads(args.request.read_text())
    out = args.output.resolve()
    out.mkdir()
    contract = request['contract']
    metrics = expected_metrics(contract)
    pairs = {}
    comparisons = {}
    for i, (key, pair) in enumerate(request['pairedEvents'].items()):
        pairs[key] = {}
        energies = {}
        for path, record in pair.items():
            item = replay(record, metrics[key], path, contract['pins'])
            destination = out/f'{i:02d}-{path}.json'
            a.put(destination, item)
            pairs[key][path] = dict(record, measurement=a.ref(destination))
            energies[path] = item['signedDiagnosticInternalEnergyJoules']
        delta = difference(energies['direct'], energies['independent'])
        comparisons[key] = dict(energies, relativeDifference=delta)
        a.put(out/'comparison.json', comparisons)
        require(delta <= .05, f'paired energy differs by more than 5% for {key}')
    result = assemble(contract, pairs, binding_references=request['bindingReferences'])
    a.put(out/'request.json', dict(request, pairedEvents=pairs, powerStateReference="output-pin"))
    a.put(out/'result.json', result)


if __name__ == '__main__':
    main()
