"""Publish both measured DFFs and submit their joint M02 web candidate."""
import argparse
import fcntl
from pathlib import Path
import subprocess
import sys

from m02_7t_dff_catalog import load, read, ref
from m02_advance_dff_candidate import advance, verified_change
from m02_dff_full_load_producer import inputs
from m02_ibex_finish_from_floorplan import checked, save


def acquisition_proof(previous, acquisition):
    delivery = read(previous/'delivery.json')
    receipt = read(acquisition/'verification.json')
    pair = load(delivery['inputs'])['pair']
    if (receipt['candidate'] != delivery['candidate'] or receipt['qualification'] != delivery['qualification']
            or set(receipt['power']) != set(pair)):
        raise ValueError('Acquisition differs from the selected DFF pair')
    proof = checked(receipt['loads'])
    plan = checked(receipt['plan'])
    if (proof != acquisition/'loads/verification.json' or plan != acquisition/'paired-plan.json'
            or read(proof)['plan'] != receipt['plan']):
        raise ValueError('Acquisition has different paired load evidence')
    loads = read(proof)['cells']
    for master, binding in receipt['power'].items():
        directory = acquisition/'power'/master
        record = load(binding)
        if (checked(binding) != directory/'verification.json' or record['master'] != master
                or record['source'] != receipt['loads'] or set(record['views']) != {'direct','independent'}):
            raise ValueError('Power evidence belongs to a different measurement')
        for side, view in record['views'].items():
            if (view['eventCount'] != 36 or len(view['events']) != 36
                    or set(view['events']) != set(loads[master]['events'])
                    or checked(view['liberty']) != directory/side/'candidate.lib'):
                raise ValueError('Incomplete event inventory or different power Liberty')
    return proof


def verify_acquired_cell(request, measured):
    """Allow an unchanged companion when all 36 raw event and pin measurements replay."""
    source=load(request['fullEventLoadEvidence'])['cells'][request['master']]
    if source==measured:
        return
    published_path=checked(measured['publication'])
    published=read(published_path)
    template=published_path.parent/'request.json'
    if (ref(template)['sha256']!=load(published['characterization'])['request']['sha256'] or read(template)!=request
            or published['liberty']!=measured['baseLiberty'] or not published.get('pairedEventPower')
            or len(measured['events'])!=36 or source['events']!=measured['events']
            or any(source['views'][side]['pins']!=measured['views'][side]['pins']
                   for side in ('direct','independent'))):
        raise ValueError('Previously published DFF events or pin loads differ: '+request['master'])


def selections(previous, proof):
    delivery = read(previous/'delivery.json')
    source = load(delivery['inputs'])
    qualification = load(delivery['qualification'])
    catalog = checked(source['catalog']).parent
    cells = read(catalog/'experimental-catalog.json')['cells']
    scale = {'v095': '0.95', 'v105': '1.05'}[source['coordinate'].split('-')[1]]
    measured = read(proof)
    plan = load(measured['plan'])
    if (plan['qualification'] != delivery['qualification'] or
            measured['candidate'] != qualification['candidate'] or
            measured['coordinate'] != source['coordinate'] or
            set(measured['cells']) != set(source['pair'])):
        raise ValueError('Full event evidence must cover both DFFs of the selected web candidate')
    selected = {}
    for master, row in source['pair'].items():
        request = load(row['template'])
        role = request['function']
        cell, = [c for c in cells if c['master'] == master and c['function'] == role]
        if load(cell['config'])['charRuntime']['coordinateTemplates'][scale] != row['template']:
            raise ValueError('Catalog does not select '+master)
        if 'fullEventLoadEvidence' in request:
            publication=load(row['publication'])
            if not publication.get('pairedEventPower'):
                raise ValueError('Existing full-load publication lacks paired power: '+master)
            verify_acquired_cell(request, measured['cells'][master])
        else:
            request['fullEventLoadEvidence'] = ref(proof)
            inputs(request)
        selected[role] = (cell['id'], request)
    if set(selected) != {'DFF_RESET', 'DFF_SET'}:
        raise ValueError('Expected exactly one reset and one set DFF')
    return catalog, scale, selected


