"""Resume a rejected published DFF event from the paired-domain report."""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import sys

from dff_producer import require
from m02_refine_rejected_charge import rejection_inputs
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_dff_event_refinement import record
from m02_screen_dff_event_baselines import published_capture
from m02_native_edge_pair import NativeChargeRejected, needs_tail
from m02_native_dff_event import DomainEventsRejected, domain, domain_lock
from sequential_bridge_contract import power_events


class EventMeasurementRejected(ValueError):
    """A completed event measurement missed the threshold and has a saved receipt."""


def commands(report, index):
    summary = read(report)
    selected = load(summary['selection'])
    capture = published_capture(checked(selected['delivery']),checked(selected['request']))
    role = read(capture)['role']
    prefix = 'native-libcharx-'+role
    events = sorted(item['id'] for item in power_events('rising_'+role+'_dff',0))
    require(ref(capture)==selected['capture'] and events==selected['events'] and len(events)==36 and
            report.name==prefix+'-paired-domain.json' and summary['selection']==ref(report.parent/(prefix+'-selection.json')),
            'Domain differs from the published candidate')
    require(0<=index<len(events),'Event index out of range')
    event = events[index]
    rejected = summary['rejected'].get(event) or summary.get('recoveredFrom',{}).get(event)
    require(rejected is not None,'Selected event has no recorded rejection')
    directory = report.parent/f'{prefix}-event-{index:02d}'
    return recovery_commands(directory,event,rejected,checked(selected['delivery']),capture)


def recovery_commands(directory,event,rejected,delivery,capture):
    receipt = checked(rejected)
    require(receipt.parent==directory and receipt.name in ('coarse-rejection.json','fine-rejection.json'),
            'Expected the original event integral rejection')
    rejection = rejection_inputs(receipt)
    fine = load(rejection['fine'])
    require(fine['case']==rejection['case'] and fine['event']==event and fine['delivery']==ref(delivery)
            and load(fine['selection'])['capture']==ref(capture),'Rejection differs from selected event')
    physical = directory/'physical-1p25'
    local = physical/'edge-resolution-v1'
    native = directory/'native-local-resolution-v1'
    source = Path(__file__).resolve().parent
    stages = [
        ('physical-step','m02_refine_rejected_charge.py',[checked(rejected),physical]),
        ('locate-edge','m02_locate_charge_discrepancy.py',[physical/'physical-step-comparison.json',physical/'prefix-integrals.json']),
        ('local-sampling','m02_dff_edge_resolution.py',[physical/'prefix-integrals.json',local,'--acquire']),
        ('native-pair','m02_native_edge_pair.py',[local/'metric-comparison.json',native,'--acquire'])]
    return event, native, {stage:[sys.executable,str(source/script),*map(str,args)] for stage,script,args in stages}


def record_partial_recovery(report, event, native, role):
    """Recheck one recovered event while other measured rejections prevent qualification."""
    from m02_native_edge_pair import replay_recovered_event
    with domain_lock(report.parent,role).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        summary = read(report)
        if (summary['state']!='measured-events-rejected' or len(summary['rejected'])<2
                or event not in summary['rejected'] or summary.get('pending')):
            return False
        remaining(report)
        selected = load(summary['selection'])
        binding = summary['rejected'][event]
        rejection = checked(binding)
        refined = checked(load(rejection_inputs(rejection)['fine'])['selection']).parent
        for value in (*summary['verified'].values(), *summary['rejected'].values()):
            checked(value)
        convergence = replay_recovered_event(rejection.parent,binding,checked(selected['delivery']),refined,event)
        require(convergence==ref(native/'native-convergence.json'), 'Different recovered event measurement')
        summary['verified'][event] = convergence
        summary.setdefault('recoveredFrom',{})[event] = summary['rejected'].pop(event)
        save(report,summary)
        return True


def refresh_domain(report, event, native):
    for role in ('reset','set'):
        if report.name==f'native-libcharx-{role}-paired-domain.json' and record_partial_recovery(report,event,native,role):
            return
    prior = read(report)
    selected = load(prior['selection'])
    binding = prior['rejected'].get(event) or prior['recoveredFrom'][event]
    original = rejection_inputs(checked(binding))
    fine = load(original['fine'])
    refined = checked(fine['selection']).parent.parent
    try:
        domain(checked(selected['delivery']), checked(selected['request']), refined,
               report.parent, acquire=False, paired=True)
    except DomainEventsRejected:
        pass
    current = read(report)
    require(current['selection']==prior['selection'] and
            current['verified'].get(event)==ref(native/'native-convergence.json') and
            current.get('recoveredFrom',{}).get(event)==binding,
            'Recovered event did not enter its original published domain')


