"""Measure all switching events for one DFF selected in the DTCO results."""
import argparse
from contextlib import redirect_stdout
import fcntl
import json
import subprocess
import sys
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_native_dff_event import DomainEventsRejected, NativeIntegralRejected, domain, reconcile_recovered_events, refinement_receipt, single, static_q_excursion
from m02_mixed_event_refinement import run_event
from m02_ibex_finish_from_floorplan import checked
from m02_retry_selected_event import remaining, retry_remaining
from m02_screen_dff_event_baselines import published_capture, screen
from sequential_bridge_contract import power_events


def measured_rejections(report, refined, identity):
    if not report.is_file() or not (refined/'domain.json').is_file():
        return False
    summary = read(report)
    if summary.get('state')!='measured-events-rejected' or summary.get('pending'):
        return False
    require(load(summary['selection'])==identity,'Different selected domain before retry')
    require(remaining(report),'No measured rejection to retry')
    for binding in (*summary['verified'].values(), *summary['rejected'].values()):
        checked(binding)
    receipts = {event: refinement_receipt(refined/f'event-{i:02d}')
                for i,event in enumerate(identity['events'])}
    require(read(refined/'domain.json')==dict(capture=identity['capture'],events=receipts),
            'Stored refinement domain differs from selected event receipts')
    return True


def acquire_selected(delivery,request,refined,directory,report,identity):
    if measured_rejections(report,refined,identity):
        retry_remaining(report,True,None)
        require(not remaining(report),'DFF event domain still contains rejected measurements')
        return
    try:
        require(domain(delivery,request,refined,directory,acquire=True,paired=True,collect_refinements=True),
                'Native acquisition returned with unmeasured events')
    except DomainEventsRejected:
        require(load(read(report)['selection'])==identity,'Different selected domain after acquisition')
        retry_remaining(report,True,None)
    require(not remaining(report),'DFF event domain still contains rejected measurements')


def functional_failures(record, refined, identity, measured):
    failures = dict(record.get('functionalFailures',{}))
    # Older interrupted batches recorded the event and error before a waveform receipt existed.
    event = record.get('failedEvent')
    events = identity['events']
    if record.get('error')=='static signal excursion Q' and event in events and event not in failures:
        witness = refined/f'event-{events.index(event):02d}'/'static-q-excursion.json'
        if witness.is_file():
            failures[event] = ref(witness)
    require(set(failures)<=set(record['pending']),'Functional failure overlaps a counted measurement')
    for event,binding in failures.items():
        work = refined/f'event-{events.index(event):02d}'
        require(checked(binding)==work/'static-q-excursion.json','Different event failure directory')
        proof = load(binding)
        original = load(measured['events'][event]['sources']['eventEnergy'])
        require(proof['selection']==ref(work/'selection.json') and load(proof['selection'])==
                dict(capture=identity['capture'],event=event,source=original['source']),
                'Functional failure belongs to another event or capture')
        require(proof['eligibleForFlow'] is False and
                any(row['outsideTolerance'] is True for row in proof['measurements'].values()),
                'Missing out-of-tolerance waveform evidence')
    return failures


def selected_pin_view(web, request):
    views = load(web['dffFullEventLoads'])
    library = load(web['plan'])['branches']['treatment']['liberty']
    cell = views['cells'][request['master']]
    require(views['candidate']==web['candidate'] and views['coordinate']==web['coordinate']
            and views['plan']==web['plan'] and views['liberty']==library
            and cell['source']==request['fullEventLoadEvidence'], 'Different selected Liberty or measured cell')
    checked(library)
    return library,cell


def partial_pin_maxima(opensta_pf, inventory, measured):
    """A measured subset gives a lower bound on the final maximum for each pin."""
    from sequential_direct import relative
    require(set(measured)<=inventory.keys() and set(opensta_pf)==set(inventory.values()),
            'Unexpected partial capacitance inventory')
    pins = {}
    for pin, selected in opensta_pf.items():
        expected = {event for event,name in inventory.items() if name==pin}
        covered = sorted(expected.intersection(measured))
        row = dict(openstaPf=selected,expected=len(expected),covered=len(covered),status='pending')
        if covered:
            maxima = [max(measured[e][side] for e in covered)*1e12
                      for side in ('directFarads','independentFarads')]
            complete = len(covered)==len(expected)
            failed = any((complete or v>selected) and relative(selected,v)>.05 for v in maxima)
            row.update(directLowerBoundPf=maxima[0],independentLowerBoundPf=maxima[1],
                       status='failed' if failed else 'verified' if complete else 'pending')
        pins[pin] = row
    return pins


