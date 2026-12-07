"""Reacquire a localized DFF charge witness with both pinned LibCharX workers."""
import argparse
import fcntl
import re
import sys
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_event_refinement import record
from m02_ibex_finish_from_floorplan import checked
from m02_native_dff_event import WORKER, acquire_native, runtime, replay_measurement, same_measurement_deck
from m02_refine_rejected_charge import rejection_inputs, signed_integrals
from m02_native_event_bridge import native_event
from sequential_direct import relative
from sequential_latch_capacitance_v1 import trace


class NativeChargeRejected(ValueError):
    exit_code = 20


def charge_rejection(raw, integrals, stage):
    require(stage in ('coarse','fine'), 'Unknown native measurement step')
    failed = [pin for pin, row in integrals.items() if not row['withinFivePercent']]
    expected = 'PASS' if stage=='coarse' else 'RAW_ACQUIRED_NOT_QUALIFIED'
    if raw['status']!=expected:
        require(stage=='coarse' and raw['status']=='ERROR' and any(
            raw.get('error')==f"ValueError('native waveform integral mismatch {pin}')" for pin in failed),
            'Unexpected native acquisition result: '+str(raw.get('error')))
    return failed


def needs_tail(prefixes, integrals, end):
    for pin,rows in prefixes['prefixes'].items():
        witness = integrals[pin]
        boundary = [r for r in rows if abs(r['endSeconds']-end)<1e-17]
        require(len(boundary)==1,'Missing localized interval endpoint')
        scale = max(abs(witness['nativeChargeC']),abs(witness['waveformChargeC']))
        if not witness['withinFivePercent'] and abs(boundary[0]['differenceC']) <= .05*scale:
            return True
    return False


def timeout_retry(run, worker, stop, acquire, stage):
    """Preserve a timed-out native run and change only its wall-clock allowance."""
    original, extended_seconds = {'coarse': (450,900), 'fine': (900,1800)}[stage]
    result = read(run/'result.json')
    log = run/'native.log'
    times = re.findall(r'Reference value\s*:\s*([0-9.eE+-]+)',log.read_text(errors='replace'))
    require(result['status']=='ERROR' and result.get('error')=="ValueError('native acquisition failed')"
            and original<=result['elapsedSeconds']<original+15 and times and 0<float(times[-1])<stop
            and not (run/'trace.txt').exists(), 'Missing native waveform without a verified timeout')
    source = worker.read_text()
    require(source.count(f'timeout={original}')==2, 'Original native worker deadline changed')
    folder = run.parent/f'wall-time-{extended_seconds}'
    if acquire:
        folder.mkdir(exist_ok=True)
    extended = folder/'worker_v1.py'
    text = source.replace(f'timeout={original}',f'timeout={extended_seconds}')
    if acquire and not extended.exists():
        extended.write_text(text)
    require(extended.read_text()==text,'Native worker differs beyond wall-clock deadline')
    measurement = worker.parent/'measure_v1.py'
    module = folder/measurement.name
    if acquire and not module.exists():
        module.symlink_to(measurement)
    require(module.resolve(strict=True)==measurement.resolve(strict=True),'Different native measurement module')
    evidence = dict(originalWorker=ref(worker),worker=ref(extended),measurement=ref(measurement),
                    result=ref(run/'result.json'),log=ref(log),deck=ref(run/'actual.cir'),
                    lastSimulatedSeconds=float(times[-1]),targetSeconds=stop,wallSeconds=extended_seconds)
    if acquire:
        record(folder/'timeout.json',evidence)
    else:
        require(read(folder/'timeout.json')==evidence,'Changed execution deadline evidence')
    return extended, folder/'acquisition'


