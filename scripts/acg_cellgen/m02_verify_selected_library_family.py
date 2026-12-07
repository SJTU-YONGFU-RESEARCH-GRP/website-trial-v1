"""Recheck the four selected libraries with fresh OpenSTA power measurements."""
import argparse
import fcntl
from pathlib import Path
from os import replace
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import load, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_screen_dff_event_baselines import published_capture
from m02_selected_dff_quiet_views import compare_selected_backend_power
from m02_submit_library_coordinates import COORDINATES


def verify_coordinate(coordinate, delivery):
    binding = ref(delivery)
    published = load(binding)
    candidate = load(published['delivery'])
    web = load(published['qualification'])
    backend = load(published['backend'])
    coverage = load(published['eventCoverage'])
    require(web['coordinate'] == coverage['coordinate'] == coordinate
            and backend['candidate'] == candidate['candidate'] == coverage['candidate'] == web['candidate']
            and backend['qualification'] == candidate['qualification'] == published['qualification'],
            'Candidate or coordinate differs: '+coordinate)

    with TemporaryDirectory() as tmp:
        observed = compare_selected_backend_power(web,load(backend['inputs']),Path(tmp))
        require(all(observed[key] == coverage[key] for key in ('selected','effective','coordinate','candidate'))
                and observed['cells'].keys() == coverage['cells'].keys(), 'Different selected or effective library')
        for master, measured in observed['cells'].items():
            archived = dict(coverage['cells'][master])
            expected = archived.pop('selectedOpensta')
            readings = measured.pop('selectedOpensta')
            require(measured == archived and len(readings) == len(expected) == 10
                    and measured['selected']['matched'] == measured['effective']['matched'] == 36,
                    'Different event coverage or number of power checks for '+master)
            for new, old in zip(readings,expected):
                new_log, old_log = checked(new['log']), checked(old['log'])
                require(old_log.parent == checked(published['eventCoverage']).parent/'selected-power-sta'/master
                        and new_log.name == old_log.name
                        and {k:v for k,v in new.items() if k!='log'} == {k:v for k,v in old.items() if k!='log'},
                        'OpenSTA power check differs for '+master)
            published_capture(delivery,checked(measured['measurement']))

    checked(binding)
    return dict(delivery=binding,candidate=web['candidate'],qualification=published['qualification'],
                verifiedEventsPerCell={name:row['effective']['matched'] for name,row in observed['cells'].items()},
                openstaChecks=sum(len(row['selectedOpensta']) for row in coverage['cells'].values()),
                formalPasses=sum(check['status']=='pass' for check in web['checks']),formalTotal=len(web['checks']))


def delivered_selection(release, delivery):
    receipt = ref(delivery.resolve())
    record = load(receipt)
    web = load(record['qualification'])
    backend = load(record['ibexPulseReadback'])
    inputs = load(backend['inputs'])
    directory = delivery.resolve().parent
    coordinate = web['coordinate']
    require(record['binding']==ref(directory/'bound-catalog.json')
            and record['library']==ref(directory/'library/receipt.json')
            and record['archive']==ref(directory/'library/merged-release-check.json')
            and checked(record['qualification']).parent.parent==directory
            and checked(backend['inputs'])==directory/'ibex/inputs.json'
            and coordinate in COORDINATES
            and backend['coordinate']==coordinate and backend['candidate']==web['candidate']==record['candidate']
            and inputs['coordinate']==coordinate and inputs['receipt']==record['library']==web['library']
            and backend['liberty']==inputs['views']['liberty'] and record['checks']==web['checks']
            and len(web['checks'])==8
            and all(check['status']!='mismatch' for check in web['checks']),
            'Inconsistent delivered coordinate')
    selected = load(web['releaseReadback'])
    requests = [load(cell['template']) for cell in selected['cells'].values()]
    for evidence, key, name in (
            ('clockStateEvidence','ibexClockReadback','web-clock-state-readback.json'),
            ('releaseStateEvidence','ibexReleaseStateReadback','web-release-state-readback.json')):
        if not any(evidence in req for req in requests):
            continue
        binding = record.get(key)
        require(binding and checked(binding)==directory/'ibex'/name,'Missing selected Ibex timing readback: '+key)
        timing = load(binding)
        if key=='ibexClockReadback':
            source, liberty = timing['inputs'], timing['backendLiberty']
        else:
            source, liberty = timing['backend']['inputs'], timing['backend']['liberty']
        require(timing['qualification']==record['qualification'] and timing['candidate']==web['candidate']
                and source==backend['inputs'] and liberty==inputs['views']['liberty'],
                'Ibex timing readback belongs to different delivered inputs: '+key)
    def relative(binding):
        return dict(path=str(checked(binding).relative_to(release)),sha256=binding['sha256'])
    return coordinate, dict(relative(record['qualification']),candidate=web['candidate'],
                                 backendInputs=relative(backend['inputs']),delivery=relative(receipt))


