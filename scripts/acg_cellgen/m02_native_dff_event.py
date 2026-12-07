"""Acquire or replay one refined, published DFF event using the frozen LibCharX worker."""
import argparse
import fcntl
import json
import os
import re
from pathlib import Path
import subprocess
import sys

import m02_dff_event_refinement as refinement
from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_event_refinement import record
from m02_mixed_event_refinement import run_event, coarse_independent_deck
from m02_ibex_finish_from_floorplan import checked, save
from m02_native_event_bridge import NativeIntegralRejected, native_event, project_events
from m02_screen_dff_event_baselines import published_capture
from sequential_bridge_contract import power_events
from sequential_direct import relative


WORKER = Path.home()/'dtco-m2-inputs/independent-ff-events-v1/case29-finite-2p5-raw-v2'
LOCK_SHA = '9e4698c1bad409f6cce9347f15dd4a3939bac5c79fe3a1bfdc495d0040fa951d'


def runtime(folder=WORKER):
    lock = checked(dict(path=str(WORKER/'lock.json'), sha256=LOCK_SHA))
    interpreter = Path.home()/'LibCharX/.venv/bin/python'
    worker = folder/'worker_v1.py'
    inventory = read(lock)['inputInventory']
    for name, binding in inventory.items():
        path = Path(name)
        if (path in (worker, folder/'measure_v1.py', interpreter, Path('/usr/local/bin/ngspice'))
                or '/runtime/libcharx/' in name or name.startswith('/usr/local/lib/ngspice/')):
            require(str(path.resolve()) == binding['resolved'] and ref(path)['sha256'] == binding['sha256'],
                    'Frozen acquisition dependency changed: '+name)
    return interpreter, worker


def replay_measurement(interpreter, worker, trace, case_file):
    # Use the independent worker's parser and evaluator in its own interpreter.
    program = """import json, runpy, sys
from pathlib import Path
worker, trace, case = sys.argv[1:]
native = runpy.run_path(worker)
entry = json.loads(Path(case).read_text())['entry']
control = {'set':'S','reset':'R'}[entry['variant']]
print(json.dumps(native['measure'](native['read_trace'](trace, control), entry), allow_nan=False))
"""
    replay = subprocess.run([str(interpreter),'-I','-c',program,str(worker),str(trace),str(case_file)],
                            capture_output=True,text=True,check=True)
    return json.loads(replay.stdout)


def compare(result, trace, direct):
    require(result['status'] == 'RAW_ACQUIRED_NOT_QUALIFIED' and result['nativeReturnCodes'] == [0]
            and result['traceSha256'] == trace['sha256'], 'Native acquisition or waveform mismatch')
    diagnostic = result['originalPlateauDiagnostic']
    require(diagnostic['status'] == 'PASS', 'Independent event measurement rejected: '+str(diagnostic.get('error')))
    measured = diagnostic['measurement']
    differences = {key:relative(direct[other], measured[key]) for key, other in
                   [('effectiveCapacitanceF','capacitanceFarads'), ('deembeddedEnergyJ','eventEnergyJoules')]}
    require(all(value <= .05 for value in differences.values()), 'Independent event differs from direct measurement')
    return differences


def same_measurement_deck(expected, actual):
    # Only the bounds keywords in the five integral commands are case insensitive.
    pattern = (r'(?m)^(meas tran check_(vsup|vret|vin_d|vin_c|vin_ctrl) integ i\(\2\) )'
               r'(?i:from)=(\S+) (?i:to)=(\S+)$')
    def normalize(deck):
        return re.sub(pattern,r'\1from=\3 to=\4',deck)
    return normalize(expected) == normalize(actual)