def acquire_pair(witness, out, acquire, lock, tail_witness=None):
    metric = read(witness)
    audit = load(metric['readback'])
    inputs = load(audit['input'])
    parent = load(inputs['parent'])
    rejection = rejection_inputs(checked(parent['rejection']))
    verification = load(rejection['fine'])
    require(audit['intervalSampleSpacingVerified'] and audit['allFiveIntegralsWithinFivePercent']
            and metric['bothMetricsWithinFivePercent'] and inputs['requestedGapSeconds']==.25e-12,
            'A measured 0.25 ps local witness is required')
    require(metric['case']==rejection['case']==verification['case'] and verification['direct']==metric['direct']
            and parent['source']==verification['nativeDeck'], 'Different selected event')
    case_file = checked(metric['case'])
    case = read(case_file)
    base = Path(case['deck']).read_text()
    original_dir = case_file.parent
    select = load(verification['selection'])
    physical = load(load(select['capture'])['template'])
    for key in ('modelEntry','extractedNetlist','spinit','ngspice'):
        checked(physical[key])
    for binding in physical['models']:
        checked(binding)
    require(physical['spinit']==case['startup']==inputs['startup'] and physical['ngspice']==inputs['simulator']
            and 'm02_grid' not in base.lower(), 'Wrong simulation inputs')
    start,end = inputs['refinedIntervalSeconds']
    bounds = case['entry']['plan']['energyInterval']
    require(bounds[0]<start<end<bounds[1],'Invalid localized interval')
    refined = checked(verification['selection']).parent
    if tail_witness:
        prior = read(tail_witness)
        previous = load(prior['comparison'])
        require(load(previous['inputs'])['witness']==ref(witness)
                and checked(prior['comparison']).parent.parent==out.parent
                and checked(prior['comparison']).name=='integrals.json'
                and charge_rejection(load(previous['result']),previous['integrals']['integrals'],
                                     checked(prior['comparison']).parent.name)
                and any(not v['withinFivePercent'] for v in previous['integrals']['integrals'].values()),
                'Tail refinement requires a rejected native acquisition of the same event')
        require(needs_tail(prior,previous['integrals']['integrals'],end),
                'Observed discrepancy does not justify extending the tail')
        require(end+1e-9<bounds[1], 'Tail refinement exceeds event window')
    receipts = {}
    workers = {}
    runs = {}
    for stage,delta_ps,global_ps,folder in [('coarse',.25,5,WORKER.parent/'shards-v2'),('fine',.125,2.5,WORKER)]:
        interpreter,worker = runtime(folder)
        directory = out/stage
        directory.mkdir(exist_ok=True)
        points = ['0 0']+[f'{start+i*delta_ps*1e-12:.17g} {i%2}' for i in range(round((end-start)/(delta_ps*1e-12))+1)]
        if tail_witness:
            tail_gap = delta_ps*4e-12
            count = round(1e-9/tail_gap)
            points.extend(f'{end+i*tail_gap:.17g} {i%2}' for i in range(1,count+1))
        grid = '\n'.join(['V_M02_GRID m02_grid 0 PWL(']+['+ '+' '.join(points[i:i+8]) for i in range(0,len(points),8)]+['+ )'])+'\n'
        deck = directory/'base.cir'
        body = base+grid
        if deck.exists():
            require(deck.read_text()==body,'Native sampling input changed')
        else:
            require(acquire,'Missing native sampling input')
            deck.write_text(body)
        altered_case = directory/'case.json'
        record(altered_case,dict(case,deck=str(deck)))
        run = directory/'acquisition'
        original = original_dir/('coarse-acquisition' if stage=='coarse' else 'acquisition')
        original_deck = checked(rejection['deck'] if stage=='coarse' else verification['nativeDeck']).read_text()
        require(original_deck.startswith(base) and original_deck.count(str(original/'trace.txt'))==1,
                'Different original command deck')
        record(directory/'inputs.json',dict(witness=ref(witness),originalCase=metric['case'],case=ref(altered_case),
               worker=ref(worker),deck=ref(deck),stepSeconds=global_ps*1e-12,localStepSeconds=delta_ps*1e-12,
               **(dict(tailWitness=ref(tail_witness),tailGapSeconds=tail_gap) if tail_witness else {})))
        acquire_native(run,interpreter,worker,altered_case,acquire,lock)
        if not (run/'trace.txt').exists():
            worker,run = timeout_retry(run,worker,case['entry']['plan']['stopSeconds'],acquire,stage)
            acquire_native(run,interpreter,worker,altered_case,acquire,lock)
        workers[stage],runs[stage] = worker,run
        expected = body+original_deck[len(base):].replace(str(original/'trace.txt'),str(run/'trace.txt'))
        raw = read(run/'result.json')
        require(same_measurement_deck(expected,(run/'actual.cir').read_text()) and
                ref(run/'startup/spinit')['sha256']==inputs['startup']['sha256'], 'Executed native deck/startup differs')
        wave = ref(run/'trace.txt')
        signed = signed_integrals(wave,ref(run/'native.log'),bounds,global_ps*1e-12)
        _,rows = trace(wave)
        gap = max(b[0]-a[0] for a,b in zip(rows,rows[1:]) if a[0]<end and b[0]>start)
        require(gap<=delta_ps*1.00001e-12,'Localized physical spacing exceeds request')
        diagnostics = dict(inputs=ref(directory/'inputs.json'),result=ref(run/'result.json'),integrals=signed,
                           maximumLocalGapSeconds=gap,eligibleForFlow=False)
        if run.parent != directory:
            diagnostics['deadlineRecovery']=ref(run.parent/'timeout.json')
        if tail_witness:
            tail_steps = [b[0]-a[0] for a,b in zip(rows,rows[1:]) if a[0]<end+1e-9 and b[0]>end]
            diagnostics['maximumTailGapSeconds'] = max(tail_steps)
            require(max(tail_steps)<=tail_gap*1.00001,'Tail sampling exceeds requested spacing')
        record(directory/'integrals.json',diagnostics)
        if raw['status'] in ('PASS','RAW_ACQUIRED_NOT_QUALIFIED'):
            require(raw['traceSha256']==wave['sha256'], 'Native measurement belongs to another waveform')
        failed = charge_rejection(raw,signed['integrals'],stage)
        if failed:
            receipt = out/'native-rejection.json'
            record(receipt,dict(stage=stage,failedPins=failed,witness=ref(witness),
                                integrals=ref(directory/'integrals.json'),eligibleForFlow=False))
            raise NativeChargeRejected(str(receipt))
        saved = raw['measurement'] if stage=='coarse' else raw['originalPlateauDiagnostic']['measurement']
        require(raw['traceSha256']==wave['sha256'] and saved==replay_measurement(interpreter,worker,checked(wave),altered_case),
                'Independent worker measurement does not replay')
        direct_file = refined/(stage+'-direct-metrics.json')
        direct = read(direct_file)['metrics']
        differences = {k:relative(saved[k],direct[v]) for k,v in (
                  ('effectiveCapacitanceF','capacitanceFarads'),('deembeddedEnergyJ','eventEnergyJoules'))}
        require(all(d<=.05 for d in differences.values()),'Native/direct measurements disagree')
        receipt = directory/'verified.json'
        record(receipt,dict(integrals=ref(directory/'integrals.json'),measurement=saved,direct=ref(direct_file),
                            relativeDifferences=differences,eligibleForFlow=False))
        receipts[stage] = ref(receipt)
    a,b = [load(receipts[k])['measurement'] for k in ('coarse','fine')]
    differences = {k:relative(a[k],b[k]) for k in ('deembeddedEnergyJ','effectiveCapacitanceF')}
    require(all(d<=.05 for d in differences.values()),'Coarse and fine native metrics disagree')
    record(out/'paired.json',dict(paths=receipts,relativeDifferences=differences,eligibleForFlow=False))

    # The regular bridge recomputes quiet baselines and input charge, then compares both producers.
    fine_run = runs['fine']
    coarse_run = runs['coarse']
    verified_fine = dict(verification,scope='localized independent native fine-step acquisition',
            case=ref(out/'fine/case.json'),trace=ref(fine_run/'trace.txt'),nativeDeck=ref(fine_run/'actual.cir'),
            nativeLog=ref(fine_run/'native.log'),result=ref(fine_run/'result.json'),
            relativeDifferences=load(receipts['fine'])['relativeDifferences'],localSampling=receipts['fine'])
    if fine_run.parent != out/'fine':
        verified_fine.update(worker=ref(workers['fine']),deadlineRecovery=ref(fine_run.parent/'timeout.json'))
    record(out/'verification.json',verified_fine)
    record(out/'native-convergence.json',dict(scope='localized native acquisitions at both original global steps',
           eligibleForFlow=False,fine=ref(out/'verification.json'),coarseWorker=ref(workers['coarse']),
           coarseResult=ref(coarse_run/'result.json'),coarseTrace=ref(coarse_run/'trace.txt'),
           coarseDeck=ref(coarse_run/'actual.cir'),coarseLog=ref(coarse_run/'native.log'),
           directCoarse=ref(refined/'coarse-direct-metrics.json'),directConvergence=ref(refined/'direct-bridge-convergence.json'),
           localSampling=ref(out/'paired.json')))
    native_event(refined,out,WORKER.parents[1]/'independent-ff-extension-v1/execution-v6/runtime/libcharx/spice.py')


