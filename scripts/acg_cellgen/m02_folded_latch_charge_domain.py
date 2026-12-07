"""Verify the folded latch charge domain against the selected layout and its raw waveforms."""
import argparse
import fcntl
import json
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_7t_latch_energy import replay as replay_energy
from m02_ibex_finish_from_floorplan import checked, save
from m02_sample_latch_charge_acquisition import read_progress, sampled


def promotion_inputs(out, receipt, contract, bindings, pairs, events):
    # Keep earlier consumers' content-addressed inputs valid across retries.
    source = ref(receipt)
    folder = out / 'promotion' / source['sha256']
    folder.mkdir(parents=True, exist_ok=True)
    metrics = sampled.charge.expected_metrics(contract)
    promoted = {}
    for index, (event, pair) in enumerate(pairs.items()):
        promoted[event] = {}
        for method, record in pair.items():
            item = replay_energy(record, metrics[event], method, contract['pins'])
            if item['signedDiagnosticInternalEnergyJoules'] != events[event]['internalEnergy']['joules'][method]:
                raise ValueError(f'Promotion energy differs from verified waveform for {event}')
            target = folder / f'{index:02d}-{method}.json'
            save(target, item)
            promoted[event][method] = dict(record, measurement=ref(target))
    request = dict(contract=contract, pairedEvents=promoted, bindingReferences=[source, *bindings],
                   powerStateReference='output-pin')
    result = sampled.charge.assemble(contract, promoted, binding_references=request['bindingReferences'])
    if result['records'] != read(receipt)['records']:
        raise ValueError('Promotion capacitances differ from acquisition')
    save(folder / 'request.json', request)
    save(folder / 'result.json', result)
    return dict(capacitanceRequest=ref(folder / 'request.json'), capacitanceResult=ref(folder / 'result.json'))


def indexed_domain(point, publication, out):
    domain_file = out / 'charge-domain.json'
    domain = read(domain_file)
    receipt = out / 'acquisition-readback.json'
    plan = read(checked(domain['plan']))
    acquisition = read(checked(domain['acquisition']))
    if (domain['point'] != point or domain['eligibleForFlow'] is not False
            or domain['acquisition'] != ref(receipt) or domain['plan'] != ref(out / 'prepared.json')
            or plan['point'] != point or ref(publication) not in plan['bindings']
            or ref(publication.with_name('extracted-latch.json')) not in plan['bindings']
            or acquisition['plan'] != domain['plan'] or acquisition['point'] != point):
        raise ValueError('Charge handoff belongs to another latch or acquisition')
    request = read(checked(domain['capacitanceRequest']))
    result = read(checked(domain['capacitanceResult']))
    pairs = request['pairedEvents']
    if (request['bindingReferences'] != [domain['acquisition'], domain['plan'], *plan['bindings']]
            or request['powerStateReference'] != 'output-pin'
            or request['contract'] != read(sampled.ARCHIVE)['contract']
            or result['bindingReferences'] != request['bindingReferences']
            or result['records'] != domain['capacitances'] or result['records'] != acquisition['records']
            or result['pairedComparisons'] != acquisition['comparisons']
            or len(pairs) != 12 or pairs.keys() != domain['events'].keys()
            or pairs.keys() != acquisition['pairedEvents'].keys() or pairs.keys() != plan['events'].keys()):
        raise ValueError('Charge handoff differs from sampled event inventory')
    for event, pair in pairs.items():
        raw = acquisition['pairedEvents'][event]
        row = domain['events'][event]
        if pair.keys() != {'direct', 'independent'} or raw.keys() != pair.keys():
            raise ValueError('Incomplete charge handoff pair')
        energies = {}
        for method, record in pair.items():
            measurement = read(checked(record['measurement']))
            original = raw[method]
            original_measurement = read(checked(original['measurement']))
            if (dict(record, measurement=original['measurement']) != original
                    or row['measurements'][method] != original['measurement']
                    or any(measurement[key] != original_measurement[key]
                           for key in ('deck', 'spec', 'waveform', 'process'))):
                raise ValueError('Promoted energy measurement differs from acquisition')
            energies[method] = measurement['signedDiagnosticInternalEnergyJoules']
        delta = sampled.charge.difference(energies['direct'], energies['independent'])
        differences = acquisition['comparisons'][event]
        if (delta > .05 or row['internalEnergy'] != dict(joules=energies, relativeDifference=delta, status='passed')
                or row['status'] != 'passed' or max(differences.values()) > .05
                or row['relativeDifferences'] != dict(charge=differences['chargeRelativeDifference'],
                                                      capacitance=differences['capacitanceRelativeDifference'])):
            raise ValueError('Charge handoff differs from verified comparisons')
    return ref(domain_file)


def verify(point, publication, out):
    with (out / 'sample.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        progress = read(out / 'acquisition-progress.json')
        receipt = out / 'acquisition-readback.json'
        plan = ref(out / 'prepared.json')
        if (progress['stage'] != 'acquired' or progress['point'] != point
                or progress['plan'] != plan or checked(progress['readback']) != receipt):
            raise ValueError('Expected completed charge acquisition for the selected point')
        acquisition = read(receipt)
        replay = read_progress(point, publication, out, include_energy=True)
        events = replay['events']
        if (acquisition['point'] != point or acquisition['plan'] != plan or replay['plan'] != plan
                or events.keys() != acquisition['pairedEvents'].keys() or len(events) != 12):
            raise ValueError('Charge domain and acquisition cover different inputs')
        for event, row in events.items():
            pair = acquisition['pairedEvents'][event]
            if (pair.keys() != {'direct', 'independent'}
                    or row['measurements'] != {method: record['measurement'] for method, record in pair.items()}
                    or row['status'] != 'passed' or row['internalEnergy']['status'] != 'passed'):
                raise ValueError(f'Charge or diagnostic internal energy failed verification for event {event}')
        rebuilt = sampled.charge.assemble(
            read(sampled.ARCHIVE)['contract'], acquisition['pairedEvents'],
            binding_references=[plan, *read(out / 'prepared.json')['bindings']])
        if (acquisition['records'] != rebuilt['records']
                or acquisition['comparisons'] != rebuilt['pairedComparisons']):
            raise ValueError('Archived capacitances or paired differences differ from waveform replay')
        handoff = promotion_inputs(out, receipt, read(sampled.ARCHIVE)['contract'],
                                   [plan, *read(out / 'prepared.json')['bindings']],
                                   acquisition['pairedEvents'], events)
        target = out / 'charge-domain.json'
        save(target, dict(**replay, acquisition=ref(receipt), capacitances=rebuilt['records'], **handoff))
        return ref(target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point')
    parser.add_argument('publication', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.point, args.publication.resolve(), args.out.resolve())))
