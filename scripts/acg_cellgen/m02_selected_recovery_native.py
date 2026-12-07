"""Acquire both resolved DFF event grids with the pinned native LibCharX workers."""
import fcntl
from math import isclose
import re

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_event_refinement import record
from m02_ibex_finish_from_floorplan import checked
from m02_native_edge_pair import timeout_retry
from m02_native_dff_event import WORKER, acquire_native, replay_measurement, runtime, same_measurement_deck
from m02_refine_rejected_charge import signed_integrals
from sequential_direct import relative
from sequential_latch_capacitance_v1 import trace


def selected_bridge_stage(selected_file, stage):
    from m02_dff_event_windows import verified_entry
    from sequential_bridge_contract import canonical
    from m02_native_event_bridge import measure_native_stage
    from m02_waveform_pair_producer import sources
    selected = read(selected_file)
    witness = load(selected['selected'])
    bridge = load(selected['convergence'])
    selection = load(bridge['selection'])
    event = witness['event']
    audit = load(witness['selectedScreen'])
    request = load(audit['request'])
    web = load(witness['qualification'])
    require(web['candidate']==witness['candidate'] and request['master']==witness['master']
            and load(load(web['releaseReadback'])['cells'][request['master']]['template'])==request,
            'Bridge request differs from the web selection')
    _,cell,_ = sources(request)
    window = load(cell['events'][event]['sources']['eventEnergy'])
    original = checked(window['source'])
    entry,contract = verified_entry(checked(window['request']),original.parent,read(original))
    require(selection['original']==window['source'] and selection['event']==event==entry['event']['id']
            and selection['recovery']==witness['recovery'], 'Wrong selected bridge event')
    output = selected_file.parent/'native-recovery'
    require(stage in ('coarse','fine'), 'Unknown native resolution')
    verified = read(output/stage/'verified.json')
    inputs = load(verified['inputs'])
    direct = load(bridge['paths']['direct'])[stage]
    require(inputs['bridge']==ref(selected_file) and canonical(load(inputs['case'])['entry'])==canonical(entry)
            and inputs['stepSeconds']=={'coarse':5e-12,'fine':2.5e-12}[stage]
            and verified['direct']==direct, 'Native stage belongs to another selected event or resolution')
    producer = ref(WORKER.parents[1]/'independent-ff-extension-v1/execution-v6/runtime/libcharx/spice.py')
    inventory = load(inputs['inventory'])['inputInventory']
    require(inventory[producer['path']]['sha256']==producer['sha256'], 'Different native simulator driver')
    run = measure_native_stage(output,stage,inputs['stepSeconds'],verified['charge']['trace'],
                               verified['actualDeck'],verified.get('executedWorker',inputs['worker']),
                               verified['workerResult'],entry,contract,load(bridge['windows'])['policy'],
                               load(direct)['metrics'],producer)
    return run,contract


def publish_selected_bridge(selected_file):
    from m02_native_event_bridge import converge_native_stages
    from sequential_direct_events_v2 import domain
    output = selected_file.parent/'native-recovery'
    acquisition = read(output/'paired.json')
    selected = read(selected_file)
    direct = load(selected['convergence'])['paths']['direct']
    require(acquisition['selected']==ref(selected_file), 'Wrong native acquisition')
    runs = {}
    for stage in ('coarse','fine'):
        require(acquisition['stages'][stage]==ref(output/stage/'verified.json'), 'Changed native stage')
        runs[stage],contract = selected_bridge_stage(selected_file,stage)
    native = converge_native_stages(output,runs,direct)
    record(output/'bridge-event-pair.json',dict(event=load(selected['selected'])['event'],
           domain=domain(contract),pointIdentity=native['pointIdentity'],direct=direct,
           libcharx=ref(output/'libcharx-bridge-convergence.json'),acquisition=ref(output/'paired.json'),
           eligibleForFlow=False))


