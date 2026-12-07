"""Run post-layout function and publish both DFFs for a matching routed DOE point."""
import argparse
import fcntl
import json
import subprocess
import sys
from pathlib import Path

from dff_producer_request import ref
from m02_7t_dff_catalog import load
from m02_prepare_9t_access_catalog import save
from m02_sample_dff_requests import inspect_dff_handoff

drivers = Path(__file__).resolve().parents[2] / 'evidence/acg-m02-architecture-doe-v1/m02-48-cell-access'
LATCH_STEPS = ('leakage','charge','energy','constraints','publish','library','floorplan','ibex')
masters = ['research_hierarchical_latch', 'research_nand_dff_reset_v1', 'research_nand_dff_set_v1']


def extend_library(point, publications, seed, out):
    """Extend only the selected thresholds of the two already routed entries."""
    design=ref(drivers.parent/'sampled-cell-identities.json')
    selected,=[p for p in load(design)['points'] if p['pointId']==point]
    variables=selected['variables']
    scale=str(variables['vth0Scale'])
    refs=load(ref(seed))
    catalog=load(refs['catalog'])
    load(refs['recipe'])
    out.mkdir(exist_ok=True,parents=True)
    for kind in ('DFF_RESET','DFF_SET'):
        published=load(publications[kind])
        workflow=load(published['workflow'])
        checked=load(published['verified'])
        entry=published['entry']
        if (workflow['pointId']!=point or workflow['design']!=design or workflow['identity']['variables']!=variables
                or workflow['workflow']['status']!='awaiting-qualification' or entry['function']!=kind
                or workflow['cell']!=entry['id'] or checked['cell']!=entry['id'] or checked['master']!=entry['master']
                or workflow['catalog']!=published['catalog'] or load(published['catalog'])['cells'].count(entry)!=1):
            raise ValueError('Publication does not belong to selected point and function')
        existing,=[e for e in catalog['cells'] if e['id']==entry['id']]
        if {k:v for k,v in existing.items() if k!='config'}!={k:v for k,v in entry.items() if k!='config'}:
            raise ValueError('Published cell differs from existing routed entry')
        config=load(existing['config'])
        incoming=load(entry['config'])
        for c in (config,incoming):
            if any(c['cell'][key]['sha256']!=checked[key] for key in ('gds','lef')):
                raise ValueError('Physical cell differs from published artifacts')
        def static_config(c):
            return dict(c,nativeProfile=load(c['nativeProfile']),charRuntime={
                k:v for k,v in c['charRuntime'].items() if k not in ('bridgeTemplate','coordinateTemplates')})
        if static_config(config)!=static_config(incoming):
            raise ValueError('Routed source or characterization runtime changed')
        request=incoming['charRuntime']['coordinateTemplates'][scale]
        provenance=load(request)['sourceProvenance']
        if provenance['point']!=point or provenance['variables']!=variables or provenance['design']!=design:
            raise ValueError('Different characterization input')
        templates=config['charRuntime']['coordinateTemplates']
        if scale in templates and templates[scale]!=request:
            raise ValueError('Conflicting published request for threshold '+scale)
        if scale not in templates:
            templates[scale]=request
            existing['config']=save(out/(kind+'-config.json'),config)
    catalog_ref=refs['catalog'] if catalog==load(refs['catalog']) else save(out/'catalog.json',catalog)
    return save(out/'catalog-refs.json',dict(catalog=catalog_ref,recipe=refs['recipe']))