def retry(report,index,execute):
    event,native,stages = commands(report,index)
    print(json.dumps(dict(event=event,commands=stages),indent=2),flush=True)
    if execute:
        native = execute_recovery(event,native,stages)
        refresh_domain(report,event,native)
        print(json.dumps(dict(event=event,bridge=ref(native/'bridge-event-pair.json'))))


def execute_recovery(event,native,stages):
    for name,argv in stages.items():
        result = subprocess.run(argv,stdout=sys.stderr)
        if name=='local-sampling' and result.returncode==0:
            local = Path(argv[3])
            reading = read(local/'readback.json')
            metrics = read(local/'metric-comparison.json')
            pins = [pin for pin,v in reading['physicalResult']['integrals'].items() if not v['withinFivePercent']]
            if pins or not reading['intervalSampleSpacingVerified'] or not metrics['bothMetricsWithinFivePercent']:
                if pins:
                    locate = Path(__file__).with_name('m02_locate_charge_discrepancy.py')
                    subprocess.run([sys.executable,str(locate),str(local/'readback.json'),
                                    str(local/'prefix-integrals.json')],check=True,stdout=sys.stderr)
                record(local/'retry-rejection.json',dict(event=event,stage=name,failedPins=pins,
                       readback=ref(local/'readback.json'),metrics=ref(local/'metric-comparison.json'),
                       prefixes=ref(local/'prefix-integrals.json') if pins else None,eligibleForFlow=False))
                setup = load(reading['input'])
                if not (pins and reading['intervalSampleSpacingVerified'] and
                        needs_tail(read(local/'prefix-integrals.json'),reading['physicalResult']['integrals'],
                                   setup['refinedIntervalSeconds'][1])):
                    raise EventMeasurementRejected('Local sampling rejected for '+event+'; see '+str(local/'retry-rejection.json'))
                extended = local/'extended-tail-v1'
                subprocess.run([*argv[:3],str(extended),'--acquire','--tail-witness',
                                str(local/'prefix-integrals.json')],check=True,stdout=sys.stderr)
                metric = read(extended/'metric-comparison.json')
                check = load(metric['readback'])
                if not (check['allFiveIntegralsWithinFivePercent'] and check['intervalSampleSpacingVerified']
                        and metric['bothMetricsWithinFivePercent']):
                    record(extended/'retry-rejection.json', dict(event=event, stage=name,
                           readback=metric['readback'], metrics=ref(extended/'metric-comparison.json'),
                           eligibleForFlow=False))
                    raise EventMeasurementRejected('Extended sampling rejected for '+event+'; see '+
                                                   str(extended/'retry-rejection.json'))
                stages['native-pair'][2] = str(extended/'metric-comparison.json')
        if name=='native-pair' and result.returncode==NativeChargeRejected.exit_code:
            rejection = read(native/'native-rejection.json')
            stage = native/rejection['stage']
            require(rejection['stage'] in ('coarse','fine') and rejection['witness']==ref(Path(argv[2]))
                    and rejection['integrals']==ref(stage/'integrals.json'), 'Different rejected native step')
            integral = load(rejection['integrals'])
            witness = load(load(integral['inputs'])['witness'])
            setup = load(load(witness['readback'])['input'])
            extended_window = 'tailWitness' in setup
            prefix = stage/('extended-window-prefixes.json' if extended_window else 'prefix-integrals.json')
            locate = Path(__file__).with_name('m02_locate_charge_discrepancy.py')
            subprocess.run([sys.executable,str(locate),str(stage/'integrals.json'),str(prefix),
                            *(['--include-local-end'] if extended_window else [])],check=True,stdout=sys.stderr)
            if needs_tail(read(prefix),integral['integrals']['integrals'],setup['refinedIntervalSeconds'][1]):
                native = native/'extended-tail-v1'
                result = subprocess.run([*argv[:3],str(native),'--acquire','--tail-witness',str(prefix)],stdout=sys.stderr)
            if result.returncode==NativeChargeRejected.exit_code:
                raise EventMeasurementRejected('Native charge rejected for '+event+'; see '+str(native/'native-rejection.json'))
        require(result.returncode==0,f'{name} failed for {event} (exit {result.returncode})')
    bridge = read(native/'bridge-event-pair.json')
    require(bridge['event']==event and bridge['acquisition']==ref(native/'native-convergence.json'),
            'Missing completed native bridge measurement')
    return native