def compare_selected_capacitance(web, request, projection):
    from sequential_event_metrics_v2 import compare_and_project
    library,cell = selected_pin_view(web,request)
    direct, independent = {}, {}
    descriptor = None
    for event,binding in projection['events'].items():
        pair = load(binding)
        key = pair['pointIdentity']
        require(pair['event']==event and key not in direct and descriptor in (None,pair['domain']),
                'Different event pair in capacitance projection')
        descriptor = pair['domain']
        direct[key] = load(pair['direct'])['metrics']
        independent[key] = load(pair['libcharx'])['metrics']
    expected = projection['projection']
    measured = compare_and_project(descriptor,expected['domainSha256'],direct,independent)
    require(measured==expected,'Stored capacitance projection differs from paired measurements')
    reverse = compare_and_project(descriptor,expected['domainSha256'],independent,direct)
    control = 'R' if request['asyncControl']['kind']=='reset' else 'S'
    roles = {'D':request['pins']['D'], 'C':request['pins']['CLK'], control:request['pins']['async']}
    require(set(roles.values())==set(cell['openstaPf']),'Unexpected selected input pins')
    pvt, = descriptor['pvts']
    require(pvt==dict(corner=request['conditions']['corner'],temperatureC=request['conditions']['temperatureC'],
                      vddVolts=request['conditions']['vddV'],vssVolts=request['conditions'].get('vssV',0)),
            'Selected capacitance measurement condition differs')
    result = {}
    for role,pin in roles.items():
        keys = [json.dumps([pvt,role,edge],sort_keys=True,separators=(',',':')) for edge in ('rise','fall')]
        result[pin] = dict(openstaPf=cell['openstaPf'][pin],
                           directPf=max(measured['capacitanceFarads'][k] for k in keys)*1e12,
                           independentPf=max(reverse['capacitanceFarads'][k] for k in keys)*1e12)
    return dict(liberty=library,selectedReadback=web['dffFullEventLoads'],pins=result)


def failed_energy_events(events):
    return [event for event,row in events.items() if not 0 <= row['maxRelativeDifference'] <= .05]


def compare_selected_energy(web, request, projection, *, single_event=None, expected_events=None):
    from m02_dff_full_power_view import extend
    from m02_read_selected_dff_events import table_values
    from sequential_direct import relative
    library = load(web['plan'])['branches']['treatment']['liberty']
    original = load(request['fullEventLoadEvidence'])['cells'][request['master']]
    rendered, _, _, ledger = extend(checked(original['baseLiberty']).read_text(),request,original,'direct')
    tables = table_values(checked(library).read_text(),request,paired=False)
    if single_event is not None:
        require(expected_events is None, 'Conflicting event selections')
        expected_events = [single_event]
    expected = set(ledger) if expected_events is None else set(expected_events)
    require(tables==table_values(rendered,request,paired=False) and len(ledger)==36
            and expected <= ledger.keys() and expected==set(projection['events']),
            'Selected energy tables or event inventory differ from the published cell')
    results = {}
    for event,binding in projection['events'].items():
        pair = load(binding)
        require(pair['event']==event and json.loads(pair['pointIdentity'])[0]['id']==event,
                'Energy comparison belongs to another event')
        selected = tables[ledger[event]['table']]
        values = {}
        for side in ('direct','libcharx'):
            metrics = load(pair[side])['metrics']
            require(metrics['pointIdentity']==pair['pointIdentity'],'Different energy measurement point')
            values[side] = metrics['eventEnergyJoules']
        results[event] = dict(selectedJ=selected,directJ=values['direct'],independentJ=values['libcharx'],
                              maxRelativeDifference=max(relative(selected,value) for value in values.values()))
    failed = failed_energy_events(results)
    return dict(liberty=library,events=results,withinFivePercent=len(results)-len(failed),failedEvents=failed)