def acquire_native(run, interpreter, worker, case_file, acquire, lock_fd):
    """Reuse a terminal result; preserve an interrupted, unpublished attempt before restarting."""
    result = run/'result.json'
    if run.exists():
        try:
            read(result)
            return
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        require(acquire and lock_fd is not None, 'Incomplete independent acquisition: '+str(run))
        markers = (('verification.json',) if run.name == 'acquisition'
                   else ('native-convergence.json', 'coarse-rejection.json'))
        require(not any((run.parent/name).exists() for name in markers),
                'Published acquisition is missing its original result: '+str(run))
        # The worker inherits native.lock. Its simulator child can survive the worker's death.
        # Both frozen workers direct the simulator's stdout to this exact log.
        log = run/'native.log'
        if log.is_file():
            for process in Path('/proc').glob('[0-9]*'):
                try:
                    if process.stat().st_uid != os.getuid() or (process/'comm').read_text().strip() != 'ngspice':
                        continue
                    try:
                        writes_log = (process/'fd/1').samefile(log)
                    except PermissionError:
                        # Linux may revoke access to /proc/PID/fd while ngspice is exiting.
                        # A zombie has closed its descriptors; a live inaccessible process
                        # still prevents recovery until its output can be identified.
                        state = (process/'stat').read_text().rsplit(')',1)[1].split()[0]
                        if state in ('Z','X','x'):
                            continue
                        writes_log = (process/'fd/1').samefile(log)
                    if writes_log:
                        raise ValueError('Native log still has a live writer: '+str(process))
                except (FileNotFoundError, ProcessLookupError):
                    continue
        archive = run.with_name(run.name+'-interrupted-1')
        number = 1
        while archive.exists():
            number += 1
            archive = run.with_name(f'{run.name}-interrupted-{number}')
        run.rename(archive)
    require(acquire, 'Missing independent acquisition: '+str(run))
    attempt = subprocess.run([str(interpreter),str(worker),str(case_file),str(run)],
                             pass_fds=() if lock_fd is None else (lock_fd,))
    if not result.is_file():
        attempt.check_returncode()
        raise ValueError('Native worker exited without a measurement record: '+str(run))


def process(delivery, refined, out, acquire, lock_fd=None):
    selection = read(refined/'selection.json')
    capture = checked(selection['capture'])
    request = checked(read(capture)['template'])
    require(capture == published_capture(delivery, request), 'Different published clock or selected cell')
    require(all((refined/side/'waveform.dat').is_file() for side in ('direct','independent')),
            'Both completed refined waveforms are required')
    run_event(capture, selection['event'], refined, acquire=acquire)
    fine = read(refined/'fine.json')
    entry = read(checked(fine['entry']))
    deck = checked(fine['results']['independent']['deck']).read_text()
    spec = read(request)
    inputs = re.findall(r'(?im)^\.include\s+"([^"]+)"\s*$', deck)
    require(inputs == [str(checked(spec[k])) for k in ('modelEntry','extractedNetlist')]
            and checked(spec['ngspice']) == Path('/usr/local/bin/ngspice'), 'Different physical inputs or simulator')
    marker = '.options method=gear maxord=2'
    require(deck.count(marker) == 1, 'Unexpected independent bench')
    base = deck.split(marker)[0].rstrip()+'\n'
    path = out/'base.cir'
    if path.exists():
        require(path.read_text() == base, 'Different base deck')
    else:
        require(acquire, 'Missing base deck')
        path.write_text(base)
    worker_case = dict(deck=str(path), entry=entry, startup=read(request)['spinit'])
    require(acquire or (out/'case.json').exists(), 'Missing native case')
    record(out/'case.json', worker_case)
    interpreter, worker = runtime()
    run = out/'acquisition'
    acquire_native(run,interpreter,worker,out/'case.json',acquire,lock_fd)
    result = read(run/'result.json')
    require(result.get('status') == 'RAW_ACQUIRED_NOT_QUALIFIED',
            'Independent fine-step acquisition failed: '+str(result.get('error',result.get('status'))))
    trace = run/'trace.txt'
    expected = deck.replace('wrdata waveform.dat ', 'wrdata '+str(trace)+' ')
    require(expected != deck and same_measurement_deck(expected,(run/'actual.cir').read_text()), 'Different native command deck')
    require(result['startupSha256'] == worker_case['startup']['sha256'] == ref(run/'startup/spinit')['sha256'],
            'Different simulator startup')
    direct = read(refined/'fine-direct-metrics.json')
    delta = compare(result, ref(trace), direct['metrics'])
    native_log = (run/'native.log').read_text()
    require(re.findall(r'(?m)^\s*num_threads\s+(\d+)\s*$', native_log) == ['1'],
            'Missing single-thread native execution')
    require(replay_measurement(interpreter,worker,trace,out/'case.json')
            == result['originalPlateauDiagnostic']['measurement'], 'Independent waveform replay differs')
    receipt = dict(scope='single published event, independent native fine-step acquisition',
                   eligibleForFlow=False, event=selection['event'], delivery=ref(delivery),
                   selection=ref(refined/'selection.json'), convergence=ref(refined/'convergence.json'),
                   runtimeInventory=ref(WORKER/'lock.json'), worker=ref(worker), case=ref(out/'case.json'),
                   trace=ref(trace), nativeDeck=ref(run/'actual.cir'), nativeLog=ref(run/'native.log'),
                   result=ref(run/'result.json'), direct=ref(refined/'fine-direct-metrics.json'),
                   relativeDifferences=delta)
    record(out/'verification.json',receipt)
    print(json.dumps(delta),file=sys.stderr)


