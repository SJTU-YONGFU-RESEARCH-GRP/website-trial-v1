"""Acquire and publish the latch at the exact model scale of a measured DOE point."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from dff_producer_request import verify
from m02_7t_dff_catalog import load, read, ref
from m02_7t_latch_assembly_v1 import check_refs
from m02_7t_latch_constraint import ROOT, KITS, RESUMABLE_DEADLINE, constraint_attempt

TOOLS = Path(__file__).resolve().parent
EVIDENCE = TOOLS.parents[1]/'evidence'
STAGES = ('timing','leakage','constraints','capacitance','publish','ibex')


def run(driver, *args, pass_fds=()):
    env = dict(os.environ, PYTHONPATH=str(TOOLS)+os.pathsep+os.environ.get('PYTHONPATH',''), OMP_NUM_THREADS='1')
    subprocess.run([sys.executable,str(driver),*map(str,args)],env=env,check=True,pass_fds=pass_fds)


def publication_attempt(root):
    """Keep incomplete attempts intact. Reuse only an existing successful cell workflow."""
    index = 1
    while True:
        name = 'latch-publication' if index == 1 else f'latch-publication-attempt-{index}'
        attempt = root/name
        if not attempt.exists():
            return attempt
        receipt = attempt/'workflow/receipt.json'
        if receipt.is_file() and read(receipt)['workflow']['status']=='awaiting-qualification':
            return attempt
        index += 1


def prepare_ibex(library, parent, point=None):
    """Resolve the frozen Ibex inputs and preserve any interrupted preparation."""
    from m02_release_measured_libraries import next_attempt, reusable_synthesis, run as run_stage
    if point:
        prefix = point + '-ibex'
        published = parent/prefix
        if published.exists():
            out = published.resolve(strict=True)
        else:
            out = reusable_synthesis(parent, point, library, measured_domain=True)
            if out is None:
                out = next_attempt(parent, prefix)
    else:
        index = 1
        out = parent/'ibex-inputs-attempt-1'
        while out.exists() and not (out/'inputs.json').is_file():
            index += 1
            out = parent/f'ibex-inputs-attempt-{index}'
    options=['--prepare-only','--measured-buffer-domain']
    if out.exists():
        options.append('--resume-prepared')
    run_stage('m02_ibex_synthesis_from_export.py',library,out,*options)
    return ref(out/'inputs.json')


def build_published_library(root, publication, refs_file, measurement, cell_evidence, group_id='ibex-core-required', *, library_only=False, verify_pins=False):
    from m02_platform_environment import platform_env
    runtime = platform_env()
    refs = read(refs_file)
    variables = measurement['variables']
    group_args = ['--library-group',group_id]
    from m02_ibex_finish_from_floorplan import save
    verifier = EVIDENCE/'acg-m02-architecture-doe-v1/verify-coordinate-group.mts'
    admission_file=publication/'library-admission.json'
    if not admission_file.exists():
        queue_ref=publication/'queue-location.json'
        if not queue_ref.exists():
            queues=Path.home()/'dtco-m2-inputs/platform-runs'
            queues.mkdir(parents=True,exist_ok=True)
            save(queue_ref,dict(path=tempfile.mkdtemp(prefix='acg-sampled-library-',dir=queues)))
        completed = subprocess.run(['node','--import','tsx',str(verifier),str(refs_file),'--admit-point',
                                measurement['point'],'--store-queue',read(queue_ref)['path'],*group_args],env=runtime,cwd=TOOLS.parents[1],check=True,stdout=subprocess.PIPE,text=True)
        admission=json.loads(completed.stdout)
        save(admission_file,admission)
    admission=read(admission_file)
    if (admission['point']['preparation']['groupId']!=group_id or admission['catalog']!=refs['catalog'] or admission['recipe']!=refs['recipe']
            or admission['point']['pointId']!=measurement['point']
            or admission['point']['preparation']['variables']!=variables):
        raise ValueError('Admission receipt differs from measured library')
    save(root/'latch-admission.json',dict(point=measurement['point'],design=measurement['design'],
         admission=ref(admission_file),**cell_evidence))
    library_out=publication/'library'
    env=dict(runtime,M02_LIBRARY_ADMISSION=str(admission_file),M02_LIBRARY_OUT=str(library_out))
    for key in ('M02_LIBRARY_COORDINATE','M02_LIBRARY_MANIFEST','M02_LIBRARY_CELLS','M02_VERIFY_QUEUE_ONLY'):
        env.pop(key,None)
    built_file=library_out/'receipt.json'
    previous=read(built_file) if built_file.is_file() else None
    def check_binding(built):
        prepared=admission['point']['preparation']
        if (built['preparation']['id']!=prepared['id'] or prepared['id']!=admission['repeatId']
                or built['variables']!=variables or built['pointId']!=measurement['point']
                or built['admission']!=ref(admission_file) or built['catalog']!=refs['catalog']
                or built['recipe']!=refs['recipe'] or built['preparationManifest']!=prepared['manifest']
                or any(built[k]!=admission['queue'][k] for k in ('databasePath','storageRoot'))):
            raise ValueError('Library receipt differs from the admitted experiment')
    if previous is not None:
        check_binding(previous)
    if previous is not None and previous['preparation']['status']=='constructed':
        # Recover any unfinished export/archive without changing the durable preparation receipt.
        subprocess.run(['node','--import','tsx',str(TOOLS/'m02-export-library.mjs'),str(library_out)],
                       env=runtime,cwd=TOOLS.parents[1],check=True)
        from m02_archive_library_views import archive
        archive(library_out)
    else:
        if previous is not None and previous['preparation']['status']=='blocked':
            env['M02_RETRY_ADMITTED_LIBRARY']='1'
        env['M02_LIBRARY_EXPORT']='1'
        subprocess.run(['node','--import','tsx',str(TOOLS/'run-real-library-preparation.mjs')],
                       env=env,cwd=TOOLS.parents[1],check=True)
        check_binding(read(built_file))
    from m02_ibex_synthesis_from_export import verify_export
    masters,site,files=verify_export(library_out)
    selection = read(library_out/'export'/'library-manifest.json')['selection']
    if verify_pins or selection['imageDigest'] is None or cell_evidence.get('dualPublications'):
        prototype = load(load(refs['recipe'])['prototype'])
        binary = load(prototype['execution']['common']['toolchain'])['openroad']
        verify(binary)
        subprocess.run([binary['path'], '-exit', '-python', str(TOOLS/'m02_library_pin_readback.py')],
                       env=dict(runtime, M02_LIBRARY_RECEIPT=str(built_file.resolve())), check=True)
    save(root/'sampled-library.json',dict(point=measurement['point'],variables=variables,
         admission=ref(admission_file),receipt=ref(library_out/'receipt.json'),masters=masters,
         site=site,views={role:ref(file) for role,file in files.items()}))
    if not library_only:
        floorplan_from_library(root,measurement,library_out)


def verify_common_gds(library):
    from m02_ibex_finish_from_floorplan import checked
    from scan_ibex_inputs import gds_cells
    reader = shutil.which('klayout')
    if reader is None:
        raise ValueError('KLayout is required to inspect the exported GDS')
    geometry = gds_cells(reader, [checked(library['views']['commonGds'])])
    missing = sorted(set(library['masters'].values()) - geometry)
    if missing:
        raise ValueError('Exported GDS lacks geometry for: ' + ', '.join(missing))
    return ref(Path(reader))


def floorplan_from_library(root, measurement, library_out, *, expected_buffer_domain=None):
    from m02_architecture_doe import create_design
    from m02_ibex_finish_from_floorplan import checked, paired_settings, save, write_sample_requests
    publication = library_out.parent
    library_file = root/'sampled-library.json'
    library = read(library_file)
    if checked(library['receipt']) != (library_out/'receipt.json').resolve():
        raise ValueError('Selected library differs from the Ibex floorplan input')
    verify_common_gds(library)
    variables = measurement['variables']
    # The admission command uses the fixed seed-41 campaign with physical seeds 1, 2 and 3.
    design_file=publication/'ibex-doe.json'
    campaign=create_design(41,[1,2,3])
    if [p['variables'] for p in campaign['points'] if p['pointId']==measurement['point']]!=[variables]:
        raise ValueError('Library point differs from the admitted seed-41 experiment')
    if design_file.exists() and read(design_file)!=campaign:
        raise ValueError('Stored experiment differs from the submitted DOE')
    save(design_file,campaign)
    requests=write_sample_requests(design_file,measurement['point'],publication/'paired-runs')
    save(root/'sampled-ibex-requests.json',dict(library=ref(root/'sampled-library.json'),requests=requests))
    from m02_placement_stream import prepare, required
    backend = publication
    if required(library_out):
        stream = prepare(library_out)
        backend = publication/('ibex-stream-'+stream['stream']['sha256'])
        backend.mkdir(exist_ok=True)
    prepared=prepare_ibex(library_out,backend,measurement['point'])
    inputs = read(checked(prepared))
    if expected_buffer_domain is not None:
        actual = inputs.get('bufferDomain') or {}
        for key, expected in expected_buffer_domain.items():
            if actual.get(key) != expected:
                raise ValueError('Prepared Ibex buffer domain differs from the published measurement: '+key)
    for request in requests:
        paired_settings(inputs, request)
    save(root/'sampled-ibex-inputs.json',dict(point=measurement['point'],design=measurement['design'],
         variables=variables,library=ref(root/'sampled-library.json'),inputs=prepared))
    from m02_release_measured_libraries import synthesize_point
    physical=synthesize_point(backend,measurement['point'],library_out,measured_domain=True,
                              expected_attempt=prepared)
    if physical['inputs'] != prepared:
        raise ValueError('Ibex floorplan used a different synthesis attempt than its prepared inputs')
    save(root/'sampled-ibex-floorplan.json',dict(point=measurement['point'],design=measurement['design'],
         variables=variables,library=ref(root/'sampled-library.json'),**physical))


def acquisition_attempt(directory, receipt):
    attempt = directory
    index = 1
    while attempt.exists() and not (attempt/receipt).is_file():
        index += 1
        attempt = directory.with_name(f'{directory.name}-attempt-{index}')
    return attempt


def measured_timing_result(physical):
    return acquisition_attempt(physical/'timing-crosscheck','result.json')/'result.json'


class LeakageGridDisagreement(ValueError):
    """The two simulation grids disagree despite valid quiet windows on each grid."""


def verify_direct_leakage(source, model, pex, steps=(80,40)):
    from m02_7t_latch_assembly_v1 import check_refs
    from m02_7t_latch_leakage_crosscheck import STATES
    data = read(source)
    for binding in (ref(model),pex):
        if data['inputs'].get(binding['path']) != binding['sha256']:
            raise ValueError('Leakage acquisition uses a different sampled model or extraction')
    if set(data['states']) != set(STATES):
        raise ValueError('Direct leakage acquisition lacks six measured states')
    check_refs(data['inputs'])
    from math import isfinite
    failures = []
    for name, state in data['states'].items():
        verify(state)
        cases = state['cases']
        if tuple(c['stepPs'] for c in cases) != steps or any(c['valid'] is not True for c in cases):
            raise ValueError(f'Invalid leakage measurement grid or quiet window for {name} at {source}')
        powers = [c['waveformWatts'] for c in cases]
        if any(len(row)!=2 or not all(isfinite(x) and x>=0 for x in row) for row in powers):
            raise ValueError(f'Invalid leakage powers for {name}')
        agree = all(max(a,b)>0 and abs(a-b)/max(a,b)<=0.05 for a,b in zip(*powers))
        if agree is not state['passed']:
            raise ValueError(f'Leakage convergence decision differs from measured powers for {name}')
        if not agree:
            if any(max(a,b)==0 for a,b in zip(*powers)):
                raise ValueError(f'Indeterminate leakage comparison for {name}')
            details = ', '.join(f"{c['stepPs']} ps windows {c['waveformWatts']} W" for c in cases)
            failures.append(f'{name}: {details}')
    if data['complete'] is not (not failures):
        raise ValueError('Direct leakage completion differs from its six measured states')
    if failures:
        raise LeakageGridDisagreement(f'Direct leakage acquisition incomplete at {source}: ' + '; '.join(failures))


def verify_independent_leakage_grid(pair, direct, windows_ns, model_entry, pex):
    """Check the archived simulator command against the fine grid and source circuit."""
    from decimal import Decimal
    fine = direct['cases'][-1]['stepPs']
    step = Decimal(fine).scaleb(-12)
    stop = Decimal(windows_ns[-1][-1] + 1).scaleb(-9)
    native = load(pair['independent'])
    if Decimal(str(native['case']['stepSeconds'])) != step:
        raise ValueError('Independent leakage request uses a different simulation step')
    report = load(pair['report'])
    directory = Path(pair['report']['path']).parent
    executed = Path(pair['independent']['path']).with_name('actual.cir')
    digest = report['artifacts'][str(executed.relative_to(directory))]
    check_refs({executed: digest})
    text = executed.read_text()
    commands = re.findall(r'(?im)^\s*tran[ \t]+([^\r\n]+)$', text)
    if len(commands)!=1 or list(map(Decimal,commands[0].split())) != [step,stop,Decimal(0),step]:
        raise ValueError('Executed independent leakage grid differs from the direct acquisition')
    includes = re.findall(r'(?im)^\s*\.include\s+"([^"]+)"\s*$', text)
    if sorted(includes) != sorted([model_entry['path'],pex['path']]):
        raise ValueError('Executed independent leakage circuit differs from the sampled model or extraction')


def advance_leakage(work, out, model, pex, height, independent):
    from sequential_latch_promotion_v1 import leakage_value
    with (out/'.leakage.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        drivers = TOOLS
        if height==9:
            drivers = EVIDENCE/'acg-m02-9t-latch-coordinate-v1/settling-801ns-v1'
            policy = read(drivers/'derivation.json')
            check_refs(policy['drivers'])
            check_refs({str(drivers/'kit/lock.json'):policy['runtimeLock']})
        direct = acquisition_attempt(out/('leakage-801ns' if height==9 else 'leakage'),'result.json')
        source = direct/'result.json'
        if not source.is_file():
            try:
                run(drivers/'m02_7t_latch_leakage.py',work,direct,'--measured-model',model,pass_fds=(lock.fileno(),))
            except subprocess.CalledProcessError:
                if not source.is_file() or read(source)['complete']:
                    raise
        try:
            verify_direct_leakage(source,model,pex)
        except LeakageGridDisagreement:
            if height != 9:
                raise
            fine = drivers.parent/'settling-801ns-fine-grid-v1'
            check_refs({fine/'derivation.json':'29b91c2e1c3a283aad65a9d3c02161ce0643b346afb684f3dd1133892a2bf889'})
            check_refs(read(fine/'derivation.json')['drivers'])
            if read(source)['inputs'].get(str(drivers/'m02_7t_latch_leakage.py')) != ref(drivers/'m02_7t_latch_leakage.py')['sha256']:
                raise ValueError('Unexpected coarse-grid acquisition driver')
            direct = acquisition_attempt(out/'leakage-801ns-20-10ps','result.json')
            source = direct/'result.json'
            drivers = fine
            if not source.is_file():
                run(drivers/'m02_7t_latch_leakage.py',work,direct,'--measured-model',model,pass_fds=(lock.fileno(),))
            if read(source)['inputs'].get(str(drivers/'m02_7t_latch_leakage.py')) != ref(drivers/'m02_7t_latch_leakage.py')['sha256']:
                raise ValueError('Unexpected fine-grid acquisition driver')
            verify_direct_leakage(source,model,pex,(20,10))
        attempt = acquisition_attempt(independent,'leakage.json')
        if not (attempt/'leakage.json').is_file():
            run(drivers/'m02_7t_latch_leakage_crosscheck.py',source,attempt,*(['--nine-track'] if height==9 else []),
                pass_fds=(lock.fileno(),))
        pairs = read(attempt/'leakage.json')
        direct_result = read(source)
        if pairs.keys()!=direct_result['states'].keys():
            raise ValueError('Independent leakage acquisition lacks a measured state')
        binding = ref(source)
        model_entry = read(model)['modelEntry']
        for name,pair in pairs.items():
            verify_independent_leakage_grid(pair,direct_result['states'][name],direct_result['windowsNs'],model_entry,pex)
            if load(pair['direct'])['source']!=binding:
                raise ValueError('Independent leakage acquisition uses a different direct measurement')
            leakage_value(pair,name)


def capacitance_progress(out, point, model, pex_binding, include_energy):
    import m02_7t_latch_capacitance as charge
    from m02_ibex_finish_from_floorplan import checked
    from m02_sample_latch_charge_acquisition import describe_charge_pair
    template = checked(dict(path=str(charge.TEMPLATES),sha256=charge.TEMPLATE_SHA))
    inventory = read(template)
    contract = inventory['contract']
    expected = {k:v for k,v in charge.expected_metrics(contract).items() if v['category']=='eventEnergy'}
    if expected.keys()!=inventory['pairedEvents'].keys():
        raise ValueError('Incomplete baseline latch event inventory')
    pex = checked(pex_binding)
    model_entry = checked(read(model)['modelEntry'])
    simulator = checked(read(charge.functional.TEMPLATE)['bindings']['simulator'])
    attempts = []
    directory = out/'capacitance'
    while directory.is_dir():
        attempts.append(directory)
        directory = out/f'capacitance-attempt-{len(attempts)+1}'
    events = {}
    pending = []
    failures = []
    for index,(event,methods) in enumerate(inventory['pairedEvents'].items()):
        pair = {}
        for method,original in methods.items():
            name = f'event-{index:02d}-{method}'
            template_deck = checked(original['deck'])
            for attempt in reversed(attempts):
                folder = attempt/name
                if method not in pair:
                    record = charge.reuse(folder,method,original,template_deck,expected[event],contract,
                                          pex,simulator,str(model_entry))
                    if record:
                        pair[method] = record
                status_file = folder/'ngspice.status.json'
                if not status_file.is_file() or (folder/'measurement.json').is_file():
                    continue
                status = read(status_file)
                if status['exitCode']==0 and not status['timedOutOrMemoryGuard']:
                    continue
                if (status['argv']!=[str(simulator),'-b',str(folder/'bench.cir')]
                        or (folder/'bench.cir').read_text()!=charge.mapped(template_deck,pex,method=='independent',str(model_entry))
                        or checked(status['log'])!=folder/'ngspice.log'):
                    raise ValueError('Failed capacitance run belongs to a different acquisition')
                failures.append(dict(event=event,method=method,attempt=attempt.name,process=ref(status_file),
                                     elapsedSeconds=status['elapsedSeconds'],exitCode=status['exitCode'],
                                     timedOutOrMemoryGuard=status['timedOutOrMemoryGuard']))
            if method not in pair:
                pending.append(dict(index=index,event=event,method=method))
        events[event] = describe_charge_pair(pair,expected[event],contract,include_energy)
    return dict(point=point,model=ref(model),pex=pex_binding,events=events,pendingMeasurements=pending,
                priorFailedInvocations=failures,eligibleForFlow=False)


def advance_capacitance(work, directory, model, pex, timeout_seconds):
    from sequential_latch_capacitance_v1 import assemble
    with (directory.parent/'.capacitance.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        previous = []
        attempt = directory
        while attempt.exists() and not (attempt/'result.json').is_file():
            previous.append(attempt)
            attempt = directory.with_name(f'{directory.name}-attempt-{len(previous)+1}')
        if not attempt.exists():
            reuse = [arg for root in reversed(previous) for arg in ('--reuse',root)]
            run(TOOLS/'m02_7t_latch_capacitance.py',work,attempt,'--measured-model',model,*reuse,
                '--timeout-seconds',timeout_seconds,
                pass_fds=(lock.fileno(),))
        request = read(attempt/'request.json')
        bindings = request['bindingReferences']
        if not all(binding in bindings for binding in (ref(model),read(model)['modelEntry'],pex)):
            raise ValueError('Capacitance acquisition uses a different sampled model or extraction')
        if assemble(request['contract'],request['pairedEvents'],binding_references=bindings)!=read(attempt/'result.json'):
            raise ValueError('Capacitance result differs from its paired measurements')


def advance_constraints(work, directory, model):
    directory.mkdir(exist_ok=True)
    for arc in KITS:
        with (directory/f'.{arc}.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            attempt = constraint_attempt(directory,arc)
            while True:
                try:
                    run(TOOLS/'m02_7t_latch_constraint.py',work,attempt,arc,'--measured-model',model,
                        '--resume','--wall-seconds','3600',pass_fds=(lock.fileno(),))
                    break
                except subprocess.CalledProcessError as exc:
                    if exc.returncode != RESUMABLE_DEADLINE:
                        raise
                    print(f'Resuming {arc} from verified trials after the arc deadline', flush=True)


def advance_timing(work, directory, model, pex):
    from m02_7t_latch_assembly_v1 import check_refs
    from m02_7t_latch_timing_crosscheck import ARCS
    from m02_ibex_finish_from_floorplan import save
    from sequential_bridge_contract import expected_metrics
    from sequential_latch_promotion_v1 import timing_records
    from m02_7t_latch_measure_v1 import TEMPLATE
    with (directory.parent/'.timing.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        attempt = acquisition_attempt(directory,'result.json')
        if not attempt.exists():
            run(TOOLS/'m02_7t_latch_timing_crosscheck.py',work,attempt,'--measured-model',model,
                pass_fds=(lock.fileno(),))
        result = read(attempt/'result.json')
        for binding in (ref(model),pex):
            if result['inputs'].get(binding['path']) != binding['sha256']:
                raise ValueError('Timing acquisition uses a different sampled model or extraction')
        check_refs(result['inputs'])
        expected = {arc+'-'+level for arc in ARCS for level in ('fine','coarse')}
        folders = [Path(item['direct.cir']['path']).parent for item in result['runs']]
        if len(folders)!=8 or {p.name for p in folders}!=expected or any(
                Path(r['path']).parent!=folder for folder,item in zip(folders,result['runs']) for r in item.values()):
            raise ValueError('Timing acquisition lacks a complete set of paired waveforms')
        records = timing_records(ref(attempt/'result.json'),expected_metrics(read(TEMPLATE)['contract'],'timing_only'))
        if attempt != directory:
            save(directory/'result.json',result)
        replay = directory/'replay.json'
        if replay.exists() and read(replay)!=records:
            raise ValueError('Timing replay differs from measured results')
        if not replay.exists():
            save(replay,records)
        return records


def read_constraint_trials(attempt, arc, command):
    result_file = attempt/'result.json'
    binding = ref(result_file) if result_file.is_file() else None
    if arc != 'pulse_G_high' and binding is not None:
        subprocess.run([*command,'--verify-trials'],check=True,stdout=subprocess.DEVNULL)
        result = load(binding)
        bracket = result['bracket']
        replay = dict(arc=result['arc'],verifiedTrials=len(result['trials']),nextTrial=None,
                      request=result['request'],result=binding,failedSeconds=bracket['failedSeconds'],
                      passedSeconds=bracket['passedSeconds'],crossPath=bracket['crossPath'])
    else:
        replay = json.loads(subprocess.check_output([*command,'--verify-prefix'], text=True))
        if arc == 'pulse_G_high' and binding is not None:
            record = load(binding)
            if (record['arc'] != arc or record['request'] != replay['request']
                    or record['trials'] != read(attempt/'trials.json') or replay['nextTrial'] is not None):
                raise ValueError('High-pulse result differs from the verified trials')
            replay.update(result=binding,recordedStatus=record['status'])
            if record['status'] == 'TESTED_CONSERVATIVE_WIDTH_ONLY':
                from m02_latch_isolation_control import verify_control
                from sequential_latch_promotion_v1 import tested_high_width
                control = verify_control(binding)
                width, evidence = tested_high_width(binding)
                replay.update(testedWidthSeconds=width,thresholdBoundaryKnown=evidence['thresholdBoundaryKnown'],
                              transparentControl=control)

    if replay['arc'] != arc or replay['request'] != ref(attempt/'request.json'):
        raise ValueError('Constraint trial history differs from the selected measurement')
    return replay


def process(root, stages, capacitance_timeout=None, *, library_only=False, read_progress=False, include_energy=False):
    if read_progress and stages not in ({'constraints'},{'capacitance'}):
        raise ValueError("Read-only progress requires a single constraints or capacitance stage")
    if include_energy and not (read_progress and stages=={'capacitance'}):
        raise ValueError('Energy readback requires capacitance progress')
    if capacitance_timeout is not None and capacitance_timeout <= 0:
        raise ValueError('Capacitance timeout must be positive')
    measurement = read(root/'measurement.json')
    verify(measurement)
    design = load(measurement['design'])
    point, = [p for p in design['points'] if p['pointId']==measurement['point']]
    variables = point['variables']
    if variables!=measurement['variables'] or design['catalog']!=measurement['catalog']:
        raise ValueError('Point differs from measurement campaign')
    height = variables['cell_height_tracks']
    model = root/'DFF_RESET/request.json'
    if ref(model)!=measurement['cells']['DFF_RESET']['request']:
        raise ValueError('Wrong model request')
    variant = read(model)['sourceProvenance']['thresholdVariant']
    if variant['scale']!=str(variables['vth0Scale']) or variant['platformManifest']!=measurement['modelManifest']:
        raise ValueError('Measured threshold differs from the requested model')
    seed = root/'catalog'
    refs_file = root/'catalog-refs.json'
    if refs_file.is_file():
        refs = read(refs_file)
        chosen = Path(refs['catalog']['path']).parent
        if (chosen not in (seed,root/'catalog-verified-runtime',root/'catalog-pinned-latch')
                or refs['catalog']!=ref(chosen/'experimental-catalog.json')
                or refs['recipe']!=ref(chosen/'recipe.json')
                or refs['recipe']['sha256']!=design['recipe']['sha256']):
            raise ValueError('Latch handoff differs from the measured DFF catalog')
        seed=chosen
    catalog = read(seed/'experimental-catalog.json')
    cell, = [c for c in catalog['cells'] if c['height']==height and c['function']=='LATCH_N']
    cfg = load(cell['config'])
    work = ROOT if height==9 else Path(load(cfg['layoutGeneration']['request'])['cell']['pex']['path']).parents[2]
    out = root/'LATCH_N'
    if read_progress and stages=={'capacitance'}:
        pex = load(cfg['layoutGeneration']['request'])['cell']['pex']
        print(json.dumps(capacitance_progress(out,measurement['point'],model,pex,include_energy),indent=2))
        return
    if read_progress:
        prefixes = {}
        for arc in KITS:
            attempt = constraint_attempt(out/'constraints', arc)
            if not (attempt/'trials.json').is_file():
                continue
            command = [sys.executable, str(TOOLS/'m02_7t_latch_constraint.py'), str(work), str(attempt),
                       arc, '--measured-model', str(model), '--resume']
            replay = read_constraint_trials(attempt,arc,command)
            prefixes[arc] = replay
        print(json.dumps(dict(point=measurement['point'], verifiedPrefixes=prefixes,
                              withoutTrials=[arc for arc in KITS if arc not in prefixes]), indent=2))
        return
    out.mkdir(exist_ok=True)
    leakage_dir = out/('leakage-independent-801ns' if height==9 else 'leakage-independent')
    if 'timing' in stages:
        advance_timing(work,out/'timing-crosscheck',model,load(cfg['layoutGeneration']['request'])['cell']['pex'])
    if 'leakage' in stages:
        advance_leakage(work,out,model,load(cfg['layoutGeneration']['request'])['cell']['pex'],height,leakage_dir)
    charge_args = (work,out/'capacitance',model,load(cfg['layoutGeneration']['request'])['cell']['pex'],
                   capacitance_timeout or 900) if 'capacitance' in stages else None
    if 'constraints' in stages and charge_args:
        # Both acquisitions have separate locks and output directories. Publish after both finish.
        with ThreadPoolExecutor(max_workers=1) as workers:
            charge = workers.submit(advance_capacitance,*charge_args)
            advance_constraints(work,out/'constraints',model)
            charge.result()
    elif 'constraints' in stages:
        advance_constraints(work,out/'constraints',model)
    elif charge_args:
        advance_capacitance(*charge_args)
    if 'publish' in stages:
        with (root/'.latch-publication.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            geometry = ['--geometry-audit',EVIDENCE/'acg-m02-9t-latch-coordinate-v1/geometry.json'] if height==9 else []
            publication = publication_attempt(root)
            if not publication.exists():
                run(TOOLS/'m02_publish_latch_coordinate.py',seed,out,acquisition_attempt(out/'capacitance','result.json')/'request.json',model,
                    publication,'--height',height,'--design',measurement['design']['path'],'--point',measurement['point'],'--leakage',acquisition_attempt(leakage_dir,'leakage.json')/'leakage.json',*geometry)
            else:
                run(TOOLS/'m02_verify_latch_publication.py',publication/'workflow',publication/'producer',
                    publication/'published-check.json')
                run(TOOLS/'m02_read_latch_power.py',publication,publication/'power-readback','--publication')
                run(TOOLS/'m02_latch_paired_liberty.py',publication,publication/'paired-liberty')
            final_catalog = publication/'catalog'
            refs = dict(recipe=ref(final_catalog/'recipe.json'),catalog=ref(final_catalog/'experimental-catalog.json'))
            receipt = read(publication/'workflow/receipt.json')
            if (receipt['catalog']!=refs['catalog'] or receipt['identity']['variables']!=variables
                    or receipt.get('design')!=measurement['design'] or receipt.get('pointId')!=measurement['point']):
                raise ValueError('Published latch workflow differs from the measured coordinate')
            refs_file = publication/'catalog-refs.json'
            refs_file.write_text(json.dumps(refs,indent=2)+'\n')
            published_entry, = [c for c in load(refs['catalog'])['cells'] if c['id']==cell['id']]
            if load(published_entry['config'])['charRuntime']['coordinateTemplates'][variant['scale']] != ref(publication/'request.json'):
                raise ValueError('Final catalog does not select this sample latch')
            build_published_library(root,publication,refs_file,measurement,dict(workflow=ref(publication/'workflow/receipt.json'),
                power=ref(publication/'power-readback/power-readback.json'),paired=ref(publication/'paired-liberty/comparison.json')),
                library_only=library_only)

    if 'ibex' in stages:
        from m02_sampled_ibex_pairs import advance
        advance(root)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('measurement_directory',type=Path)
    parser.add_argument('--stage',choices=STAGES,action='append',help='Run selected stages in dependency order using existing measurements')
    parser.add_argument('--capacitance-timeout-seconds',type=int,help='Wall time per input-charge simulation')
    parser.add_argument('--read-progress', action='store_true', help='Replay available constraint trials or paired charge measurements without a worker lock')
    parser.add_argument('--include-energy',action='store_true',help='Replay paired event energy alongside capacitance')
    args=parser.parse_args()
    process(args.measurement_directory.resolve(),set(args.stage or STAGES),args.capacitance_timeout_seconds,read_progress=args.read_progress,include_energy=args.include_energy)