def reuse_sources(paths, selected):
    reusable = {}
    for target in paths:
        actual = verified_change(target)
        role = actual['function']
        if role not in selected or role in reusable:
            raise ValueError('Unexpected or duplicate previously published DFF')
        expected = selected[role][1]
        source_field = 'fullEventLoadEvidence'
        if ({k:v for k,v in actual.items() if k != source_field} !=
                {k:v for k,v in expected.items() if k != source_field}):
            raise ValueError('Previously published DFF uses a different source request')
        old_plan, _, old_cell, _ = inputs(actual)
        plan, _, cell, _ = inputs(expected)
        if (old_plan['qualification'] != plan['qualification'] or old_cell != cell
                or not read(target/'published-check.json').get('pairedEventPower')):
            raise ValueError('Previously published events differ from the selected candidate')
        reusable[role] = target
    return reusable


def verify_event_view(master, side, attachment, comparison, power):
    view = power['views'][side]
    digest = ref(checked(attachment))['sha256']
    energies = {event: row['joules'] for event, row in view['events'].items()}
    if (digest != ref(checked(view['liberty']))['sha256'] or digest != comparison['views'][side]['sha256']
            or len(energies)!=36 or energies!=comparison['pathRecords'][side]
            or power['relativeEnergyDifferences']!=comparison['relativeDifferences']):
        raise ValueError('Published event view differs from acquisition: '+master+' '+side)


def verify_published_events(publications, acquisition, proof):
    measured = read(proof)
    cells = {}
    for role, folder in publications.items():
        binding = ref(folder/'published-check.json')
        report = load(binding)
        request = ref(folder/'request.json')
        template = load(request)
        master = template['master']
        attachments = report['pairedEventPower']
        comparison = load(attachments['comparison'])
        power = load(acquisition['power'][master])
        loads = template['fullEventLoadEvidence']
        verify_acquired_cell(template,measured['cells'][master])
        if (template['function']!=role or comparison['master']!=master or comparison['requestSha256']!=request['sha256']
                or comparison['loadEvidenceSha256']!=loads['sha256']
                or comparison['selectedLibertySha256']!=ref(checked(report['liberty']))['sha256']
                or power['master']!=master or power['source']!=ref(proof)):
            raise ValueError('Publication does not bind the selected DFF and its acquisition')
        for side in ('direct','independent'):
            verify_event_view(master,side,attachments[side],comparison,power)
        cells[master] = dict(publication=binding,request=request,comparison=attachments['comparison'],
                             maximumRelativeEnergyDifference=max(comparison['relativeDifferences'].values()))
    if set(publications)!={'DFF_RESET','DFF_SET'} or set(cells)!=set(acquisition['power']):
        raise ValueError('Incomplete DFF publication pair')
    return dict(candidate=acquisition['candidate'],loads=ref(proof),cells=cells)


