"""Run the existing routed-latch leakage protocol for a sampled geometry and threshold."""
import argparse
import fcntl
import math
import os
import signal
from pathlib import Path
import subprocess
import sys

from m02_7t_dff_catalog import load, read, ref, verify
from m02_7t_latch_leakage_crosscheck import STATES
from m02_ibex_finish_from_floorplan import checked, save
from m02_routed_latch_evidence import check_deck, routed_proof
from m02_sample_routed_latch_timing import selected, SOURCE
from sequential_latch_capacitance_v1 import require


def bind_file(source, target):
    data = checked(source).read_bytes()
    if target.exists():
        require(target.read_bytes()==data,'Stored leakage input differs: '+str(target))
    else:
        with target.open('xb') as stream:
            stream.write(data)
    return ref(target)


def prepare(point, publication, out):
    function, _, sweep = selected(point, publication)
    if function['variables']['pin_access_count']==2:
        original=checked(function['extractionReceipt'])
        function_binding=ref(publication)
        dual=original.parents[3]
        model=ref(dual/'measurements'/point/'DFF_RESET/sample/request.base.json')
    else:
        original=SOURCE.parents[1]/'receipt.json'
        handoff=read(publication)
        function_binding, = [b for b in handoff['functions'] if load(b)['master']==function['master']]
        model=handoff['cells']['DFF_RESET']['input']
    extraction = read(original)
    verify(extraction)
    require(extraction['netlist']==function['input']==sweep['extracted'] and
            extraction['gds']==sweep['gds'] and extraction['master']==function['master'],
            'Leakage and propagation sources differ')
    verify(function)
    model_request = load(model)
    require(model_request['function']=='DFF_RESET' and
            model_request['sourceProvenance']['thresholdVariant']['platformManifest']==function['modelManifest'],
            'Sampled publication uses another model')
    input_dir = out/'inputs'
    function_dir = input_dir/'directed-function'
    function_dir.mkdir(parents=True, exist_ok=True)
    # The existing acquisition driver opens the functional receipt beside the extraction.
    local_extraction = bind_file(ref(original),input_dir/'receipt.json')
    local_function = bind_file(function_binding,function_dir/'receipt.json')
    plan = dict(point=point, variables=function['variables'], publication=ref(publication),
                originalExtraction=ref(original), originalFunction=function_binding, extraction=local_extraction,
                function=local_function, modelRequest=model, model=function['modelManifest'],
                modelEntry=function['model'], pex=function['input'], gds=extraction['gds'])
    target = out/'prepared.json'
    if target.exists():
        require(read(target)==plan,'Existing leakage plan belongs to a different point or input')
    else:
        save(target,plan)
    return plan