def run(point, out, prepare_only, functions, seed):
    subprocess.run([sys.executable, str(drivers / 'check-sequential-function.py'), *masters,
                    '--point', point, '--out', str(functions)], check=True)
    records = {}
    for kind in ('DFF_RESET', 'DFF_SET'):
        measured = out / kind
        args = [sys.executable, str(drivers / 'characterize-routed-dff.py'), kind, str(measured),
                '--point', point, '--function-dir', str(functions)]
        if prepare_only:
            args.append('--prepare-only')
        subprocess.run(args, check=True)
        record = {'input': ref(measured / 'sample/request.base.json')}
        if not prepare_only:
            publication = out / (kind + '-platform')
            subprocess.run([sys.executable, str(drivers / 'publish-windowed-dff.py'), kind,
                            str(publication), '--measured', str(measured)], check=True)
            record['publication'] = ref(publication / 'publication.json')
        records[kind] = record
    function_records = [ref(functions / master / 'receipt.json') for master in masters]
    variables = load(function_records[0])['variables']
    result = dict(point=point, variables=variables, functions=function_records, cells=records)
    if not prepare_only:
        library=out/'library'
        result['libraryInputs']=extend_library(point,{kind:r['publication'] for kind,r in records.items()},
                                               seed,library)
        result['missingMasters']=inspect_dff_handoff(drivers.parent/'sampled-cell-identities.json',point,library,
                                                    group='ibex-core-routed-dffs')
        result['inspection']=ref(library/'post-dff-preflight.json')
    target = out / ('prepared.json' if prepare_only else 'dff-publications.json')
    pending = target.with_suffix('.pending')
    pending.write_text(json.dumps(result, indent=2) + '\n')
    pending.replace(target)


def charge_commands(point, publication, out, preparing):
    from m02_replay_routed_latch_charge import report_directory
    charge=out/'latch-charge'
    reports=report_directory(charge)
    worker=Path(__file__).with_name('m02_sample_routed_latch_charge.py')
    commands=[]
    if reports!=charge:
        worker=worker.with_name('m02_replay_routed_latch_charge.py')
        if not preparing and not (reports/'result.json').is_file():
            acquire=worker.with_name('m02_sample_latch_charge_acquisition.py')
            commands.append([sys.executable,str(acquire),point,str(publication),str(charge)])
    final=[sys.executable,str(worker),point,str(publication),str(out/'latch-leakage/timing-and-leakage.json'),str(charge)]
    commands.append(final+(['--prepare-only'] if preparing else []))
    return commands