def replay_recovered_event(target, rejected, delivery, refined, event):
    directory = target/'native-local-resolution-v1'
    if (directory/'extended-tail-v1/paired.json').is_file():
        directory = directory/'extended-tail-v1'
    if not (directory/'paired.json').is_file():
        return None
    coarse = load(read(directory/'paired.json')['paths']['coarse'])
    integrals = load(coarse['integrals'])
    coarse_inputs = load(integrals['inputs'])
    witness = checked(coarse_inputs['witness'])
    metric = read(witness)
    local_result = load(metric['readback'])
    local_inputs = load(local_result['input'])
    diagnostic = load(local_inputs['parent'])
    rejection = rejection_inputs(checked(rejected))
    require(diagnostic['rejection']==rejected and metric['case']==rejection['case']
            and rejection['fine']==ref(target/'verification.json'), 'Local pair belongs to a different rejection')
    original = read(target/'verification.json')
    require(original['delivery']==ref(delivery) and original['event']==event
            and original['selection']==ref(refined/'selection.json'),'Different candidate or native event')
    with (directory/'native.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        tail = checked(coarse_inputs['tailWitness']) if 'tailWitness' in coarse_inputs else None
        acquire_pair(witness,directory,False,lock.fileno(),tail)
    convergence = ref(directory/'native-convergence.json')
    require(read(directory/'bridge-event-pair.json')['acquisition']==convergence,'Bridge pair differs from local acquisition')
    return convergence


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('witness',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--acquire',action='store_true')
    parser.add_argument('--tail-witness',type=Path,help='Extend sampling after a rejected localized native run')
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    with (out/'native.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        try:
            acquire_pair(args.witness.resolve(),out,args.acquire,lock.fileno(),args.tail_witness.resolve() if args.tail_witness else None)
        except NativeChargeRejected as error:
            print(str(error),file=sys.stderr)
            sys.exit(NativeChargeRejected.exit_code)
