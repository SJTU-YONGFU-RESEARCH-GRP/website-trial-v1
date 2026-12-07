"""Check archived DFF event waveforms before launching fine-step simulations."""
import argparse
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_event_windows import verified_entry
from m02_ibex_finish_from_floorplan import checked, save
from sequential_bridge_contract import power_events
from sequential_direct_events_v2 import quiet_baselines
from sequential_latch_capacitance_v1 import trace


def screen(request_file, output):
    request_ref = ref(request_file)
    selected = load(request_ref)
    report_request = request_ref
    if output.exists():
        archived = read(output)['request']
        require(archived['sha256'] == request_ref['sha256'] and load(archived) == selected,
                'Output belongs to another DFF request')
        # A web release can republish the identical request at another path.
        report_request = archived
    source = selected['fullEventLoadEvidence']
    measured = load(source)['cells'][selected['master']]
    control = selected['asyncControl']['kind']
    events = power_events('rising_'+control+'_dff', 0)
    require(set(measured['events']) == {event['id'] for event in events} and len(events) == 36,
            'Incomplete measured event domain')
    policy = dict(quietCurrentAbsoluteToleranceAmps=1e-12, quietCurrentRelativeTolerance=.05)
    rows = {}
    for event in events:
        key = event['id']
        window = load(measured['events'][key]['sources']['eventEnergy'])
        original = checked(window['request'])
        spec = read(original)
        for field in ('master','pins','asyncControl','conditions','gds','extractedNetlist',
                      'extractionEvidence','models','modelEntry','ngspice','spinit'):
            require(spec[field] == selected[field], 'Event belongs to another measurement: '+field)
        pair = load(window['source'])
        require(pair['event'] == event and set(pair['results']) == {'direct','independent'},
                'Event identity or waveform pair differs')
        entry, contract = verified_entry(original, checked(window['source']).parent, pair)
        outcomes = {}
        for side, run in pair['results'].items():
            names, samples = trace(run['waveform'])
            columns = dict(zip(names, zip(*samples)))
            if side == 'independent':
                role = contract['control']['role'].lower()
                for pin, node in [('c','nc'), ('d','nd'), ('q','q'), (role,'nctrl')]:
                    columns['v(sd_'+pin+')'] = columns['v('+node+')']
                columns['i(vin_'+role+')'] = columns['i(vin_ctrl)']
            try:
                quiet_baselines(columns, contract, entry, entry['plan'], policy)
            except ValueError as exc:
                outcomes[side] = dict(waveform=run['waveform'], accepted=False, reason=str(exc))
            else:
                outcomes[side] = dict(waveform=run['waveform'], accepted=True)
        rows[key] = dict(source=window['source'], paths=outcomes)
    passed = sum(all(side['accepted'] for side in row['paths'].values()) for row in rows.values())
    output.parent.mkdir(parents=True, exist_ok=True)
    checked(request_ref)
    if report_request != request_ref:
        checked(report_request)
    save(output, dict(request=report_request, measurements=source, policy=policy,
                      checkedEvents=len(rows), passedBoth=passed, events=rows))
    return passed == len(rows)


def checked_screen_event(request, report, event):
    """Reuse one screened entry. Refinement remeasures both complete waveforms."""
    baseline = read(report)
    selected = read(request)
    require(load(baseline['request']) == selected and baseline['measurements'] == selected['fullEventLoadEvidence'],
            'Quiet-window report belongs to another selected cell')
    cell = load(baseline['measurements'])['cells'][selected['master']]
    source = load(cell['events'][event]['sources']['eventEnergy'])['source']
    row = baseline['events'][event]
    pair = load(source)
    require(row['source'] == source and pair['event']['id'] == event and set(row['paths']) == {'direct','independent'},
            'Quiet-window entry belongs to another event')
    for side, result in row['paths'].items():
        require(result['accepted'] is True and result['waveform'] == pair['results'][side]['waveform'],
                'Selected event lacks its accepted coarse waveform')
        checked(result['waveform'])