def verified_energy_subset(directory, role, events, verified, identity, qualification, selected):
    """Compare a partial measured domain to the selected library without qualifying the cell."""
    pairs = {}
    for event, binding in verified.items():
        folder = directory/f'native-libcharx-{role}-event-{events.index(event):02d}'
        convergence = checked(binding)
        allowed = [folder, folder/'native-local-resolution-v1', folder/'native-local-resolution-v1/extended-tail-v1']
        require(convergence.name == 'native-convergence.json' and convergence.parent in allowed,
                'Verified energy belongs to another event directory')
        verification = read(folder/'verification.json')
        require(verification['delivery']==identity['delivery'] and verification['event']==event
                and load(verification['selection'])['capture']==identity['capture'],
                'Verified energy belongs to another acquisition')
        pair = convergence.parent/'bridge-event-pair.json'
        require(read(pair)['acquisition']==binding, 'Verified energy pair differs from convergence')
        pairs[event] = ref(pair)
    return compare_selected_energy(qualification,selected,dict(events=pairs),expected_events=verified)


def selected_domain_status(progress):
    """Classify a candidate's current event evidence independently of a batch exit."""
    rows = progress['events']
    inventory = {row['event'] for row in rows}
    require(len(rows)==len(inventory)==progress['checkedEvents']==36, 'Incomplete selected event inventory')
    measured = {row['event'] for row in rows if row['stage']=='native-compared'}
    energy = progress.get('selectedEnergyComparison',{})
    require(measured==set(energy.get('events',{})), 'Different energy and measured event inventories')
    rejected = {row['event']:row['stage'] for row in rows
                if row['stage'] in ('recovery-rejected','native-rejected')}
    failed_energy = energy.get('failedEvents',[])
    failed_pins = progress.get('selectedPinProgress',{}).get('failedPins',[])
    full = progress.get('selectedDomain')
    require((full is not None)==(inventory==measured), 'Missing or premature full selected readback')
    if full is not None:
        require(set(full['events'])==inventory, 'Full selected readback belongs to a different event set')
    if rejected or failed_energy or failed_pins or (full and not full['readback']['passed']):
        status = 'failed'
    elif full:
        status = 'passed'
    else:
        status = 'incomplete'
    return dict(status=status,expected=len(inventory),measured=len(measured),
                remaining=sorted(inventory-measured),rejectedEvents=rejected,
                failedEnergyEvents=failed_energy,failedPins=failed_pins)


def selected_event_readback(capacitance, energy):
    from sequential_direct import relative
    require(capacitance['liberty']==energy['liberty'],'Event and input-load tables belong to different libraries')
    pins = capacitance['pins']
    require(len(pins)==3 and len(energy['events'])==36,'Incomplete selected DFF readback')
    pin_errors = {pin:max(relative(row['openstaPf'],row[key]) for key in ('directPf','independentPf'))
                  for pin,row in pins.items()}
    failed_events = failed_energy_events(energy['events'])
    failed_pins = [pin for pin,error in pin_errors.items() if not error<=.05]
    return dict(liberty=energy['liberty'],passed=not (failed_pins or failed_events),
                pinRelativeDifferences=pin_errors,failedPins=failed_pins,failedEvents=failed_events)


class CellInUse(Exception):
    """Another collector holds the selected cell's recovery lock."""


def selected_measurement_target(original, target, request):
    """Bind an archived acquisition to the same measured cell in a rebuilt library."""
    from repair_resize_semantics_v1 import library_cells
    from measured_characterization_v1 import check_library_context
    template = ref(request)
    master = read(request)['master']
    require(original['coordinate']==target['coordinate'], 'Different target coordinate')
    def selected_cell(web):
        library = load(web['plan'])['branches']['treatment']['liberty']
        release = load(web['releaseReadback'])
        require(release['coordinate']==web['coordinate'] and release['liberty']==library,
                'Different library in release readback')
        cell = release['cells'].get(master)
        require(cell and cell['template']==template, 'Different selected DFF source request')
        published = load(cell['characterization'])
        require(published['accepted'] is True and published['master']==master
                and load(published['request'])==read(request), 'Different published DFF request')
        merged = checked(library).read_text()
        check_library_context(merged,checked(published['liberty']).read_text())
        return (library_cells(merged)[master],
                published['liberty']['sha256'],published['measurement'])
    require(selected_cell(original)==selected_cell(target), 'Different selected DFF body or measurements')