def replay_energy(charge_directory, directory):
    """Resume an interrupted energy replay and bind each result to its measured charge event."""
    from m02_sample_latch import acquisition_attempt
    from m02_7t_latch_energy import replay, difference, expected_metrics, assemble
    from m02_7t_dff_catalog import read
    from m02_replay_routed_latch_charge import report_directory
    reports = report_directory(charge_directory)
    if reports != charge_directory:
        directory = reports/'energy'
    charge_file = reports/'request.json'
    charge = read(charge_file)
    contract = charge['contract']
    bindings = charge['bindingReferences']
    if assemble(contract,charge['pairedEvents'],binding_references=bindings)!=read(reports/'result.json'):
        raise ValueError('Input charge result differs from the measured waveforms')
    attempt = acquisition_attempt(directory,'result.json')
    if not attempt.is_dir():
        subprocess.run([sys.executable,str(Path(__file__).with_name('m02_7t_latch_energy.py')),
                        str(charge_file),str(attempt)],check=True)
    request = read(attempt/'request.json')
    expected = expected_metrics(contract)
    comparisons = {}
    for key, methods in charge['pairedEvents'].items():
        energies = {}
        for method, record in methods.items():
            revised = request['pairedEvents'][key][method]
            measured = replay(record,expected[key],method,contract['pins'])
            if (revised!={**record,'measurement':revised['measurement']} or load(revised['measurement'])!=measured):
                raise ValueError('Energy replay differs from original event or waveform')
            energies[method] = measured['signedDiagnosticInternalEnergyJoules']
        delta = difference(energies['direct'],energies['independent'])
        if delta>.05:
            raise ValueError('Paired energy comparison exceeds tolerance')
        comparisons[key]=dict(energies,relativeDifference=delta)
    if (request!={**charge,'pairedEvents':request['pairedEvents'],'powerStateReference':'output-pin'}
            or request['pairedEvents'].keys()!=charge['pairedEvents'].keys()
            or any(methods.keys()!={'direct','independent'} for methods in request['pairedEvents'].values())
            or comparisons!=read(attempt/'comparison.json')
            or assemble(contract,request['pairedEvents'],binding_references=bindings)!=read(attempt/'result.json')):
        raise ValueError('Energy report differs from its paired acquisitions')
    return dict(charge=ref(charge_file),request=ref(attempt/'request.json'),
                result=ref(attempt/'result.json'),comparison=ref(attempt/'comparison.json'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point')
    parser.add_argument('out', type=Path)
    parser.add_argument('--function-dir', type=Path)
    parser.add_argument('--library-seed', type=Path, default=drivers/'library-dff-v2/catalog-refs.json',
                        help='Catalog references of the preceding routed DFF library')
    continuation = parser.add_mutually_exclusive_group()
    continuation.add_argument('--latch-through',choices=('prepare',*LATCH_STEPS),
                              help='Prepare all latch inputs or run to the selected measurement, publication, library or chip stage')
    continuation.add_argument('--latch-timing',choices=('prepare','measure'),
                        help='Continue after DFF publication using the same point and routed latch')
    parser.add_argument('--runtime-source',type=Path,help='Verified archive inventory for latch publication')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--seed',type=int,choices=(1,2,3),help='Run both Ibex branches for one assigned seed')
    args = parser.parse_args()
    if args.seed is not None and args.latch_through!='ibex':
        parser.error('--seed requires the ibex stage')
    latch_stage = args.latch_timing or args.latch_through
    preparing = args.latch_through=='prepare'
    steps = LATCH_STEPS[:LATCH_STEPS.index(args.latch_through)+1] if args.latch_through in LATCH_STEPS else ()
    if args.prepare_only and latch_stage:
        parser.error('Latch timing requires the published DFF handoff')
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    functions = args.function_dir.resolve() if args.function_dir else out / 'functions'
    with (out / 'sample.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        publication = out/'dff-publications.json'
        if not latch_stage or not publication.is_file():
            run(args.point, out, args.prepare_only, functions, args.library_seed.resolve())
        if latch_stage:
            worker = Path(__file__).with_name('m02_sample_routed_latch_timing.py')
            command = [sys.executable, str(worker), args.point, str(publication), str(out/'latch-timing')]
            if latch_stage=='prepare':
                command.append('--prepare-only')
            subprocess.run(command,check=True)
        if args.latch_through:
            worker = Path(__file__).with_name('m02_sample_routed_latch_leakage.py')
            command = [sys.executable,str(worker),args.point,str(publication),
                       str(out/'latch-timing/timing-domain.json'),str(out/'latch-leakage')]
            if latch_stage=='prepare':
                command.append('--prepare-only')
            subprocess.run(command,check=True)
        if preparing or 'charge' in steps:
            for command in charge_commands(args.point,publication,out,preparing):
                subprocess.run(command,check=True)
        if 'energy' in steps:
            from m02_replay_routed_latch_charge import energy_receipt
            save(energy_receipt(out),replay_energy(out/'latch-charge',out/'latch-energy'))
        if preparing or 'constraints' in steps:
            worker = Path(__file__).with_name('m02_sample_routed_latch_constraints.py')
            command = [sys.executable,str(worker),args.point,str(publication),
                       str(out/'latch-leakage/prepared.json'),str(out/'latch-constraints')]
            if latch_stage=='prepare':
                command.append('--prepare-only')
            subprocess.run(command,check=True)
        if 'publish' in steps:
            command=[sys.executable,str(drivers/'publish-windowed-latch.py'),'--sample',str(out)]
            if args.runtime_source:
                command.extend(['--runtime-source',str(args.runtime_source.resolve())])
            subprocess.run(command,check=True)
        if 'library' in steps:
            command=[sys.executable,str(drivers/'build-windowed-library.py'),'--sample',str(out),
                     '--through',args.latch_through]
            if args.runtime_source:
                command.extend(['--runtime-source',str(args.runtime_source.resolve())])
            if args.seed is not None:
                command.extend(['--seed',str(args.seed)])
            subprocess.run(command,check=True)