def published_capture(delivery_file, request_file):
    """Find the clock acquisition registered for this exact selected cell and backend."""
    released = read(delivery_file)
    delivery = load(released['delivery'])
    web = load(released['qualification'])
    marker = load(released['clockReplay'])
    pair = load(marker['pair'])
    require(delivery['qualification'] == released['qualification'] and delivery['candidate'] == web['candidate']
            and marker['delivery'] == pair['delivery'] == released['delivery']
            and marker['widths'] == released['backend'], 'Clock replay belongs to another delivery')
    request = read(request_file)
    role = {'DFF_RESET':'reset','DFF_SET':'set'}[request['function']]
    source = pair['cells'][role]['clock']
    capture = load(source)
    cells = load(web['releaseReadback'])
    readback = load(pair['cells'][role]['ibex'])
    require(capture['role'] == role and capture['delivery'] == released['delivery']
            and capture['qualification'] == released['qualification'] and capture['selectedLiberty'] == cells['liberty']
            and cells['cells'][request['master']]['template'] == capture['template']
            and load(capture['template']) == request and readback['verification'] == source
            and readback['widths'] == released['backend'], 'Different selected cell or Ibex measurement')
    return checked(source)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('output',type=Path)
    refinement = parser.add_mutually_exclusive_group()
    refinement.add_argument('--refine',type=Path,nargs=2,metavar=('CLOCK_CAPTURE','DIRECTORY'),
                        help='Continue to the full fine-step run if every coarse event passes')
    refinement.add_argument('--refine-published',type=Path,nargs=2,metavar=('DELIVERY','DIRECTORY'),
                            help='Read the selected cell and its clock capture from a verified web and Ibex delivery')
    parser.add_argument('--native-steps',type=Path,metavar='DIRECTORY',
                        help='With --refine-published, also acquire and verify LibCharX at both steps for every event')
    parser.add_argument('--archived-charge', type=Path, metavar='REPORT',
                        help='Check five original signed-current integrals per event before optional acquisition')
    parser.add_argument('--event', metavar='EVENT_ID',
                        help='Refine just this published event in its normal resumable domain directory')
    args = parser.parse_args()
    if args.event and not args.refine_published:
        parser.error('--event requires --refine-published')

    if args.archived_charge and args.archived_charge.resolve() in (args.output.resolve(),args.request.resolve()):
        parser.error('Charge report requires a separate output path')
    if args.native_steps and not args.refine_published:
        parser.error('--native-steps requires --refine-published and its selected web delivery')
    if args.refine_published:
        delivery, directory = (path.resolve() for path in args.refine_published)
        capture = published_capture(delivery,args.request.resolve())
        if args.event:
            role = read(capture)['role']
            events = sorted(item['id'] for item in power_events('rising_'+role+'_dff', 0))
            if args.event not in events:
                parser.error('Event is outside the selected cell domain')
            leaf = f'event-{events.index(args.event):02d}'
    if args.refine:
        capture, directory = (path.resolve() for path in args.refine)
        if load(read(capture)['template']) != read(args.request):
            parser.error('Clock capture and requested cell measurement differ')
    if args.event and args.output.is_file() and not args.archived_charge:
        checked_screen_event(args.request.resolve(), args.output.resolve(), args.event)
    elif not screen(args.request.resolve(), args.output.resolve()):
        parser.exit(1,'Some coarse waveforms fail the quiet-window check. See the event report.\n')
    if args.archived_charge:
        from m02_archived_charge_screen import screen as charge_screen
        charge_screen(args.output.resolve(), args.archived_charge.resolve())
    if args.event:
        from m02_mixed_event_refinement import run_event
        run_event(capture, args.event, directory/leaf)
        if args.native_steps:
            from m02_native_dff_event import single
            single(delivery, directory/leaf, args.native_steps.resolve()/f'native-libcharx-{role}-{leaf}',
                   acquire=True, paired=True)
        parser.exit()
    if args.native_steps:
        from m02_native_dff_event import domain
        if not domain(delivery,args.request.resolve(),directory,args.native_steps.resolve(),acquire=True,paired=True,collect_refinements=True):
            parser.exit(2,'Independent paired measurements are incomplete. See the domain summary.\n')
    elif args.refine or args.refine_published:
        from m02_mixed_event_refinement import run_domain
        run_domain(capture, directory)
