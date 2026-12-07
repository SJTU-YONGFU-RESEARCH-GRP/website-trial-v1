"""Acquire missing DFF events for an actual web release and replay existing receipts."""
import argparse
import fcntl
import subprocess
import sys
from pathlib import Path

from dff_producer import ref, require
from m02_7t_dff_catalog import read
from m02_dff_event_windows import collect
from m02_dff_pex_event import read_sources
from m02_ibex_finish_from_floorplan import checked, save
from m02_plan_dff_measurements import build, freeze_inventories, selected_normal_coverage


def acquire(release, kind, root, events, extra_inventories=(), seed_path=None):
    if seed_path is not None:
        require(seed_path.is_file(), 'specified plan does not exist')
    else:
        seed_path = release/'event-acquisition-plan.json'
    has_seed = seed_path.is_file()
    if has_seed:
        seed = read(seed_path)
        delivery = read(release/'delivery.json')
        require(seed['candidate']==delivery['candidate'] and seed['qualification']==delivery['qualification'],
                'plan belongs to a different release')
        inventories = [checked(i) for cell in seed['cells'].values() for i in cell['inventories']]
        plan = build(release, inventories)
        require(plan == seed, 'release acquisition plan no longer matches verified inputs')
    else:
        inventories = []
        plan = build(release, [])

    master, = [name for name, row in plan['cells'].items()
               if read(checked(row['template']))['asyncControl']['kind'] == kind]
    row = plan['cells'][master]
    request = checked(row['template'])
    require(checked(row['publication']) == request.parent/'published-check.json', 'wrong publication')
    identity = dict(candidate=plan['candidate'], master=master, template=row['template'], publication=row['publication'])
    binding = root/'source.json'
    if binding.exists():
        require(read(binding) == identity, 'output belongs to a different candidate or cell')
    else:
        require(set(root.iterdir()) == {root/'acquisition.lock'}, 'unbound output is not empty')
        save(binding, identity)

    additional = root/'additional-inventories.json'
    archived = [checked(item) for item in read(additional)] if additional.exists() else []
    snapshots = root/'event-inventory-snapshots'
    extra_inventories = freeze_inventories([*archived,*extra_inventories],snapshots)
    selected_inventory = []
    if row['withoutReplayEvidence']['normal']:
        coverage = selected_normal_coverage(read(request))
        if coverage:
            source = checked(read(coverage)['publication']).parent/'request.json'
            inventory = root/'published-normal-inventory.json'
            collect(source,[coverage],inventory)
            selected_inventory = freeze_inventories([inventory], snapshots)
    if extra_inventories or selected_inventory:
        inventories.extend(selected_inventory)
        inventories = list(dict.fromkeys([*inventories,*extra_inventories]))
        plan = build(release,inventories)
        if extra_inventories:
            save(additional,[ref(path) for path in extra_inventories])
    normal = root/'normal/coverage.json'
    control = root/'control/coverage.json'
    local = root/'bridge-inventory.json'
    def replay():
        coverages = [p for p in (normal, control) if p.exists() and
                     (read(p).get('results') or read(p).get('measured'))]
        if coverages:
            collect(request, coverages, local)
        return build(release, freeze_inventories(inventories + ([local] if local.exists() else []),snapshots))

    current = replay() if any(p.exists() for p in (normal, control, local)) else plan
    row = current['cells'][master]
    missing = row['withoutReplayEvidence']
    needed = set(missing['normal'] + missing['control'])
    wanted = set(events) if events else needed
    require(wanted <= needed.union(row['replayed']) and len(events) == len(set(events)), 'unknown or duplicate event')
    pending = wanted & needed
    journal = dict(source=identity, requested=sorted(wanted), reused=sorted(wanted - needed), stages=[])
    attempts = root/'attempts'
    attempts.mkdir(exist_ok=True)
    n = max((int(p.stem) for p in attempts.glob('*.json') if p.stem.isdecimal()), default=0) + 1
    status = attempts/f'{n}.json'
    journal['attempt'] = n
    save(status,journal)
    scripts = Path(__file__).resolve().parent
    try:
        for group, worker in [('normal','m02_verify_dff_pex_events.py'),('control','m02_dff_control_campaign.py')]:
            selected = sorted(pending.intersection(missing[group]))
            if not selected:
                continue
            if group == 'normal':
                first = 0 if kind == 'set' else 16
                index = {read_sources(i)[0]['event']['id']:i for i in range(first,first+16)}
                args = [str(normal)] + [v for event in selected for v in ('--acquire-index', str(index[event]))]
            else:
                args = [str(control.parent),'--measure'] + [v for event in selected for v in ('--only-event',event)]
            stage = dict(group=group, events=selected, status='running', log=str(attempts/f'{n}-{group}.log'))
            journal['stages'].append(stage)
            save(status, journal)
            with Path(stage['log']).open('a') as log:
                result = subprocess.run([sys.executable,str(scripts/worker),str(request.parent),*args],
                                        stdout=log, stderr=subprocess.STDOUT)
            stage.update(exitCode=result.returncode,status='passed' if result.returncode == 0 else 'failed')
            save(status, journal)
    finally:
        updated = replay() if journal['stages'] else current
        snapshot = attempts/f'{n}-plan.json'
        save(snapshot,updated)
        save(root/'event-acquisition-plan.json',updated)
        journal['plan'] = ref(snapshot)
        journal['unresolved'] = sorted(wanted.difference(updated['cells'][master]['replayed']))
        save(status,journal)
        save(root/'run.json',journal)
    require(all(stage['status'] == 'passed' for stage in journal['stages']) and not journal['unresolved'],
            'requested acquisition incomplete; inspect run.json and stage logs')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('kind',choices=('reset','set'))
    parser.add_argument('output',type=Path)
    parser.add_argument('--event',action='append',default=[],help='Select a legal event; default is all missing events')
    parser.add_argument('--inventory',action='append',default=[],type=Path,help='Additional verified event inventory')
    parser.add_argument('--plan',type=Path,help='Use a refreshed event plan for this exact release')
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True,exist_ok=True)
    with (root/'acquisition.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        acquire(args.release.resolve(),args.kind,root,args.event,[p.resolve() for p in args.inventory], args.plan)