def run_acquisition(command, log):
    # The frozen acquisition driver can time out its Python child while ngspice is still alive.
    with log.open('w') as stream:
        worker=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            code=worker.wait()
            if code:
                raise subprocess.CalledProcessError(code,command)
        except BaseException:
            try:
                os.killpg(worker.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            worker.wait()
            raise


def window_differences(values, reference):
    require(len(values) == len(reference) == 2 and
            all(math.isfinite(v) for v in (*values, *reference)), 'Two finite quiet-window readings required')
    return [abs(a-b)/max(abs(a),abs(b)) if a or b else None for a,b in zip(values,reference)]


def quiet_window_readback(acquisitions):
    """Recover the first unfinished comparison from the three recorded acquisitions."""
    for state in STATES:
        if not (acquisitions/f'{state}-comparison.json').exists():
            break
    else:
        raise ValueError('All leakage comparisons already exist')
    powers = {}
    receipts = {}
    for method, step in [('direct', 80), ('direct', 40), ('libcharx', 40)]:
        key = f'{method}-{step}'
        receipt = ref(acquisitions/f'{state}-{key}-verified.json')
        trial = load(receipt)
        verify(trial)
        case = load(trial['case'])
        request = load(trial['request'])
        require(case['case'] == request and request['state']['id'] == state and
                request['path'] == method and request['stepSeconds'] == step*1e-12 and
                trial['deck'] == dict(path=request['deck'], sha256=request['sha256']) and
                case['status'] == 'PASS' and case['metrics']['quietCheck'],
                'Leakage trial identity or quiet check differs')
        values = [window['supplyPowerW'] for window in case['metrics']['windows']]
        powers[key] = values
        receipts[key] = receipt
    deltas = {}
    for key, values in powers.items():
        deltas[key] = window_differences(values, powers['direct-40'])
    return dict(state=state, reference='direct-40', powersW=powers, relativeDifferences=deltas,
                sourceTrials=receipts, eligibleForFlow=False)


def diagnose_step(out, failure):
    """Repeat a rejected 801 ns acquisition at 20 ps on both existing measurement paths."""
    acquisitions = out/'measurements'
    failed = read(failure)
    require(failed['inputs'] == ref(out/'prepared.json') and
            checked(failed['log']).read_text().rstrip().endswith('ValueError: quiet windows disagree'),
            'Expected a retained quiet-window failure for this sample')
    rejected = quiet_window_readback(acquisitions)
    require(rejected == failed['quietWindowReadback'], 'Failed trials differ from receipt')
    inputs = read(acquisitions/'inputs.json')
    plan = load(failed['inputs'])
    require(inputs['extraction'] == plan['extraction'] and inputs['function'] == plan['function'],
            'Measurement source differs from sampled plan')
    kit = checked(inputs['lock']).parent
    inventory = load(inputs['lock'])
    require(inputs['lock']['sha256'] == '24cb3c4dffcb2c5fffe0d97d5a9c2f45802d69c3666cf667222a8481ba8e76b6'
            and inventory['windowsNs'] == [[760,780],[780,800]], 'Expected locked 801 ns protocol')
    measure_finer_step(out,failure,rejected,plan,kit,inventory,801)


def diagnose_folded_step(folder, failure, *, collect_states=False):
    acquisitions=folder/'leakage/measurements'
    function, _, _=selected(folder.name,folder/'functional.json')
    inputs=read(acquisitions/'inputs.json')
    rejected=quiet_window_readback(acquisitions)
    require(failure==acquisitions.parent/'rejected-windows.json'
            and read(failure)==dict(inputs=ref(acquisitions/'inputs.json'),**rejected)
            and any(x is None or x>.05 for v in rejected['relativeDifferences'].values() for x in v),
            'Expected an unchanged rejected folded-latch comparison')
    extraction=load(inputs['extraction'])
    require(extraction['source']==ref(folder/'extracted-latch.json') and extraction['netlist']==function['input']
            and load(inputs['function'])==dict(master=function['master'],passed=True,input=function['input'],
                                                model=function['model'],functional=ref(folder/'functional.json')),
            'Folded leakage comparison uses another function or netlist')
    require(inputs['lock']['sha256']=='54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed',
            'Expected locked 401 ns protocol')
    plan=dict(extraction=inputs['extraction'],pex=function['input'],modelEntry=function['model'])
    with (acquisitions.parent/'prepare.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        measure_finer_step(acquisitions.parent,failure,rejected,plan,checked(inputs['lock']).parent,load(inputs['lock']),401)
        if collect_states:
            state_plan = dict(plan, function=inputs['function'])
            acquire_states(acquisitions.parent, state_plan, folded=True)
            domain = read(acquisitions.parent/'state-domain-readback.json')
            for state in domain['rejected']:
                require(state.startswith('G1'), 'Gate sampling requires a closed latch')
                diagnose_gate_sampling(acquisitions.parent, state_plan, state, folded=True)
            return resolved_state_collection(acquisitions.parent, failure, rejected['state'], store=True)


def measure_finer_step(out,failure,rejected,plan,kit,inventory,stop_ns):
    acquisitions=out/'measurements'
    state=rejected['state']
    work=out/'step-diagnostics'/state
    work.mkdir(parents=True,exist_ok=True)
    from m02_7t_latch_assembly_v1 import check_refs
    check_refs(inventory['files'])
    for name in ('acquire.py','checks.py','timestamp_bounds_ulp_v2.py'):
        bind_file(ref(kit/name), work/name)
    runtime = work/'runtime'
    if not runtime.exists():
        runtime.symlink_to(kit/'runtime', target_is_directory=True)
    require(runtime.resolve() == (kit/'runtime').resolve(), 'Unexpected diagnostic runtime')
    physical = {pin:pin for pin in ('Q','GATE_N','D','VDD','VSS')}
    extraction = load(plan['extraction'])
    records = {}
    for method in ('direct','libcharx'):
        trial = load(rejected['sourceTrials'][method+'-40'])
        check_deck(trial['deck'], plan['pex'], ref(acquisitions/'model.sp'), plan['modelEntry'],
                   extraction['master'], 'XU', physical)
        source = checked(trial['deck']).read_text()
        original = f'tran 40p {stop_ns}n 0 40p'
        require(source.splitlines().count(original) == 1, 'Unexpected sampling command')
        deck = work/f'{state}-{method}-20.cir'
        expected = source.replace(original,f'tran 20p {stop_ns}n 0 20p')
        if deck.exists():
            require(deck.read_text() == expected, 'Diagnostic deck changed')
        else:
            deck.write_text(expected)
        request = dict(load(trial['request']), stepSeconds=20e-12, deck=str(deck), sha256=ref(deck)['sha256'])
        request_file = deck.with_suffix('.json')
        if request_file.exists():
            require(read(request_file) == request, 'Diagnostic request changed')
        else:
            save(request_file, request)
        result = work/(method+'-verified.json')
        if result.exists():
            record = read(result)
            verify(record)
        else:
            attempt = 1
            while (work/f'{method}-{attempt}').exists():
                attempt += 1
            folder = work/f'{method}-{attempt}'
            run_acquisition([sys.executable,str(work/'acquire.py'),str(request_file),str(folder)],
                            work/f'{method}-{attempt}.log')
            record = dict(request=ref(request_file), case=ref(folder/'case.json'),
                          files=[ref(folder/name) for name in ('actual.cir','original.cir','native.log','trace.txt')])
        case = load(record['case'])
        require(record['request'] == ref(request_file) and case['case'] == request and
                case['status'] == 'PASS' and case['metrics']['quietCheck'] is True,
                'Diagnostic trial did not pass quiet-window checks')
        save(result,record)
        records[method] = dict(receipt=ref(result), powersW=[w['supplyPowerW'] for w in case['metrics']['windows']])
    baseline = rejected['powersW']['direct-40']
    direct = records['direct']['powersW']
    differences = dict(step40to20=window_differences(direct,baseline),
                       methodsAt20=window_differences(records['libcharx']['powersW'],direct))
    check_refs(inventory['files'])
    verify(plan)
    save(work/'comparison.json', dict(failure=ref(failure), inputs=ref(acquisitions/'inputs.json'),
         state=state, stepPs=20, baseline40psW=baseline, relativeDifferences=differences,
         paths=records, eligibleForFlow=False))


def acquire_state(out, name, plan, *, folded=False):
    """Acquire independent state trials in their canonical resume location."""
    import importlib.util
    import m02_routed_latch_leakage as driver
    from m02_7t_latch_assembly_v1 import check_refs
    measurements = out/'measurements'
    inputs = read(measurements/'inputs.json')
    verify(inputs)
    require(inputs['driver']==ref(Path(driver.__file__).resolve()) and inputs['extraction']==plan['extraction']
            and inputs['function']==plan['function'], 'Different leakage acquisition source')
    policy = Path(__file__).resolve().parents[2]/'evidence/acg-m02-9t-latch-coordinate-v1/settling-801ns-v1'
    protocol_file = checked(inputs['protocol'])
    if folded:
        require(protocol_file==Path(driver.default_protocol.__file__).resolve() and
                inputs['lock']['sha256']=='54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed',
                'Expected sampled 7T leakage protocol')
    else:
        require(protocol_file==policy/'m02_7t_latch_leakage.py' and
                inputs['lock']['sha256']=='24cb3c4dffcb2c5fffe0d97d5a9c2f45802d69c3666cf667222a8481ba8e76b6',
                'Expected sampled 9T leakage protocol')
    inventory = load(inputs['lock'])['files']
    check_refs(inventory)
    kit = checked(inputs['lock']).parent
    for file in ('acquire.py','checks.py','timestamp_bounds_ulp_v2.py'):
        require(ref(measurements/file)['sha256']==inventory[str(kit/file)], 'Different acquisition code')
    require((measurements/'runtime').resolve()==(kit/'runtime').resolve(), 'Different measurement runtime')
    spec = importlib.util.spec_from_file_location('sample_leakage_protocol',protocol_file)
    protocol = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(protocol)
    wrapper = measurements/'model.sp'
    function = load(plan['function'])
    require(wrapper.read_text()=='.lib "'+checked(function['model']).as_posix()+'" tt\n', 'Different model wrapper')
    master = load(plan['extraction'])['master']
    pex = checked(plan['pex'])
    ports = driver.netlist_ports(str(pex),master)
    require(len(ports)==5 and set(ports)=={'Q','GATE_N','D','VDD','VSS'}, 'Unexpected latch terminals')
    state = dict(id=name,G=int(name[1]),D=int(name[3]),Q=int(name[5]))
    receipts = {}
    with (measurements/'measurement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for method,step in [('direct',80),('direct',40),('libcharx',40)]:
            circuit = protocol.bench(wrapper,pex,state,step,' '.join([*ports,master]))
            circuit = circuit.replace('.control','.save v(Q) v(GATE_N) v(D) v(VDD) v(VSS) i(VSUP) i(VRET)\n.control')
            trial = driver.trial(measurements,name,state,method,step,circuit)
            case = load(trial['case'])
            require(load(trial['request'])==case['case'] and case['status']=='PASS' and case['metrics']['quietCheck']
                    and trial['deck']==ref(measurements/f'{name}-{method}-{step}.cir'),
                    'Trial request, executed deck or quiet check differs')
            receipts[f'{method}-{step}']=ref(measurements/f'{name}-{method}-{step}-verified.json')
        powers = {key:[w['supplyPowerW'] for w in load(load(value)['case'])['metrics']['windows']]
                  for key,value in receipts.items()}
        differences = {key:window_differences(w,powers['direct-40']) for key,w in powers.items()}
        save(out/f'{name}-state-readback.json',dict(state=name,inputs=ref(measurements/'inputs.json'),
             sourceTrials=receipts,powersW=powers,relativeDifferences=differences,eligibleForFlow=False))


def compare_quiet_sampling(out, state):
    """Compare the two solver trajectories and integration on identical time samples."""
    import numpy as np
    source = out/f'{state}-state-readback.json'
    row = read(source)
    inputs = load(row['inputs'])
    checked(inputs['lock'])
    observation_windows = {
        '54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed': ((360e-9,380e-9),(380e-9,400e-9)),
        '24cb3c4dffcb2c5fffe0d97d5a9c2f45802d69c3666cf667222a8481ba8e76b6': ((760e-9,780e-9),(780e-9,800e-9)),
    }.get(inputs['lock']['sha256'])
    require(observation_windows is not None, 'Unknown leakage integration windows')
    traces = {}
    bindings = {}
    for step in (80,40):
        key = f'direct-{step}'
        trial = load(row['sourceTrials'][key])
        case = load(trial['case'])
        binding, = [f for f in trial['files'] if Path(f['path']).name=='trace.txt']
        path = checked(binding)
        with path.open() as stream:
            header = stream.readline().lower().split()
            waveform = np.loadtxt(stream,usecols=(header.index('time'),header.index('i(vsup)')))
        times, current = waveform.T
        require(case['case']['state']['id']==state and case['case']['path']=='direct' and
                case['case']['stepSeconds']==step*1e-12 and np.isfinite(waveform).all() and
                np.all(np.diff(times)>0) and times[0]<=observation_windows[0][0] and times[-1]>=observation_windows[-1][1],
                'Different or incomplete direct leakage trace')
        traces[step] = times,-1.8*current
        bindings[key] = binding
    windows = []
    for index,(start,end) in enumerate(observation_windows):
        powers = {}
        for grid,step in ((40,40),(80,80),(80,40)):
            times = traces[grid][0]
            samples = np.r_[start,times[(times>start)&(times<end)],end]
            interpolated = np.interp(samples,*traces[step])
            power = float(np.sum(np.diff(samples)*(interpolated[:-1]+interpolated[1:])*.5)/(end-start))
            if grid==step:
                require(math.isclose(power,row['powersW'][f'direct-{step}'][index],rel_tol=1e-8),
                        'Reintegrated power differs from retained measurement')
            powers[f'trace{step}OnGrid{grid}W'] = power
        fine = powers['trace40OnGrid40W']
        sampled = powers['trace40OnGrid80W']
        coarse = powers['trace80OnGrid80W']
        windows.append(dict(startSeconds=start,endSeconds=end,**powers,
            gridDifferenceW=sampled-fine,trajectoryDifferenceW=coarse-sampled))
    save(out/f'{state}-grid-comparison.json',dict(state=state,source=ref(source),traces=bindings,
         windows=windows,eligibleForFlow=False))


def diagnose_gate_sampling(out, plan, state, *, folded=False):
    """Repeat the rejected direct pair with extra time samples only around gate closure."""
    import numpy as np
    from m02_routed_latch_leakage import trial
    compare_quiet_sampling(out,state)
    baseline_file = out/f'{state}-state-readback.json'
    baseline = read(baseline_file)
    grid_witness=read(out/f'{state}-grid-comparison.json')
    require(grid_witness['source']==ref(baseline_file) and all(
            abs(w['trajectoryDifferenceW'])>abs(w['gridDifferenceW']) for w in grid_witness['windows']),
            'Waveform comparison does not identify a solver trajectory discrepancy')
    require(any(d is not None and d>.05 for d in baseline['relativeDifferences']['direct-80']),
            'Expected a failed step comparison')
    inputs = load(baseline['inputs'])
    verify(inputs)
    expected_lock = ('54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed' if folded else
                     '24cb3c4dffcb2c5fffe0d97d5a9c2f45802d69c3666cf667222a8481ba8e76b6')
    require(inputs['extraction']==plan['extraction'] and inputs['function']==plan['function'] and
            inputs['lock']['sha256']==expected_lock, 'Unexpected source or protocol')
    kit=checked(inputs['lock']).parent
    inventory=load(inputs['lock'])['files']
    work=out/'gate-step-diagnostics'/state
    work.mkdir(parents=True,exist_ok=True)
    for file in ('acquire.py','checks.py','timestamp_bounds_ulp_v2.py'):
        bind_file(dict(path=str(kit/file),sha256=inventory[str(kit/file)]),work/file)
    samples=[f'{t}p {j%2}' for j,t in enumerate(range(9500,10501,5))]
    grid='V_M02_GRID m02_grid 0 PWL(0 0\n'+'\n'.join('+ '+' '.join(samples[j:j+8]) for j in range(0,len(samples),8))+'\n+ )\n'
    runtime=work/'runtime'
    if not runtime.exists():
        runtime.symlink_to(kit/'runtime',target_is_directory=True)
    require(runtime.resolve()==(kit/'runtime').resolve(), 'Unexpected diagnostic runtime')
    rows={}
    for method,step in (('direct',80),('direct',40),('libcharx',40)):
        old=load(baseline['sourceTrials'][f'{method}-{step}'])
        original=checked(old['deck']).read_text()
        require('VG GATE_N VSS PWL(0 0 9.91666667n 0 10.08333333n 1.8)' in original.splitlines()
                and original.count('.control')==1 and 'm02_grid' not in original.lower(),
                'Expected a single closing gate edge centered at 10 ns')
        deck=original.replace('.control',grid+'.control')
        result=trial(work,state,load(old['request'])['state'],method,step,deck)
        verify(result)
        case=load(result['case'])
        actual=checked(next(f for f in result['files'] if Path(f['path']).name=='actual.cir')).read_text()
        require(grid in actual and case['case']==load(result['request']) and
                case['status']=='PASS' and case['metrics']['quietCheck'] and
                result['deck']==ref(work/f'{state}-{method}-{step}.cir'),
                'Missing executed grid or quiet check')
        trace=checked(next(f for f in result['files'] if Path(f['path']).name=='trace.txt'))
        times=np.loadtxt(trace,skiprows=1,usecols=0)
        gap=float(max(np.diff(times)[(times[:-1]<10.5e-9)&(times[1:]>9.5e-9)]))
        require(gap<=5.001e-12,'Gate window was not sampled at the requested resolution')
        rows[f'{method}-{step}']=dict(case=result['case'],trace=ref(trace),maxGapSeconds=gap,
                             powersW=[w['supplyPowerW'] for w in case['metrics']['windows']])
    save(work/'paired-comparison.json',dict(baseline=ref(baseline_file),gridComparison=ref(out/f'{state}-grid-comparison.json'),
         intervalSeconds=[9.5e-9,10.5e-9],paths=rows,relativeDifferences=window_differences(
         rows['direct-80']['powersW'],rows['direct-40']['powersW']),methodDifferences=window_differences(
         rows['libcharx-40']['powersW'],rows['direct-40']['powersW']),eligibleForFlow=False))


def acquire_states(out, plan, *, folded=False):
    """Collect all static states, retaining original failures and per-state evidence."""
    records = {}
    rejected = []
    errors = {}
    for state in STATES:
        try:
            acquire_state(out, state, plan, folded=folded)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            errors[state] = str(error)
            continue
        binding = ref(out/f'{state}-state-readback.json')
        row = load(binding)
        if any(d is None or d>.05 for windows in row['relativeDifferences'].values() for d in windows):
            rejected.append(state)
            compare_quiet_sampling(out,state)
        records[state] = binding
    save(out/'state-domain-readback.json',dict(inputs=ref(out/'measurements/inputs.json'), states=list(STATES),
         readbacks=records, rejected=rejected, acquisitionErrors=errors, eligibleForFlow=False))
    if errors:
        raise ValueError('Static acquisitions incomplete for '+', '.join(errors))


def recover_quiet_states(out,plan,failure):
    failed=read(failure)
    acquisitions=out/'measurements'
    require(failed['inputs']==ref(out/'prepared.json') and failed['point']==plan['point']
            and checked(failed['log']).read_text().rstrip().endswith('ValueError: quiet windows disagree')
            and failed['quietWindowReadback']==quiet_window_readback(acquisitions),
            'Original quiet-window rejection does not replay')
    acquire_states(out,plan)
    domain=read(out/'state-domain-readback.json')
    for state in domain['rejected']:
        diagnose_gate_sampling(out,plan,state)
    return resolved_state_collection(out, failure, failed['quietWindowReadback']['state'], store=True)


def resolved_state_collection(out, failure, rejected_state, *, store):
    from sequential_latch_promotion_v1 import leakage_value
    acquisitions = out/'measurements'
    domain = read(out/'state-domain-readback.json')
    require(set(domain['readbacks'])==set(STATES) and not domain['acquisitionErrors']
            and domain['inputs']==ref(acquisitions/'inputs.json') and rejected_state in domain['rejected'],'Incomplete static state inventory')
    pairs={}
    for state in STATES:
        folder=acquisitions
        witness=None
        if state in domain['rejected']:
            folder=out/'gate-step-diagnostics'/state
            witness=ref(folder/'paired-comparison.json')
            comparison=load(witness)
            require(comparison['baseline']==domain['readbacks'][state] and
                    comparison['gridComparison']==ref(out/f'{state}-grid-comparison.json'),
                    'Different gate sampling source')
        trials={}
        powers={}
        artifacts={}
        for method,step in (('direct',80),('direct',40),('libcharx',40)):
            key=f'{method}-{step}'
            binding=ref(folder/f'{state}-{key}-verified.json')
            trial=load(binding)
            verify(trial)
            case=load(trial['case'])
            require(case['case']==load(trial['request']) and case['status']=='PASS' and
                    case['metrics']['quietCheck'] and case['case']['state']['id']==state and
                    case['case']['stepSeconds']==step*1e-12 and case['case']['path']==method,
                    'Invalid leakage case for '+state)
            if witness:
                require(load(witness)['paths'][key]['case']==trial['case'],'Different recovered acquisition')
            else:
                require(load(domain['readbacks'][state])['sourceTrials'][key]==binding,'Different static acquisition')
            for item in [*trial['files'],trial['request'],trial['deck'],binding]:
                artifacts[str(checked(item).relative_to(folder))]=item['sha256']
            powers[key]=[w['supplyPowerW'] for w in case['metrics']['windows']]
            trials[key]=trial['case']
        require(all(d is not None and d<=.05 for values in powers.values()
                    for d in window_differences(values,powers['direct-40'])),
                'Static measurements exceed five percent for '+state)
        report=folder/f'{state}-resolved-comparison.json'
        contents=dict(comparisons={state:'PASS'},artifacts=artifacts,model=ref(acquisitions/'model.sp'),
             inputs=read(acquisitions/'inputs.json'),originalState=domain['readbacks'][state],
             originalFailure=ref(failure),gateSampling=witness)
        if store:
            save(report,contents)
        else:
            require(read(report)==contents,'Changed resolved state report')
        pair=dict(direct=trials['direct-40'],independent=trials['libcharx-40'],report=ref(report))
        leakage_value(pair,state)
        pairs[state]=pair
    result=out/'resolved-leakage.json'
    if store:
        save(result,pairs)
    else:
        require(read(result)==pairs,'Changed resolved state collection')
    return ref(result)


def collect_leakage(point,out,plan):
    recovered=out/'resolved-leakage.json'
    if recovered.is_file():
        pairs=read(recovered)
        require(set(pairs)==set(STATES),'Incomplete recovered state collection')
        failure=checked(load(pairs[STATES[0]]['report'])['originalFailure'])
        require(failure.parent==out/'failed-attempts','Foreign acquisition failure')
        return recover_quiet_states(out,plan,failure)
    acquisitions = out/'measurements'
    worker = Path(__file__).with_name('m02_routed_latch_leakage.py')
    log=out/'acquisition.log'
    try:
        run_acquisition([sys.executable,str(worker),str(checked(plan['extraction'])),
                         str(acquisitions),'--nine-track'],log)
    except subprocess.CalledProcessError as error:
        failure=out/'failed-attempts'
        failure.mkdir(exist_ok=True)
        saved_log=failure/f'attempt-{len(list(failure.glob("*.log")))+1}.log'
        log.replace(saved_log)
        failed = dict(point=point, inputs=ref(out/'prepared.json'), exitCode=error.returncode,
                      log=ref(saved_log), stage='static-leakage')
        if saved_log.read_text(errors='replace').rstrip().endswith('ValueError: quiet windows disagree'):
            try:
                failed['quietWindowReadback'] = quiet_window_readback(acquisitions)
            except (OSError, ValueError, KeyError, TypeError) as diagnostic_error:
                failed['readbackError'] = str(diagnostic_error)
        save(saved_log.with_suffix('.json'), failed)
        if 'quietWindowReadback' not in failed:
            raise RuntimeError('Static leakage acquisition failed; see '+str(saved_log)) from error
        return recover_quiet_states(out,plan,saved_log.with_suffix('.json'))
    else:
        return ref(acquisitions/'leakage.json')


def advance(point, publication, timing, out, prepare_only):
    plan = prepare(point,publication,out)
    if prepare_only:
        return
    model_file = checked(plan['modelRequest'])
    model = load(plan['modelRequest'])
    timing_ref = ref(timing)
    # Read all sixteen timing decks first so a mixed-point handoff cannot start leakage jobs.
    routed_proof(model_file,model,plan['pex'],timing_ref,{},partial=True)
    collection=collect_leakage(point,out,plan)
    proof = routed_proof(model_file,model,plan['pex'],timing_ref,load(collection))
    require(prepare(point,publication,out)==plan and proof['modelEntry']==plan['modelEntry'],
            'Sample inputs changed during leakage measurement')
    save(out/'timing-and-leakage.json',dict(point=point,inputs=ref(out/'prepared.json'),
         leakage=collection,proof=proof,eligibleForFlow=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point')
    parser.add_argument('publication',type=Path)
    parser.add_argument('timing',type=Path)
    parser.add_argument('output',type=Path)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--diagnose-gate',choices=STATES,help='Measure the effect of finer sampling at gate closure on a failed state')
    mode.add_argument('--acquire-state',choices=(*STATES,'all'),help='Acquire individual states for reuse by the full protocol')
    mode.add_argument('--prepare-only',action='store_true')
    mode.add_argument('--diagnose-step',type=Path,metavar='FAILURE_RECEIPT')
    args=parser.parse_args()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    with (out/'sample.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if args.diagnose_step or args.acquire_state or args.diagnose_gate:
            plan=prepare(args.point,args.publication.resolve(),out)
            model=checked(plan['modelRequest'])
            routed_proof(model,read(model),plan['pex'],ref(args.timing.resolve()),{},partial=True)
            if args.diagnose_gate:
                diagnose_gate_sampling(out,plan,args.diagnose_gate)
            elif args.acquire_state=='all':
                acquire_states(out,plan)
            elif args.acquire_state:
                acquire_state(out,args.acquire_state,plan)
            else:
                diagnose_step(out,args.diagnose_step.resolve())
        else:
            advance(args.point,args.publication.resolve(),args.timing.resolve(),out,args.prepare_only)