def integral_rejection(interpreter, worker, directory, run, case_file, result):
    match = re.fullmatch(r"ValueError\('native waveform integral mismatch (vsup|vret|vin_d|vin_c|vin_ctrl)'\)",result.get('error',''))
    require(match is not None, 'Independent 5 ps acquisition failed: '+str(result.get('error')))
    name = match[1]
    program = """import json, re, runpy, sys
from pathlib import Path
worker, folder, case, name = sys.argv[1:]
run = Path(folder)
entry = json.loads(Path(case).read_text())['entry']
ctrl = {'set':'S','reset':'R'}[entry['variant']]
native = runpy.run_path(worker)
wave = native['read_trace'](run/'trace.txt', ctrl)
signal = 'vin_'+ctrl if name=='vin_ctrl' else name
samples = native['_interval'](wave['time'],wave['i('+signal.upper()+')'],*entry['plan']['energyInterval'],5.00001e-12)
charge = native['_integral'](samples)
gross = native['_integral']([(t,abs(i)) for t,i in samples])
values = re.findall(r'(?im)^\\s*check_'+name+r'\\s*=\\s*([0-9e.+-]+)',(run/'native.log').read_text())
if len(values)!=1: raise ValueError('Missing native charge witness')
observed = float(values[0])
print(json.dumps(dict(nativeChargeC=observed,waveformChargeC=charge,absoluteCurrentIntegralC=gross,
                      relativeDifference=abs(observed-charge)/max(abs(observed),abs(charge))),allow_nan=False))
"""
    data = subprocess.run([str(interpreter),'-I','-c',program,str(worker),str(run),str(case_file),name],
                          capture_output=True,text=True,check=True)
    witness = json.loads(data.stdout)
    require(witness['relativeDifference']>.05, 'Native rejection did not reproduce')
    receipt = directory/'coarse-rejection.json'
    record(receipt,dict(reason=result['error'],source=name,limit=.05,values=witness,
                        fine=ref(directory/'verification.json'),case=ref(case_file),worker=ref(worker),
                        waveform=ref(run/'trace.txt'),deck=ref(run/'actual.cir'),nativeLog=ref(run/'native.log'),
                        result=ref(run/'result.json'),eligibleForFlow=False))
    from m02_replay_charge_quadrature import diagnose
    diagnose(receipt,directory/'quadrature-replay.json')
    raise NativeIntegralRejected(receipt)