def run(release, coordinate, role, execute, *, wait_for_cell=True, event_index=None, target_web=None):
    directory = release/'web-selected-event-power-v1'/coordinate
    if not execute:
        return measure_selected(directory,coordinate,role,False,event_index,target_web)
    require(target_web is None, 'A target qualification supports readback only')
    lock_path = directory/f'native-libcharx-{role}-paired-domain.retry.lock'
    with lock_path.open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX if wait_for_cell else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            if wait_for_cell:
                raise
            raise CellInUse(coordinate+' '+role) from error
        if event_index is None and (directory/f'native-libcharx-{role}-paired-domain.json').is_file():
            # Another owner may have completed this cell while we waited for its lock.
            current = measure_selected(directory,coordinate,role,False,None,None)
            if current.get('selectedEventReadback',{}).get('passed') is True:
                return current
        return measure_selected(directory,coordinate,role,True,event_index,None)


def measure_selected(directory, coordinate, role, execute, event_index, target_web):
    web = directory/'candidate/web/web-qualification.json'
    delivery = directory/'selected-power-delivery.json'
    request = directory/(role+'-release')/'request.json'
    capture = published_capture(delivery,request)
    qualification = read(web)
    require(qualification['coordinate']==coordinate and read(delivery)['qualification']==ref(web)
            and read(capture)['role']==role, 'Delivery differs from selected web coordinate or cell')
    acquisition_candidate = qualification['candidate']
    if target_web is not None:
        target = read(target_web)
        selected_measurement_target(qualification,target,request)
        qualification = target
    events = sorted(e['id'] for e in power_events('rising_'+role+'_dff',0))
    selected = read(request)
    measured = load(selected['fullEventLoadEvidence'])['cells'][selected['master']]
    require(len(events)==36 and set(events)==measured['events'].keys(),'Incomplete selected event inventory')
    baseline = directory/('coarse-baselines-'+role+'.json')
    refined = directory/('selected-'+role+'-event-refinement')
    report = directory/('native-libcharx-'+role+'-paired-domain.json')
    identity = dict(delivery=ref(delivery),request=ref(request),capture=ref(capture),events=events)
    def measure_event(event_index, execute):
        require(0 <= event_index < len(events), 'Event index out of range')
        event = events[event_index]
        source = refined/f'event-{event_index:02d}'
        target = directory/f'native-libcharx-{role}-event-{event_index:02d}'
        failure = source/'static-q-excursion.json'
        if failure.is_file() and not (source/'independent-bridge-convergence.json').is_file():
            binding = load(measured['events'][event]['sources']['eventEnergy'])['source']
            evidence = static_q_excursion(source,capture,event,binding)
            return dict(candidate=qualification['candidate'],coordinate=coordinate,role=role,event=event,
                        index=event_index,status='functional-failure',receipt=evidence,eligibleForFlow=False)
        if not execute:
            require((source/'independent-bridge-convergence.json').is_file() and
                    (target/'coarse-acquisition/result.json').is_file(), 'Incomplete event acquisition')
        run_event(capture,event,source,acquire=execute)
        binding = load(measured['events'][event]['sources']['eventEnergy'])['source']
        require(read(source/'selection.json') == dict(capture=ref(capture),event=event,source=binding),
                'Refined event differs from web selection')
        try:
            single(delivery,source,target,acquire=execute,paired=True)
            convergence = ref(target/'native-convergence.json')
        except NativeIntegralRejected as error:
            from m02_native_edge_pair import replay_recovered_event
            convergence = replay_recovered_event(target,error.receipt,delivery,source,event)
            if convergence is None:
                if not execute:
                    raise
                from m02_retry_selected_event import recovery_commands, execute_recovery
                _, native, stages = recovery_commands(target,event,error.receipt,delivery,capture)
                execute_recovery(event,native,stages)
                convergence = replay_recovered_event(target,error.receipt,delivery,source,event)
                require(convergence is not None,'Recovery did not produce replayable paired measurements')
        pair_file = checked(convergence).parent/'bridge-event-pair.json'
        pair = read(pair_file)
        require(pair['event']==event and pair['acquisition']==convergence, 'Different native event pair')
        energy = compare_selected_energy(qualification,selected,dict(events={event:ref(pair_file)}),single_event=event)
        return dict(candidate=qualification['candidate'],acquisitionCandidate=acquisition_candidate,
                    qualification=ref(target_web or web),coordinate=coordinate,role=role,event=event,
                    index=event_index,receipt=ref(pair_file),energyComparison=energy,
                    status='selected-energy-verified' if energy['withinFivePercent']==1 else 'selected-energy-mismatch',
                    eligibleForFlow=False)
    if event_index is not None:
        return measure_event(event_index,execute)
    if execute:
        require(screen(request,baseline),'An archived event failed the quiet-window measurement')
        acquire_selected(delivery,request,refined,directory,report,identity)
    status = dict(candidate=qualification['candidate'],coordinate=coordinate,role=role,
                  expected=len(events),request=ref(request),status='awaiting-acquisition',
                  verified=0,rejected=0,functionalFailures=0,pending=len(events))
    if target_web is not None:
        status.update(acquisitionCandidate=acquisition_candidate,targetQualification=ref(target_web))
    has_report = report.is_file()
    if has_report:
        record = read(report)
        require(load(record['selection'])==identity,'Stored events belong to another selected cell')
        inventory = [*record['verified'], *record['rejected'], *record['pending']]
        require(sorted(inventory)==events,'Stored event groups do not partition the selected inventory')
    else:
        record = dict(state='awaiting-acquisition',verified={},rejected={},pending=events.copy())
    if not execute:
        isolated = {}
        for event in record['pending']:
            index = events.index(event)
            folder = directory/f'native-libcharx-{role}-event-{index:02d}'
            if event in record.get('timedOutEvents',{}):
                continue
            if not any((folder/child/'bridge-event-pair.json').is_file()
                       for child in ('.','native-local-resolution-v1','native-local-resolution-v1/extended-tail-v1')):
                continue
            single_row = measure_event(index,False)
            pair = load(single_row['receipt'])
            isolated[event] = pair['acquisition']
        if isolated:
            record['verified'].update(isolated)
            record['pending'] = [event for event in record['pending'] if event not in isolated]
            status['isolatedMeasurements'] = isolated
            if not record['pending'] and not record['rejected']:
                record['state'] = 'recovered-event-domain'
            elif not has_report:
                record['state'] = 'partial-event-domain'
    if has_report or record['verified']:
        if not execute and record['state'] in ('checking','acquisition-timeout') and record['rejected']:
            reconcile_recovered_events(record, delivery, refined, directory, 'native-libcharx-'+role, events)
            if record.get('recoveredFrom'):
                status['recoveredFrom'] = record['recoveredFrom']
        if not execute and record['state']=='acquisition-timeout':
            for event in list(record['pending']):
                index = events.index(event)
                folder = directory/f'native-libcharx-{role}-event-{index:02d}'
                pair = folder/'bridge-event-pair.json'
                if event not in record.get('timedOutEvents',{}) or not pair.is_file():
                    continue
                # Authenticate the completed pair against this selected cell before replacing the timeout.
                evidence = ref(folder/'native-convergence.json')
                acquisition = load(evidence)
                completed = read(pair)
                require(acquisition['fine']==ref(folder/'verification.json')
                        and completed['acquisition']==evidence and completed['direct']==acquisition['directConvergence']
                        and completed['libcharx']==ref(folder/'libcharx-bridge-convergence.json'),
                        'Recovered timeout paths differ from completed acquisition')
                replay = verified_energy_subset(directory,role,events,
                    {event:evidence},identity,qualification,selected)
                require(replay['withinFivePercent']==1,'Recovered timeout differs from selected Liberty: '+event)
                status.setdefault('completedAfterTimeout',{})[event]=dict(receipt=ref(pair),energy=replay)
                record['verified'][event]=evidence
                record['pending'].remove(event)
            if not record['pending'] and not record['rejected']:
                record['state']='recovered-event-domain'
        failures = functional_failures(record,refined,identity,measured)
        status.update(status=record['state'],verified=len(record['verified']),rejected=len(record['rejected']),
                      functionalFailures=len(failures),pending=len(record['pending'])-len(failures))
        if has_report:
            status['reportPath'] = str(report)
        if failures:
            status['functionalFailureReceipts']=failures
        if (target_web is not None or status.get('isolatedMeasurements')) and 0<len(record['verified'])<len(events):
            status['partialEventEnergyComparison'] = verified_energy_subset(
                directory,role,events,record['verified'],identity,qualification,selected)
        status['pendingEvents'] = [event for event in record['pending'] if event not in failures]
        if record['state'] in ('all-paired-events-verified','recovered-event-domain'):
            if record['state']=='recovered-event-domain':
                from m02_native_event_bridge import project_events
                pairs = {event:ref(checked(binding).parent/'bridge-event-pair.json')
                         for event,binding in record['verified'].items()}
                projection = dict(events=pairs,projection=project_events(pairs,delivery))
                if has_report:
                    projection['selection'] = record['selection']
                else:
                    projection['selectionInputs'] = identity
                status.update(status='all-paired-events-verified',replayedProjection=projection)
            else:
                require(not remaining(report),'Invalid completed projection')
                status['projection']=record['projection']
                projection = load(record['projection'])
            status['inputCapacitanceComparison']=compare_selected_capacitance(qualification,selected,projection)
            status['eventEnergyComparison']=compare_selected_energy(qualification,selected,projection)
            status['selectedEventReadback']=selected_event_readback(
                status['inputCapacitanceComparison'],status['eventEnergyComparison'])
    return status


