"""Acquire paired charge waveforms before the sampled latch is ready for publication."""
import argparse
import fcntl
import json
import os
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
import m02_sample_routed_latch_charge as sampled


def pair_differences(pair, metric, contract):
    direct, independent = [sampled.charge.measured(pair[method], metric, method, contract['pins'])
                           for method in ('direct','independent')]
    return dict(charge=sampled.charge.difference(direct['transform']['signedChargeIntoCellC'],
                                                 independent['transform']['signedChargeIntoCellC']),
                capacitance=sampled.charge.difference(direct['metric']['value'], independent['metric']['value']))


def describe_charge_pair(pair, metric, contract, include_energy):
    row = dict(measurements={method:r['measurement'] for method,r in pair.items()},status='pending')
    if len(pair)==2:
        row['relativeDifferences'] = pair_differences(pair,metric,contract)
        row['status'] = 'passed' if max(row['relativeDifferences'].values())<=.05 else 'failed'
        if include_energy:
            from m02_7t_latch_energy import replay
            energies = {method:replay(record,metric,method,contract['pins'])['signedDiagnosticInternalEnergyJoules']
                        for method,record in pair.items()}
            delta = sampled.charge.difference(energies['direct'],energies['independent'])
            row['internalEnergy'] = dict(joules=energies,relativeDifference=delta,
                                         status='passed' if delta<=.05 else 'failed')
    return row


def prepare_acquisition(point, publication, out):
    if publication.name != 'functional.json':
        from m02_replay_routed_latch_charge import run, report_directory
        run(point, publication, None, out, prepare_only=True)
        return report_directory(out)/'prepared.json'

    function, _, _ = sampled.selected(point, publication)
    template = read(sampled.SOURCE.parents[1]/'receipt.json')
    archive = read(sampled.ARCHIVE)
    refs = {Path(item['path']).name:item for item in archive['bindingReferences']}
    original = sampled.load(refs['request.json'])
    contract = original['contract']
    metrics = sampled.charge.expected_metrics(contract)
    events = {key for key,meta in metrics.items() if meta['category']=='eventEnergy'}
    sampled.require(contract==archive['contract'] and events==archive['pairedEvents'].keys()
                    and events==original['pairedEvents'].keys(), 'Incomplete charge event domain')
    wrapper = out/'model.sp'
    out.mkdir(parents=True,exist_ok=True)
    sampled.materialize(wrapper, '.lib "'+str(checked(function['model']))+'" tt\n')
    sampled.materialize(out/'spinit', checked(refs['spinit']).read_text())
    bindings = [ref(publication),ref(publication.with_name('extracted-latch.json')),
                ref(sampled.ARCHIVE),function['gds'],function['input'],function['modelManifest'],
                function['model'],ref(wrapper),refs['ngspice'],refs['spinit'],ref(out/'spinit'),
                ref(Path(__file__).resolve())]
    plans = {}
    for index,(event,pair) in enumerate(archive['pairedEvents'].items()):
        sampled.require(pair.keys()==sampled.PINS.keys(), 'Missing charge acquisition method')
        plans[event] = {}
        for method,record in pair.items():
            spec = original['pairedEvents'][event][method]
            sampled.require(all(record[k]==spec[k] for k in ('spec','currentColumn','voltageColumn')),
                            'Charge event differs from original specification')
            prefix,pins = sampled.PINS[method]
            sampled.check_deck(record['deck'],template['netlist'],refs['model.sp'],
                               refs['sky130-tt-teaching-cells.spice'],template['master'],prefix,pins)
            text = sampled.bind_extraction(checked(record['deck']).read_text(),template['netlist'],
                                           function,prefix,pins,template['master'])
            deck = out/f'event-{index:02d}-{method}.cir'
            sampled.materialize(deck,text.replace('"'+refs['model.sp']['path']+'"','"'+str(wrapper)+'"'))
            sampled.check_deck(ref(deck),function['input'],ref(wrapper),function['model'],function['master'],prefix,pins)
            plans[event][method] = dict(deck=ref(deck),spec=record['spec'])
    plan = dict(point=point,variables=function['variables'],bindings=bindings,events=plans)
    target = out/'prepared.json'
    if target.is_file():
        sampled.require(read(target)==plan,'Stored folded latch charge inputs differ')
    else:
        save(target,plan)
    return target