def paired_steps(refined, directory, acquire, lock_fd):
    fine = read(directory/'verification.json')
    case_file = checked(fine['case'])
    selection = load(fine['selection'])
    coarse = load(selection['source'])
    deck = checked(coarse['results']['independent']['deck']).read_text()
    normalized=coarse_independent_deck(deck)
    if normalized is not None:
        receipt=load(load(fine['convergence'])['coarse'])
        bound=checked(receipt['results']['independent']['deck'])
        require(bound==refined/'mixed-coarse/independent.cir' and bound.read_text()==normalized,
                'Mixed-source coarse bench differs from selected event')
        deck=normalized
    interpreter, worker = runtime(WORKER.parent/'shards-v2')
    run = directory/'coarse-acquisition'
    acquire_native(run,interpreter,worker,case_file,acquire,lock_fd)
    trace = run/'trace.txt'
    result = read(run/'result.json')
    expected = deck.replace('wrdata waveform.dat ', 'wrdata '+str(trace)+' ')
    require(expected != deck and same_measurement_deck(expected,(run/'actual.cir').read_text()), 'Different native coarse bench')
    if result['status'] != 'PASS':
        require(ref(run/'startup/spinit')['sha256'] == read(case_file)['startup']['sha256'], 'Different startup')
        integral_rejection(interpreter,worker,directory,run,case_file,result)
    require(result['traceSha256'] == ref(trace)['sha256'] != fine['trace']['sha256'] and
            result['startupSha256'] == read(case_file)['startup']['sha256'] == ref(run/'startup/spinit')['sha256'],
            'Different coarse waveform or startup')
    measured = replay_measurement(interpreter,worker,trace,case_file)
    require(measured == result['measurement'], 'Independent coarse waveform replay differs')
    direct = read(refined/'coarse-direct-metrics.json')['metrics']
    fine_values = load(fine['result'])['originalPlateauDiagnostic']['measurement']
    differences = {}
    for key,other in [('effectiveCapacitanceF','capacitanceFarads'),('deembeddedEnergyJ','eventEnergyJoules')]:
        differences[key] = dict(coarseVsDirect=relative(measured[key],direct[other]),
                                coarseVsFine=relative(measured[key],fine_values[key]))
        require(all(value <= .05 for value in differences[key].values()), 'Native paired-step disagreement: '+key)
    record(directory/'native-convergence.json',dict(scope='one event, native direct and LibCharX step checks',
           eligibleForFlow=False,fine=ref(directory/'verification.json'),coarseWorker=ref(worker),
           coarseResult=ref(run/'result.json'),coarseTrace=ref(trace),coarseDeck=ref(run/'actual.cir'),
           coarseLog=ref(run/'native.log'),directCoarse=ref(refined/'coarse-direct-metrics.json'),
           directConvergence=ref(refined/'direct-bridge-convergence.json'),relativeDifferences=differences))