COORDINATES = ('h7-v095','h7-v105','h9-v095','h9-v105')


def matrix(release, execute):
    cells = [(coordinate,role) for coordinate in COORDINATES for role in ('reset','set')]
    # Read all selections before dispatch. Prioritize cells without an acquisition.
    rows = {cell:run(release,*cell,False) for cell in cells}
    if execute:
        ordered = sorted(cells,key=lambda key:rows[key]['status']!='awaiting-acquisition')
        deferred = []
        for queue,wait in ((ordered,False),(deferred,True)):
            for cell in queue:
                print('Checking selected events',*cell,file=sys.stderr,flush=True)
                try:
                    rows[cell] = run(release,*cell,True,wait_for_cell=wait)
                except CellInUse:
                    deferred.append(cell)
                    print('Deferred active cell',*cell,file=sys.stderr,flush=True)
                except (OSError,ValueError,subprocess.SubprocessError) as error:
                    rows[cell] = dict(run(release,*cell,False),executionError=str(error))
    return dict(cells=[rows[cell] for cell in cells],
                selectedReadbacksPassed=sum(row.get('selectedEventReadback',{}).get('passed') is True
                                            and 'executionError' not in row for row in rows.values()),
                complete=sum(row['status']=='all-paired-events-verified' and 'executionError' not in row
                             for row in rows.values()), expected=len(cells))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('coordinate',nargs='?',choices=COORDINATES)
    parser.add_argument('role',nargs='?',choices=('reset','set'))
    parser.add_argument('--all',action='store_true',help='Inspect or advance all eight selected DFFs in sequence')
    parser.add_argument('--execute',action='store_true',help='Acquire missing events, recover measured rejections and verify the projection')
    parser.add_argument('--event-index',type=int,choices=range(36),metavar='0..35',
                        help='Replay or acquire a single selected event without writing the cell-wide summary')
    parser.add_argument('--target-qualification',type=Path,
                        help='Read archived measurements against the same DFF in a rebuilt web candidate')
    parser.add_argument('--publish-progress',action='store_true',
                        help='Refresh both DFF counts on this platform check after the selected measurement')
    args=parser.parse_args()
    if args.publish_progress and (args.all or args.target_qualification):
        parser.error('--publish-progress requires one original candidate coordinate')
    if args.target_qualification and (args.all or args.execute):
        parser.error('--target-qualification requires readback of one cell or event')
    if args.all:
        if args.coordinate or args.role or args.event_index is not None:
            parser.error('--all selects all coordinates and both roles')
        with redirect_stdout(sys.stderr):
            result = matrix(args.release.resolve(),args.execute)
        print(json.dumps(result,indent=2))
        if args.execute and min(result['complete'],result['selectedReadbacksPassed'])!=result['expected']:
            sys.exit(1)
    else:
        if not (args.coordinate and args.role):
            parser.error('Select a coordinate and role, or use --all')
        with redirect_stdout(sys.stderr):
            result = run(args.release.resolve(),args.coordinate,args.role,args.execute,event_index=args.event_index,target_web=args.target_qualification.resolve() if args.target_qualification else None)
        if args.publish_progress:
            from m02_web_event_progress import publish_coordinate
            with redirect_stdout(sys.stderr):
                result['platformEventProgress'] = publish_coordinate(args.release.resolve(),args.coordinate)
        print(json.dumps(result,indent=2))
        if args.execute and result.get('status') in ('functional-failure','selected-energy-mismatch'):
            sys.exit(1)
        if args.execute and args.event_index is None and not result.get('selectedEventReadback',{}).get('passed'):
            sys.exit(1)