def confirm_backend(delivery, backend, proof, acquisition=None):
    selected = load(delivery)
    web = load(selected['qualification'])
    inputs = load(backend['inputs'])
    power = inputs['dffEventPower']
    measured = read(proof)
    if (backend['qualification'] != selected['qualification'] or backend['candidate'] != selected['candidate']
            or inputs['receipt'] != web['library'] or backend['liberty'] != inputs['views']['liberty']
            or power['output'] != backend['liberty'] or set(power['cells']) != set(measured['cells'])):
        raise ValueError('Final Ibex inputs differ from the selected DFF candidate')
    library = checked(backend['liberty'])
    if any(inputs['resolved'][key] != [str(library)] for key in ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES')):
        raise ValueError('Ibex library settings differ from the checked power library')
    export = load(web['library'])['preparation']['assembly']['manifest']
    cells = {cell['masterName']:cell for cell in load(export)['selection']['cells']}
    rows = {}
    for master, row in power['cells'].items():
        cell = cells[master]
        evidence = cell['evidence']
        request = load(load(evidence['characterization'])['request'])
        verify_acquired_cell(request,measured['cells'][master])
        if (row['workflow'] != cell['workflowId'] or row['comparison'] != evidence['pathComparison']
                or row['events'] != 36 or len(row['opensta']) != 10):
            raise ValueError('Final Ibex DFF differs from measured events: '+master)
        comparison = load(row['comparison'])
        for side, attachment in [('direct','directLiberty'),('independent','independentLiberty')]:
            if (row[side] != evidence[attachment] or ref(checked(row[side]))['sha256'] != comparison['views'][side]['sha256']
                    or set(comparison['pathRecords'][side]) != set(measured['cells'][master]['events'])):
                raise ValueError('Final Ibex event attachment differs: '+master)
            if acquisition:
                verify_event_view(master,side,row[side],comparison,load(acquisition['power'][master]))
        rows[master] = dict(workflow=row['workflow'],comparison=row['comparison'],events=row['events'],powerChecks=len(row['opensta']))
    return dict(delivery=delivery,qualification=selected['qualification'],loads=ref(proof),inputs=backend['inputs'],
                liberty=backend['liberty'],cells=rows)


def finish_backend(directory, proof, acquisition):
    from m02_candidate_clock_widths import prepare_ibex
    candidate = directory/'candidate'
    delivery = ref(candidate/'delivery.json')
    prepared = prepare_ibex(candidate,candidate/'ibex-preparation')
    report = confirm_backend(delivery,load(prepared),proof,acquisition)
    save(directory/'ibex-event-power.json',report)
    return delivery


def release(previous, proof, directory, fixtures, reuse=(), *, complete_leakage=False):
    acquisition = read(proof/'verification.json') if proof.is_dir() else None
    if proof.is_dir():
        proof = acquisition_proof(previous, proof)
    catalog, scale, selected = selections(previous, proof)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory/'publish.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        publications = reuse_sources(reuse, selected)
        for role, (cell_id, request) in selected.items():
            if role in publications:
                continue
            if request['fullEventLoadEvidence']!=ref(proof):
                prior=load(read(previous/'delivery.json')['inputs'])['pair'][request['master']]
                target=checked(prior['publication']).parent
                if verified_change(target)!=request:
                    raise ValueError('Previously published companion differs: '+role)
                publications[role]=target
                continue
            target = directory/role.lower()
            if not (target/'published-check.json').is_file():
                subprocess.run([sys.executable, str(Path(__file__).with_name('m02_publish_dff_release.py')),
                                str(target), '--catalog', str(catalog), '--cell', cell_id, '--scale', scale,
                                '--full-event-loads', str(proof), '--paired-event-power'], check=True)
            published = read(target/'published-check.json')
            if verified_change(target) != request or not published.get('pairedEventPower'):
                raise ValueError('Publication differs from the requested paired measurements')
            publications[role] = target
        if acquisition:
            save(directory/'published-event-readback.json',verify_published_events(publications,acquisition,proof))
        advance(previous, publications['DFF_RESET'], directory/'candidate', fixtures, second=publications['DFF_SET'])
        delivery = finish_backend(directory,proof,acquisition)
        if complete_leakage:
            quiet = directory/'quiet'
            subprocess.run([sys.executable, str(Path(__file__).with_name('m02_selected_dff_quiet_views.py')),
                            str(directory/'candidate'), str(quiet/'quiet-states.json'), str(quiet/'views'),
                            '--acquire', '--publish', str(fixtures)], check=True)
            delivery = ref(quiet/'views/candidate/delivery.json')
        return delivery


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('previous', 'proof', 'directory', 'fixtures'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--reuse-publication', type=Path, action='append', default=[],
                        help='Reuse a checked publication of the same 36 events for the selected candidate')
    parser.add_argument('--after-acquisition', action='store_true',
                        help='Wait for an existing acquisition directory to finish before checking and publishing it')
    parser.add_argument('--complete-leakage', action='store_true',
                        help='Measure both selected DFFs in twelve quiet states and publish their joint Ibex input')
    args = parser.parse_args()
    if args.after_acquisition:
        if not (args.proof/'pair.lock').is_file():
            parser.error('--after-acquisition requires an existing acquisition directory')
        with (args.proof/'pair.lock').open('r') as lock:
            fcntl.flock(lock,fcntl.LOCK_SH)
            acquisition_proof(args.previous.resolve(), args.proof.resolve())
    release(args.previous.resolve(), args.proof.resolve(), args.directory.resolve(), args.fixtures.resolve(),
            [path.resolve() for path in args.reuse_publication], complete_leakage=args.complete_leakage)