def single(delivery, refined, directory, acquire, paired=False):
    if acquire:
        directory.mkdir(parents=True,exist_ok=True)
    with (directory/'native.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        process(delivery,refined,directory,acquire,lock.fileno())
        if paired:
            paired_steps(refined,directory,acquire,lock.fileno())
            native_event(refined,directory,Path.home()/'dtco-m2-inputs/independent-ff-extension-v1/execution-v6/runtime/libcharx/spice.py')


def refinement_receipt(folder):
    return dict(convergence=ref(folder/'convergence.json'), baselines=ref(folder/'bridge-baselines.json'),
                paths={side:ref(folder/(side+'-bridge-convergence.json')) for side in ('direct','independent')})


class DomainEventsRejected(ValueError):
    """All available events were checked and some still have rejection receipts."""


def static_q_excursion(source, capture, event, source_ref):
    """Bind a static-Q rejection to actual samples from the selected event."""
    from sequential_latch_capacitance_v1 import trace
    selection = ref(source/'selection.json')
    require(load(selection)==dict(capture=ref(capture),event=event,source=source_ref),
            'Different static-Q event selection')
    convergence = read(source/'convergence.json')
    require(convergence['selection']==selection,'Different convergence selection')
    entry = read(source/'entry.json')
    plan = entry['plan']
    require(entry['event']['id']==event and plan['before']['Q']==plan['after']['Q'],
            'Output is not static for selected event')
    start,end = plan['energyInterval']
    vss,vdd = (entry['condition'][k] for k in ('vssV','vddV'))
    expected = vss + plan['before']['Q']*(vdd-vss)
    limit = .1*(vdd-vss)
    checks = {}
    for name,binding in [('coarse',convergence.get('coarse',source_ref)),('fine',convergence['fine'])]:
        pair = load(binding)
        require(pair['event']['id']==event,'Different measured event')
        for side,column in [('direct','v(sd_q)'),('independent','v(q)')]:
            waveform = pair['results'][side]['waveform']
            columns,rows = trace(waveform)
            index = columns.index(column)
            require(rows[0][0]<=start<end<=rows[-1][0],'Incomplete event waveform')
            worst = max((r for r in rows if start<=r[0]<=end),key=lambda r:abs(r[index]-expected))
            checks[name+'-'+side] = dict(waveform=waveform,timeSeconds=worst[0],volts=worst[index],
                                         outsideTolerance=abs(worst[index]-expected)>limit)
    require(any(row['outsideTolerance'] for row in checks.values()),'Static-Q rejection was not reproduced')
    path = source/'static-q-excursion.json'
    record(path,dict(selection=selection,entry=ref(source/'entry.json'),expectedVolts=expected,
                     toleranceVolts=limit,intervalSeconds=[start,end],measurements=checks,eligibleForFlow=False))
    return ref(path)


def domain_lock(directory, role):
    require(role in ('set','reset'), 'Unexpected DFF domain role')
    return directory/('native-libcharx-'+role+'-domain.lock')


def ordered_events(events, refined, directory, prefix, paired):
    result_file = 'coarse-acquisition/result.json' if paired else 'acquisition/result.json'
    def priority(item):
        index, _ = item
        leaf = f'event-{index:02d}'
        if (directory/(prefix+'-'+leaf)/result_file).is_file():
            return 0
        folder = refined/leaf
        for work in (folder, folder/'mixed-coarse'):
            for side in ('direct','independent'):
                if not (work/side).exists() and any(work.glob(side+'-attempt-*')):
                    return 2
        return 1
    return sorted(enumerate(events),key=priority)


def reconcile_recovered_events(progress, delivery, refined, directory, prefix, events, *, only=None):
    """Replay a recovery that became available after its event was visited."""
    from m02_native_edge_pair import replay_recovered_event
    candidates = list(progress['rejected']) if only is None else [only]
    for event in candidates:
        rejection = progress['rejected'][event]
        leaf = f'event-{events.index(event):02d}'
        target = directory/(prefix+'-'+leaf)
        local = target/'native-local-resolution-v1'
        if not any((local/name).is_file() for name in ('paired.json', 'extended-tail-v1/paired.json')):
            continue
        recovered = replay_recovered_event(target,rejection,delivery,refined/leaf,event)
        if recovered:
            progress['verified'][event] = recovered
            progress.setdefault('recoveredFrom',{})[event] = progress['rejected'].pop(event)


def domain(delivery, request, refined, directory, acquire, paired=False, *, collect_refinements=False):
    capture = published_capture(delivery,request)
    spec = read(request)
    role = read(capture)['role']
    master = spec['master']
    inventory = load(spec['fullEventLoadEvidence'])['cells'][master]['events']
    events = sorted(item['id'] for item in power_events('rising_'+role+'_dff',0))
    require(len(events) == len(set(events)) == 36 and set(events) == set(inventory), 'Incomplete event inventory')
    directory.mkdir(parents=True,exist_ok=True)
    prefix = 'native-libcharx-'+role
    summary = directory/(prefix+('-paired-domain.json' if paired else '-domain.json'))
    identity = dict(delivery=ref(delivery),request=ref(request),capture=ref(capture),events=events)
    with domain_lock(directory,role).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        record(directory/(prefix+'-selection.json'),identity)
        progress = dict(selection=ref(directory/(prefix+'-selection.json')),eligibleForFlow=False,
                        state='checking',verified={},rejected={},pending=list(events))
        save(summary,progress)
        candidates = ordered_events(events, refined, directory, prefix, paired)
        adapter = ref(Path(refinement.__file__).resolve())
        for index,event in enumerate(events):
            folder = refined/f'event-{index:02d}'
            for name in ('coarse-direct','coarse-independent','fine-direct','fine-independent'):
                metrics = folder/(name+'-metrics.json')
                if not metrics.is_file():
                    continue
                try:
                    require(read(metrics)['adapter'] == adapter, 'Recorded measurement adapter differs: '+str(metrics))
                except (KeyError,TypeError,ValueError,OSError) as error:
                    progress.update(state='failed',failedStage='refinement-inputs',failedEvent=event,error=str(error))
                    save(summary,progress)
                    raise
        for index,event in candidates:
            leaf = 'event-'+format(index,'02d')
            source = refined/leaf
            target = directory/(prefix+'-'+leaf)
            try:
                if acquire and not (source/'independent-bridge-convergence.json').is_file():
                    run_event(capture,event,source)
                if not (source/'independent-bridge-convergence.json').is_file():
                    if (source/'static-q-excursion.json').exists():
                        raise ValueError('static signal excursion Q')
                    continue
                require(read(source/'selection.json') == dict(capture=ref(capture),event=event,
                        source=load(inventory[event]['sources']['eventEnergy'])['source']), 'Unexpected refined event')
                if not acquire and not (target/'acquisition/result.json').is_file():
                    continue
                if paired and not acquire and not (target/'coarse-acquisition/result.json').is_file():
                    continue
                single(delivery,source,target,acquire,paired)
            except subprocess.TimeoutExpired as error:
                if not acquire:
                    progress.update(state='failed',failedEvent=event,error=str(error),directory=str(target))
                    save(summary,progress)
                    raise
                command = [str(arg) for arg in error.cmd] if isinstance(error.cmd,(list,tuple)) else str(error.cmd)
                timeout = dict(command=command,timeoutSeconds=error.timeout,directory=str(target))
                progress.setdefault('timedOutEvents',{})[event] = timeout
                # A first refinement timeout has an archived deck and a longer retry window.
                # Finish unrelated events before making this one bounded recovery attempt.
                decks = {str(work/(side+'.cir')) for work in (source,source/'mixed-coarse')
                         for side in ('direct','independent') if any(work.glob(side+'-attempt-*'))}
                if (event not in progress.get('timeoutRetries',{}) and error.timeout<=601
                        and isinstance(command,list) and command and command[-1] in decks):
                    progress.setdefault('timeoutRetries',{})[event] = timeout
                    candidates.append((index,event))
                save(summary,progress)
                continue
            except NativeIntegralRejected as error:
                progress.get('timedOutEvents',{}).pop(event,None)
                progress['rejected'][event] = error.receipt
                if paired:
                    try:
                        reconcile_recovered_events(progress,delivery,refined,directory,prefix,events,only=event)
                    except (KeyError,TypeError,ValueError,OSError,subprocess.SubprocessError) as recovery_error:
                        progress.update(state='failed',failedStage='local-event-replay',failedEvent=event,
                                        error=str(recovery_error),directory=str(target))
                        progress['pending'].remove(event)
                        save(summary,progress)
                        raise
                progress['pending'].remove(event)
                save(summary,progress)
                continue
            except (KeyError,TypeError,ValueError,OSError,subprocess.SubprocessError) as error:
                if isinstance(error,ValueError) and str(error)=='static signal excursion Q':
                    binding = load(inventory[event]['sources']['eventEnergy'])['source']
                    try:
                        evidence = static_q_excursion(source,capture,event,binding)
                    except (KeyError,TypeError,ValueError,OSError) as witness_error:
                        progress.update(state='failed',failedStage='static-q-replay',failedEvent=event,
                                        error=str(witness_error),directory=str(source))
                        save(summary,progress)
                        raise
                    progress.get('timedOutEvents',{}).pop(event,None)
                    progress.setdefault('functionalFailures',{})[event] = evidence
                    save(summary,progress)
                    continue
                progress.update(state='failed',failedEvent=event,error=str(error),directory=str(target))
                save(summary,progress)
                raise
            progress.get('timedOutEvents',{}).pop(event,None)
            progress['verified'][event] = ref(target/('native-convergence.json' if paired else 'verification.json'))
            progress['pending'].remove(event)
            save(summary,progress)
        if paired and progress['rejected']:
            try:
                reconcile_recovered_events(progress,delivery,refined,directory,prefix,events)
                save(summary,progress)
            except (KeyError,TypeError,ValueError,OSError,subprocess.SubprocessError) as error:
                progress.update(state='failed',failedStage='local-event-replay',error=str(error))
                save(summary,progress)
                raise
        if progress.get('functionalFailures'):
            progress['state'] = 'failed'
            save(summary,progress)
            raise ValueError('Measured static-Q excursion in selected events: '+', '.join(progress['functionalFailures']))
        if progress.get('timedOutEvents'):
            progress['state'] = 'acquisition-timeout'
            save(summary,progress)
            raise subprocess.SubprocessError('Selected event acquisition timed out: '+', '.join(progress['timedOutEvents']))
        if collect_refinements and not progress['pending']:
            # Each event was revalidated inside single(), including coarse integral rejections.
            try:
                results = {event:refinement_receipt(refined/f'event-{i:02d}') for i,event in enumerate(events)}
                with (refined/'domain.lock').open('a') as refinement_lock:
                    fcntl.flock(refinement_lock,fcntl.LOCK_EX)
                    record(refined/'domain.json',dict(capture=ref(capture),events=results))
            except (KeyError,TypeError,ValueError,OSError) as error:
                progress.update(state='failed',failedStage='refinement-summary',error=str(error))
                save(summary,progress)
                raise
        if paired and len(progress['verified']) == len(events):
            try:
                pairs = {event:ref(checked(binding).parent/'bridge-event-pair.json')
                         for event,binding in progress['verified'].items()}
                projection = project_events(pairs,delivery)
                output = directory/(prefix+'-event-projection.json')
                record(output,dict(selection=progress['selection'],events=pairs,projection=projection))
                progress['projection'] = ref(output)
            except (KeyError,TypeError,ValueError,OSError) as error:
                progress.update(state='failed',failedStage='event-projection',error=str(error))
                save(summary,progress)
                raise
        progress['state'] = 'partial' if progress['pending'] else ('all-paired-events-verified' if paired else 'all-fine-events-verified')
        if progress['rejected']:
            progress['state'] = 'measured-events-rejected'
        save(summary,progress)
        if progress['rejected']:
            raise DomainEventsRejected('Independent event measurements rejected. See '+str(summary))
        print(str(len(progress['verified']))+'/36 independent events')
        return not progress['pending']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('delivery','refined','output'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--acquire',action='store_true',help='Start the native worker if no acquisition exists')
    parser.add_argument('--domain',metavar='SELECTED_REQUEST',type=Path,
                        help='Process all 36 events of the published cell, resuming from existing acquisitions')
    parser.add_argument('--paired-steps',action='store_true',help='Also measure and compare the independent 5 ps acquisition')
    args = parser.parse_args()
    delivery, refined, output = (path.resolve() for path in (args.delivery,args.refined,args.output))
    if args.domain:
        complete = domain(delivery,args.domain.resolve(),refined,output,args.acquire,args.paired_steps)
        raise SystemExit(0 if complete else 2)
    single(delivery,refined,output,args.acquire,args.paired_steps)
