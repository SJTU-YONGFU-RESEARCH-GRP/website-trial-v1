"""Adapt verified LibCharX acquisitions to the sequential bridge's event metric records."""
import runpy

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_event_refinement import record
from m02_ibex_finish_from_floorplan import checked
from m02_dff_event_windows import verified_entry
from sequential_bridge_contract import canonical
from sequential_direct import relative
from sequential_direct_events_v2 import converge_runs, digest, domain, helper_inputs, quiet_baselines
from sequential_event_metrics_v2 import compare_and_project, expected_points, measure, verify_event_pair
from sequential_latch_capacitance_v1 import trace


def event_contract(fine, entry):
    selection = load(fine['selection'])
    selected = load(load(selection['capture'])['template'])
    event = entry['event']['id']
    require(event == selection['event'] == fine['event'], 'Different selected event')
    inventory = load(selected['fullEventLoadEvidence'])['cells'][selected['master']]['events']
    window = load(inventory[event]['sources']['eventEnergy'])
    require(window['source'] == selection['source'], 'Different original event capture')
    source = checked(window['source'])
    measured, contract = verified_entry(checked(window['request']),source.parent,read(source))
    require(canonical(measured) == canonical(entry), 'Different archived event inputs')
    return contract


class NativeIntegralRejected(ValueError):
    def __init__(self, receipt):
        self.receipt = ref(receipt)
        super().__init__(read(receipt)['reason'])


def fine_charge_check(fine):
    from m02_archived_charge_screen import check_rails
    from m02_native_dff_event import runtime
    _, worker = runtime()
    case = load(fine['case'])['entry']
    if 'deadlineRecovery' in fine:
        from m02_native_edge_pair import timeout_retry
        receipt = checked(fine['deadlineRecovery'])
        worker, recovered = timeout_retry(receipt.parent.parent/'acquisition',worker,case['plan']['stopSeconds'],False,'fine')
        require(receipt==recovered.parent/'timeout.json' and checked(fine['result'])==recovered/'result.json',
                'Fine waveform belongs to a different deadline recovery')
    require(fine['worker'] == ref(worker), 'Different independent fine-step worker')
    control = {'set':'S', 'reset':'R'}[case['variant']]
    run = dict(waveform=fine['trace'], deck=fine['nativeDeck'], log=fine['nativeLog'])
    replay = check_rails(run, control, runpy.run_path(str(worker)), step_seconds=2.5e-12)
    raw = load(fine['result'])
    require(raw['traceSha256'] == run['waveform']['sha256'] and
            tuple(case['plan']['energyInterval']) == tuple(replay['intervalSeconds']),
            'Different fine-step waveform or integration window')
    expected = {name: dict(native=row['nativeC'], waveform=row['waveformC'],
                           relativeDifference=row['relativeDifference'], withinFivePercent=row['passed'])
                for name, row in replay['rails'].items()}
    require(expected == raw['nativeIntegrals'], 'Fine-step native integrals differ from replay')
    return dict(event=fine['event'], result=fine['result'], failedRails=[
        name for name, row in replay['rails'].items() if not row['passed']], **replay)


def fine_rejection(audit):
    return dict(reason='Fine-step charge error above 5%: '+', '.join(audit['failedRails']),
                eligibleForFlow=False, **{**audit, 'intervalSeconds': list(audit['intervalSeconds'])})