def verify_current_family(root, manifest, deliveries=()):
    release = root.parent
    snapshot = ref(manifest)
    selection = load(snapshot)
    require(set(selection) == set(COORDINATES), 'Expected the complete coordinate selection')
    overrides = set()
    for delivery in deliveries:
        coordinate, entry = delivered_selection(release, delivery)
        require(coordinate not in overrides,'Duplicate delivered coordinate: '+coordinate)
        require(may_select_delivery(release,coordinate,selection[coordinate],entry),
                'Ibex delivery was already superseded: '+coordinate)
        selection[coordinate] = entry
        overrides.add(coordinate)
    rows = {}
    for coordinate in COORDINATES:
        entry = selection[coordinate]
        def resolve(binding):
            return checked(dict(path=str(release/binding['path']), sha256=binding['sha256']))
        if 'delivery' in entry:
            require(delivered_selection(release,resolve(entry['delivery']))==(coordinate,entry),
                    'Selection differs from its Ibex delivery: '+coordinate)
        qualification = ref(resolve(entry))
        inputs = ref(resolve(entry['backendInputs']))
        web = load(qualification)
        require(web['coordinate'] == coordinate and web['candidate'] == entry['candidate'],
                'Candidate or coordinate differs: '+coordinate)
        with TemporaryDirectory() as tmp:
            observed = compare_selected_backend_power(web,load(inputs),Path(tmp))
            for master, cell in observed['cells'].items():
                checks = cell['selectedOpensta']
                require(cell['selected']['matched'] == cell['effective']['matched'] == 36 and len(checks) == 10,
                        'Incomplete selected power coverage: '+master)
                for sample in checks:
                    checked(sample['log'])
                    del sample['log']
        rows[coordinate] = dict(qualification=qualification,inputs=inputs,**observed)
    for row in rows.values():
        for key in ('qualification','inputs','selected','effective'):
            checked(row[key])
    checked(snapshot)
    published = release/'delivered-web-qualifications.json'
    delivered = bool(overrides) or manifest==published
    name = 'delivered-library-family-readback.json' if delivered else 'current-selected-library-family-readback.json'
    with TemporaryDirectory(dir=release) as tmp:
        tmp = Path(tmp)
        if overrides:
            staged = tmp/published.name
            save(staged,selection)
            snapshot = dict(ref(staged),path=str(published))
        save(tmp/name,dict(selection=snapshot,coordinates=rows))
        replace(tmp/name,root/name)
        if overrides:
            replace(staged,published)


def qualification_lineage(release, qualification, coordinate):
    """Identify parents from the catalogs that built the actual web-selected libraries."""
    lineage = []
    while True:
        web_file = checked(qualification)
        web_file.relative_to(release)
        require(qualification not in lineage,'Cycle in delivered candidate history')
        web = load(qualification)
        require(web['coordinate']==coordinate,'Different coordinate in delivered candidate history')
        lineage.append(qualification)
        directory = web_file.parent.parent
        catalog = directory/'bound-catalog.json'
        if not catalog.is_file():
            return lineage
        binding = load(ref(catalog))
        library = load(web['library'])
        require(web['library']==ref(directory/'library/receipt.json')
                and binding['coordinate']==library['coordinate']==coordinate
                and all(binding[k]==library[k] for k in ('catalog','recipe')),
                'Candidate library differs from its bound parent catalog')
        qualification = binding['qualification']


def may_select_delivery(release, coordinate, current, entry):
    def qualification(row):
        return dict(path=str(release/row['path']),sha256=row['sha256'])
    before, after = qualification(current), qualification(entry)
    if before==after and 'delivery' in current:
        require(current==entry,'Selected candidate already has different delivered inputs')
    if before!=after and before not in qualification_lineage(release,after,coordinate):
        if after in qualification_lineage(release,before,coordinate):
            return False
        raise ValueError('Ibex delivery belongs to a different candidate lineage: '+coordinate)
    return True


def register_ibex_delivery(release, delivery):
    root = release/'web-selected-event-power-v1'
    with (root/'family-readback.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        coordinate, entry = delivered_selection(release,delivery)
        manifest = release/'delivered-web-qualifications.json'
        if not manifest.exists():
            manifest = release/'selected-web-qualifications.json'
        current = load(ref(manifest))[coordinate]
        if not may_select_delivery(release,coordinate,current,entry):
            return 'already superseded'
        verify_current_family(root,manifest,[delivery])
        return 'verified'


def verify_family(root, archived=False, deliveries=()):
    destination = root/'selected-library-family-readback.json'
    with (root/'family-readback.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        manifest = root.parent/'selected-web-qualifications.json'
        published = root.parent/'delivered-web-qualifications.json'
        if not archived and published.exists():
            manifest = published
        if deliveries or (manifest.exists() and not archived):
            return verify_current_family(root, manifest, deliveries)
        rows = {}
        for coordinate in COORDINATES:
            rows[coordinate] = verify_coordinate(coordinate,root/coordinate/'selected-power-delivery.json')
            print(coordinate, rows[coordinate]['openstaChecks'], 'power checks passed', flush=True)
        for row in rows.values():
            checked(row['delivery'])
        save(destination,rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('family_directory',type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--register',type=Path,metavar='IBEX_RECEIPT',help='Resume automatic candidate registration from a completed Ibex delivery')
    mode.add_argument('--delivery',nargs='+',type=Path,help='Verify these Ibex delivery receipts together with the remaining selected coordinates, and publish the resulting four-coordinate manifest')
    mode.add_argument('--archived',action='store_true',help='Replay the original power-delivery snapshots')
    args = parser.parse_args()
    if args.register:
        print(register_ibex_delivery(args.family_directory.resolve().parent,args.register.resolve()))
    else:
        verify_family(args.family_directory.resolve(),args.archived,args.delivery or ())