def run(selected_file):
    selected = read(selected_file)
    witness = load(selected['selected'])
    bridge = load(selected['convergence'])
    selection = load(bridge['selection'])
    qualification = load(witness['qualification'])
    require(selection['event'] == witness['event'] and selection['recovery'] == witness['recovery']
            and qualification['candidate'] == witness['candidate'] and witness['passed'],
            'Different web candidate or recovered event')
    audit = load(witness['selectedScreen'])
    request = load(audit['request'])
    require(load(load(qualification['releaseReadback'])['cells'][witness['master']]['template']) == request
            and request['master'] == witness['master'] and witness['event'] in audit['events'],
            'Wrong selected characterization request')
    recovery = load(witness['recovery'])
    fine_check = load(recovery['steps']['fine'])
    paired = load(fine_check['convergence']) if 'convergence' in fine_check else fine_check
    require(recovery['passed'] and paired['passed'] and paired['coarse']==recovery['steps']['coarse'],
            'Native measurement needs a verified coarse/fine pair')
    paths = checked(selected['convergence']).parent
    output = selected_file.parent/'native-recovery'
    output.mkdir(exist_ok=True)
    with (output/'native.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        receipts = {}
        for stage,step,folder in [('coarse',5e-12,WORKER.parent/'shards-v2'),('fine',2.5e-12,WORKER)]:
            directory = output/stage
            directory.mkdir(exist_ok=True)
            trial = read(paths/stage/'comparison.json')
            entry = load(trial['entry'])
            require(entry['event']['id'] == witness['event'], 'Wrong event in captured waveform')
            metric = load(paired[stage])
            observed = load(metric['readback'])
            sampling = load(observed['inputs'])
            run = trial['results']['independent']
            require(observed['passed'] and run['waveform']['sha256']==observed['charge']['trace']['sha256']
                    and run['deck']['sha256']==sampling['deck']['sha256'] and sampling['event']==witness['event'],
                    'Recovered sampling does not match the selected stage')
            prior = checked(run['deck']).read_text()
            marker = '.options method=gear maxord=2'
            grid, = re.findall(r'(?ms)^V_M02_GRID m02_grid 0 PWL\(\n.*?^\+ \)\n',prior)
            require(prior.count(marker)==1 and prior.count(grid)==1 and prior.index(grid)>prior.index(marker),
                    'Unexpected recovered sampling deck')
            base = prior.split(marker)[0].rstrip()+'\n'
            physical = re.findall(r'(?im)^\.include\s+"([^"]+)"\s*$',base)
            require(physical == [str(checked(request[k])) for k in ('modelEntry','extractedNetlist')],
                    'Different selected model or extraction')
            template = directory/'base.cir'
            if not template.exists():
                template.write_text(base+grid)
            require(template.read_text()==base+grid, 'Different localized native input')
            case = directory/'case.json'
            record(case,dict(deck=str(template),entry=entry,startup=request['spinit']))
            interpreter,worker = runtime(folder)
            target = directory/'acquisition'
            record(directory/'inputs.json',dict(bridge=ref(selected_file),case=ref(case),base=ref(template),
                   worker=ref(worker),inventory=ref(WORKER/'lock.json'),stepSeconds=step))
            acquire_native(target,interpreter,worker,case,True,lock.fileno())
            if not (target/'trace.txt').is_file():
                worker,target = timeout_retry(target,worker,entry['plan']['stopSeconds'],True,stage)
                acquire_native(target,interpreter,worker,case,True,lock.fileno())
            raw = read(target/'result.json')
            wave = ref(target/'trace.txt')
            expected = (base+grid+'\n'+prior[prior.index(marker):].replace(grid,'')).replace(
                        'wrdata waveform.dat ','wrdata '+wave['path']+' ')
            require(same_measurement_deck(expected,(target/'actual.cir').read_text())
                    and ref(target/'startup/spinit')['sha256']==request['spinit']['sha256'],
                    'Executed localized native deck or startup differs')
            signed = signed_integrals(wave,ref(target/'native.log'),entry['plan']['energyInterval'],step)
            _,samples = trace(wave)
            start,end = sampling['interval']
            windows = [(start,end,sampling['gapPs'])]
            if 'tailEndSeconds' in sampling:
                windows.append((end,sampling['tailEndSeconds'],sampling['tailGapPs']))
            gaps = []
            for begin,finish,limit_ps in windows:
                gap = max(b[0]-a[0] for a,b in zip(samples,samples[1:]) if a[0]<finish and b[0]>begin)
                require(gap<=limit_ps*1.00001e-12,'Native sampling exceeds the requested local interval')
                gaps.append(gap)
            failed = [rail for rail,row in signed['integrals'].items() if not row['withinFivePercent']]
            record(directory/'charge.json',dict(inputs=ref(directory/'inputs.json'),integrals=signed,
                   maximumGapsSeconds=gaps,failedRails=failed,eligibleForFlow=False))
            require(not failed,'Native signed charge exceeds five percent on '+', '.join(failed))
            require(raw['traceSha256']==wave['sha256'], 'Native worker waveform changed')
            if stage == 'coarse':
                recorded = raw['nativeIntegrals']
                require(raw['status']=='PASS' and raw['startupSha256']==request['spinit']['sha256']
                        and recorded.keys()==signed['integrals'].keys(),
                        'Invalid coarse native worker result')
                for rail,row in signed['integrals'].items():
                    require(recorded[rail]['native']==row['nativeChargeC']
                            and isclose(recorded[rail]['waveform'],row['waveformChargeC'],rel_tol=1e-7),
                            'Coarse worker and replay disagree on '+rail)
            else:
                require(raw['status']=='RAW_ACQUIRED_NOT_QUALIFIED' and raw['nativeReturnCodes']==[0]
                        and raw['originalPlateauDiagnostic']['status']=='PASS',
                        'Fine native worker did not complete the selected event')
            measures = replay_measurement(interpreter,worker,checked(wave),case)
            saved = raw['measurement'] if stage=='coarse' else raw['originalPlateauDiagnostic']['measurement']
            require(saved == measures, 'Native measurements do not replay')
            direct_ref = load(bridge['paths']['direct'])[stage]
            direct = load(direct_ref)['metrics']
            differences = {key:relative(measures[key],direct[other]) for key,other in (
                           ('effectiveCapacitanceF','capacitanceFarads'),('deembeddedEnergyJ','eventEnergyJoules'))}
            require(all(d<=.05 for d in differences.values()), 'Native and direct paths disagree')
            result = directory/'verified.json'
            record(result,dict(inputs=ref(directory/'inputs.json'),actualDeck=ref(target/'actual.cir'),
                   workerResult=ref(target/'result.json'),charge=signed,direct=direct_ref,
                   measurements=measures,relativeDifferences=differences,eligibleForFlow=False,
                   **(dict(deadlineRecovery=ref(target.parent/'timeout.json'),executedWorker=ref(worker))
                      if target.parent!=directory else {})))
            receipts[stage] = ref(result)
            if stage == 'coarse':
                # Confirm the bridge can measure this event before dispatching the fine worker.
                selected_bridge_stage(selected_file,stage)
        coarse,fine = (load(receipts[k])['measurements'] for k in ('coarse','fine'))
        differences = {k:relative(coarse[k],fine[k]) for k in ('effectiveCapacitanceF','deembeddedEnergyJ')}
        require(all(d<=.05 for d in differences.values()), 'Native coarse and fine measurements disagree')
        record(output/'paired.json',dict(selected=ref(selected_file),stages=receipts,
               relativeDifferences=differences,eligibleForFlow=False))
        publish_selected_bridge(selected_file)