def measure_native_stage(directory, resolution, step, waveform, deck, worker, result_file,
                         entry, contract, policy, direct, producer):
    event = entry['event']
    raw = load(result_file)
    require(raw['traceSha256'] == waveform['sha256'], 'Native waveform binding changed')
    checked(worker)
    checked(deck)
    independent = raw['measurement'] if resolution=='coarse' else raw['originalPlateauDiagnostic']['measurement']
    names,rows = trace(waveform)
    columns = dict(zip(names,map(list,zip(*rows))))
    ctrl = contract['control']['role'].lower()
    for role,node in [('d','nd'),('c','nc'),(ctrl,'nctrl'),('q','q')]:
        columns['v(sd_'+role+')'] = columns['v('+node+')']
    columns['i(vin_'+ctrl+')'] = columns['i(vin_ctrl)']
    quiet = quiet_baselines(columns,contract,entry,entry['plan'],policy)
    baseline = directory/(resolution+'-native-baselines.json')
    record(baseline,quiet)
    # The same pinned SpiceSimulator implementation invoked ngspice in both workers.
    # Bind the distinct worker script, actual command deck and waveform to each invocation.
    run_id = digest(dict(worker=worker,deck=deck,waveform=waveform,result=result_file))
    context,physical = helper_inputs(contract,entry,entry['plan'],columns,quiet,ref(baseline),
                                waveform,direct['sharedReferences'],producer['sha256'],run_id)
    metrics = measure(event,context,physical)
    for key,original in [('capacitanceFarads','effectiveCapacitanceF'),('eventEnergyJoules','deembeddedEnergyJ')]:
        require(relative(metrics[key],independent[original]) <= .05, 'Native measurement replay differs: '+key)
    path = directory/(resolution+'-native-metrics.json')
    record(path,dict(producer=producer,worker=worker,deck=deck,waveform=waveform,measurement=result_file,
                     baseline=ref(baseline),context=context,metrics=metrics,maximumTimeStepSeconds=step))
    return dict(event=event,context=context,trace=physical,metrics=metrics,
                            maximumTimeStepSeconds=step,artifact=ref(path))


def converge_native_stages(directory, runs, direct_ref):
    converged = converge_runs(runs['coarse'],runs['fine'])
    direct = load(direct_ref)['metrics']
    native = converged['metrics']
    require(direct['pointIdentity']==native['pointIdentity'] and direct['sharedReferences']==native['sharedReferences']
            and direct['execution']['producerSha256']!=native['execution']['producerSha256']
            and direct['window']==native['window'] and direct['samplingPolicy']==native['samplingPolicy'],
            'Different bridge conditions or duplicate producer')
    require(all(relative(direct[k],native[k])<=.05 for k in ('capacitanceFarads','eventEnergyJoules')),
            'Converged direct and native event measurements differ')
    record(directory/'libcharx-bridge-convergence.json',converged)
    return native


def native_event(refined, directory, runtime_source):
    pair = read(directory/'native-convergence.json')
    fine = load(pair['fine'])
    audit = fine_charge_check(fine)
    if audit['failedRails']:
        rejection = directory/'fine-rejection.json'
        record(rejection, fine_rejection(audit))
        raise NativeIntegralRejected(rejection)
    entry = load(fine['case'])['entry']
    event = entry['event']
    contract = event_contract(fine,entry)
    producer = ref(runtime_source)
    inventory = load(fine['runtimeInventory'])['inputInventory']
    require(inventory[producer['path']]['sha256'] == producer['sha256'], 'Different LibCharX simulator driver')
    require(read(refined/'entry.json') == entry and event['id'] == fine['event'], 'Different bridge event')
    policy = read(refined/'bridge-baselines.json')['policy']
    runs = {}
    for resolution, waveform, deck, worker, result_file, step in [
        ('coarse',pair['coarseTrace'],pair['coarseDeck'],pair['coarseWorker'],pair['coarseResult'],5e-12),
        ('fine',fine['trace'],fine['nativeDeck'],fine['worker'],fine['result'],2.5e-12)
    ]:
        direct = read(refined/(resolution+'-direct-metrics.json'))['metrics']
        runs[resolution] = measure_native_stage(directory,resolution,step,waveform,deck,worker,result_file,
                                                entry,contract,policy,direct,producer)
    native = converge_native_stages(directory,runs,pair['directConvergence'])
    record(directory/'bridge-event-pair.json',dict(event=event['id'],domain=domain(contract),
           pointIdentity=native['pointIdentity'],direct=pair['directConvergence'],
           libcharx=ref(directory/'libcharx-bridge-convergence.json'),acquisition=ref(directory/'native-convergence.json'),
           eligibleForFlow=False))