def remaining(report):
    summary = read(report)
    selection = load(summary['selection'])
    events = selection['events']
    failed, passed = set(summary['rejected']), set(summary['verified'])
    require(len(events)==len(set(events))==36 and events==sorted(events)
            and not summary['pending'] and not (failed & passed) and failed | passed == set(events),
            'Retry requires a completed measurement pass for all 36 selected events')
    require(summary['state']==('measured-events-rejected' if failed else 'all-paired-events-verified'),
            'Domain has no terminal measurement result')
    if not failed:
        projection = load(summary['projection'])
        require(projection['selection']==summary['selection'] and set(projection['events'])==passed,
                'Completed domain lacks the selected projection')
        for event,binding in summary['verified'].items():
            receipt = checked(binding)
            pair_file = checked(projection['events'][event])
            require(pair_file == receipt.parent/'bridge-event-pair.json',
                    'Projected pair belongs to another event directory: '+event)
            pair = read(pair_file)
            require(pair['event']==event and pair['acquisition']==binding,
                    'Projected pair differs from the verified measurement: '+event)
    return [(i,event) for i,event in enumerate(events) if event in failed]


def completed_domain_inputs(report):
    """Locate the original measurements before replaying an interrupted domain summary."""
    summary = read(report)
    identity = load(summary['selection'])
    role = load(identity['capture'])['role']
    prefix = 'native-libcharx-'+role
    events = sorted(item['id'] for item in power_events('rising_'+role+'_dff', 0))
    require(report.name == prefix+'-paired-domain.json' and identity['events'] == events
            and summary['selection'] == ref(report.parent/(prefix+'-selection.json')),
            'Interrupted report differs from the selected event domain')
    roots = set()
    for index, event in enumerate(events):
        leaf = f'event-{index:02d}'
        folder = report.parent/(prefix+'-'+leaf)
        fine = read(folder/'verification.json')
        binding = checked(fine['selection'])
        selected = read(binding)
        require(fine['delivery'] == identity['delivery'] and fine['event'] == event
                and selected['event'] == event and selected['capture'] == identity['capture']
                and binding.name == 'selection.json' and binding.parent.name == leaf
                and (folder/'coarse-acquisition/result.json').is_file(),
                'Incomplete or mismatched native measurement: '+event)
        roots.add(binding.parent.parent)
    require(len(roots)==1, 'Event measurements belong to different refinement runs')
    return checked(identity['delivery']), checked(identity['request']), roots.pop()


def retry_remaining(report,execute,limit):
    if execute and read(report)['state'] == 'checking':
        role = next((role for role in ('set','reset')
                     if report.name==f'native-libcharx-{role}-paired-domain.json'),None)
        with domain_lock(report.parent,role).open('a') as lock:
            # A live collector may still be creating the remaining acquisitions.
            fcntl.flock(lock,fcntl.LOCK_SH)
            inputs = completed_domain_inputs(report) if read(report)['state']=='checking' else None
        if inputs:
            try:
                domain(*inputs, report.parent, acquire=False, paired=True)
            except DomainEventsRejected:
                pass
    pending = remaining(report)
    selected = pending if limit is None else pending[:limit]
    print(json.dumps(dict(report=str(report),remaining=len(pending),selected=selected)),flush=True)
    if execute:
        failures = []
        for index,event in selected:
            try:
                retry(report,index,True)
            except EventMeasurementRejected as error:
                require((index,event) in remaining(report),'Measurement rejection missing from selected domain')
                failures.append(str(error))
                print(str(error), file=sys.stderr, flush=True)
                continue
            require((index,event) not in remaining(report),'Event still rejected after retry')
        if failures:
            raise EventMeasurementRejected('Unresolved selected measurements:\n'+'\n'.join(failures))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paired_domain',type=Path)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('event_index',type=int,nargs='?')
    choice.add_argument('--all-rejected',action='store_true',help='Retry selected events, retain measured failures, and stop on execution or evidence errors')
    parser.add_argument('--limit',type=int,help='Maximum rejected events to attempt in this invocation')
    parser.add_argument('--execute',action='store_true')
    args = parser.parse_args()
    if args.limit is not None and (not args.all_rejected or args.limit<1):
        parser.error('--limit requires --all-rejected and a positive number')
    report = args.paired_domain.resolve(strict=True)
    def dispatch():
        if args.all_rejected:
            retry_remaining(report,args.execute,args.limit)
        else:
            retry(report,args.event_index,args.execute)
    if args.execute:
        with report.with_suffix('.retry.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            dispatch()
    else:
        dispatch()