def read_progress(point, publication, out, *, include_energy=False):
    plan_file = prepare_acquisition(point, publication, out)
    plan_ref = ref(plan_file)
    plan = read(plan_file)
    for binding in plan['bindings']:
        checked(binding)
    for methods in plan['events'].values():
        for job in methods.values():
            checked(job['deck'])
    function, _, _ = sampled.selected(point, publication)
    archive = read(sampled.ARCHIVE)
    contract = archive['contract']
    metrics = sampled.charge.expected_metrics(contract)
    simulator, = [checked(b) for b in plan['bindings'] if Path(b['path']).name == 'ngspice']
    events = {}
    for index,(event,methods) in enumerate(plan['events'].items()):
        pair = {}
        for method,job in methods.items():
            deck = checked(job['deck'])
            stem = f'event-{index:02d}-{method}-'
            receipts = list(out.glob(stem+'*/measurement.json'))
            for receipt in sorted(receipts, key=lambda p:int(p.parent.name[len(stem):])):
                original = dict(archive['pairedEvents'][event][method], deck=job['deck'])
                record = sampled.charge.reuse(receipt.parent,method,original,deck,metrics[event],contract,
                                              checked(function['input']),simulator,out/'model.sp',lambda *_:deck.read_text())
                if record is not None:
                    pair[method] = record
                    break
        row = describe_charge_pair(pair,metrics[event],contract,include_energy)
        events[event] = row
    sampled.require(ref(plan_file)==plan_ref,'Charge plan changed during readback')
    return dict(point=point,plan=plan_ref,events=events,eligibleForFlow=False)


def acquire(point, publication, out, timeout_seconds=3600):
    # The canonical planner authenticates the decks, physical/model identity and pin order.
    plan_file = prepare_acquisition(point, publication, out)
    plan_ref = ref(plan_file)
    plan = read(plan_file)
    function, _, _ = sampled.selected(point, publication)
    archive = read(sampled.ARCHIVE)
    contract = archive['contract']
    metrics = sampled.charge.expected_metrics(contract)
    simulator, = [checked(b) for b in plan['bindings'] if Path(b['path']).name == 'ngspice']
    pex = checked(function['input'])
    wrapper = out/'model.sp'
    os.environ.update(HOME=str(out), SPICE_SCRIPTS=str(out), NGSPICE_MEAS_PRECISION='17')
    pairs = {}
    progress_file = out/'acquisition-progress.json'
    for index, (event, methods) in enumerate(plan['events'].items()):
        pairs[event] = {}
        for method, job in methods.items():
            status = dict(point=point,plan=plan_ref,eventIndex=index,event=event,method=method,
                          deck=job['deck'],eligibleForFlow=False)
            save(progress_file,dict(status,stage='measuring'))
            try:
                deck = checked(job['deck'])
                original = dict(archive['pairedEvents'][event][method], deck=job['deck'])
                def render(*_):
                    return checked(job['deck']).read_text()
                for attempt in range(1,1000):
                    folder = out/f'event-{index:02d}-{method}-{attempt}'
                    if folder.exists():
                        record = sampled.charge.reuse(folder,method,original,deck,metrics[event],
                                                      contract,pex,simulator,wrapper,render)
                        if record is None:
                            continue
                    else:
                        record = sampled.charge.acquire(folder,method,original,metrics[event],contract,
                                                        simulator,pex,wrapper,timeout_seconds,render)
                    pairs[event][method] = record
                    break
                else:
                    raise ValueError(f'Exhausted charge trials for {event} ({method})')
            except Exception as error:
                save(progress_file,dict(status,stage='failed',error=str(error)))
                raise
            save(progress_file,dict(status,stage='measured',measurement=record['measurement']))
        # Compare each pair immediately so an inconsistent event stops the remaining acquisitions.
        try:
            deltas = pair_differences(pairs[event], metrics[event], contract)
            sampled.require(max(deltas.values())<=.05,'Paired charge/capacitance exceeds fixed 5%')
        except Exception as error:
            save(progress_file,dict(point=point,plan=plan_ref,eventIndex=index,event=event,
                 stage='pair-comparison-failed', measurements=pairs[event],error=str(error),eligibleForFlow=False))
            raise
    result = sampled.charge.assemble(contract,pairs,binding_references=[plan_ref,*plan['bindings']])
    save(out/'acquisition-readback.json', dict(point=point, plan=plan_ref,
         pairedEvents=pairs, comparisons=result['pairedComparisons'], records=result['records'],
         eligibleForFlow=False))
    save(out/'acquisition-progress.json',dict(point=point,plan=plan_ref,stage='acquired',
         readback=ref(out/'acquisition-readback.json'),eligibleForFlow=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point')
    parser.add_argument('publication',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--capacitance-timeout-seconds',type=int,default=3600,help='Wall time per new charge simulation')
    parser.add_argument('--read-progress',action='store_true')
    parser.add_argument('--include-energy',action='store_true',help='Also compare internal energy from completed waveform pairs')
    args = parser.parse_args()
    if args.capacitance_timeout_seconds<=0:
        parser.error('Charge simulation timeout must be positive')
    if args.include_energy and not args.read_progress:
        parser.error('--include-energy requires --read-progress')
    out = args.out.resolve()
    if args.read_progress:
        print(json.dumps(read_progress(args.point,args.publication.resolve(),out,include_energy=args.include_energy),indent=2))
        raise SystemExit(0)
    out.mkdir(parents=True,exist_ok=True)
    with (out/'sample.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        acquire(args.point,args.publication.resolve(),out,args.capacitance_timeout_seconds)