def selected_project_input(binding, qualification, event):
    """Resolve a recovered native pair against the exact candidate and its characterized master."""
    from m02_waveform_pair_producer import sources
    pair = load(binding)
    acquisition = load(pair['acquisition'])
    selected = load(acquisition['selected'])
    witness = load(selected['selected'])
    bridge = load(selected['convergence'])
    web = load(qualification)
    require(witness['qualification']==qualification and witness['candidate']==web['candidate']
            and event==pair['event']==witness['event'] and pair['direct']==bridge['paths']['direct'],
            'Different selected qualification or event')
    template = load(load(web['releaseReadback'])['cells'][witness['master']]['template'])
    audit = load(witness['selectedScreen'])
    require(template==load(audit['request']) and template['master']==witness['master'],
            'Different published characterization request')
    _,cell,_ = sources(template)
    window = load(cell['events'][event]['sources']['eventEnergy'])
    selection = load(bridge['selection'])
    require(witness['passed'] and selection['event']==event and selection['original']==window['source']
            and selection['recovery']==witness['recovery'], 'Different selected source waveform')
    original = checked(window['source'])
    entry,contract = verified_entry(checked(window['request']),original.parent,read(original))
    convergence = load(pair['libcharx'])
    require(entry['event']['id']==event and pair['domain']==domain(contract)
            and set(acquisition['stages'])=={'coarse','fine'}, 'Wrong native event domain')
    for stage,binding in acquisition['stages'].items():
        verified = load(binding)
        inputs = load(verified['inputs'])
        native = load(convergence[stage])
        require(inputs['bridge']==acquisition['selected'] and canonical(load(inputs['case'])['entry'])==canonical(entry)
                and verified['workerResult']==native['measurement'] and verified['charge']['trace']==native['waveform']
                and verified['actualDeck']==native['deck'] and native['worker']==verified.get('executedWorker',inputs['worker'])
                and set(verified['charge']['integrals'])=={'vsup','vret','vin_d','vin_c','vin_ctrl'}
                and all(row['withinFivePercent'] and row['relativeDifference']<=.05
                        for row in verified['charge']['integrals'].values()),
                'Different or rejected native event measurement')
    descriptor = pair['domain']
    points = expected_points(descriptor['kind'],descriptor['activeLevel'],descriptor['pvts'],
                             descriptor['slewsSeconds'],descriptor['loadsFarads'])
    key = pair['pointIdentity']
    require(key in points and points[key][0]['id']==event, 'Wrong event point in selected pair')
    verify_event_pair(key,points[key][1],load(pair['direct'])['metrics'],convergence['metrics'])
    return audit['request']


def project_events(records, delivery=None, *, selected_request=None, qualification=None):
    if delivery is None:
        require(selected_request and qualification, 'Missing selected candidate and exact request')
    else:
        require(selected_request is None and qualification is None, 'Ambiguous event projection inputs')
    require(records,'No measured event pairs')
    direct, native = {}, {}
    descriptor = None
    for event,binding in records.items():
        pair = load(binding)
        acquisition = load(pair['acquisition'])
        if delivery is None:
            require('selected' in acquisition and selected_project_input(binding,qualification,event)==selected_request,
                    'Different selected event request')
        elif 'selected' in acquisition:
            from m02_screen_dff_event_baselines import published_capture
            template = selected_project_input(binding,read(delivery)['qualification'],event)
            published_capture(delivery,checked(template))
        else:
            fine = load(acquisition['fine'])
            require(not fine_charge_check(fine)['failedRails'], 'Fine-step integral failed: '+event)
            entry = load(fine['case'])['entry']
            require(fine['delivery'] == ref(delivery) and event == fine['event'] == entry['event']['id']
                    and pair['domain'] == domain(event_contract(fine,entry)), 'Different published event or declared grid')
        if descriptor is None:
            descriptor = pair['domain']
        key = pair['pointIdentity']
        require(event==pair['event'] and descriptor==pair['domain'] and key not in direct,'Different event domain')
        direct[key] = load(pair['direct'])['metrics']
        native[key] = load(pair['libcharx'])['metrics']
    return compare_and_project(descriptor,digest(descriptor),direct,native)
