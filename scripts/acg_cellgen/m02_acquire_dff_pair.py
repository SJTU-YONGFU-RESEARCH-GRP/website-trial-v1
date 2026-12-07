"""Acquire missing events for the web-selected DFF pair and export verified load and power views."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import fcntl
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import read, ref
from m02_acquire_candidate_events import acquire
from m02_dff_complete_event_view import export_verified
from m02_dff_full_power_view import build as power_views
from m02_ibex_finish_from_floorplan import checked, save
from m02_plan_dff_measurements import build, campaign_inventories, freeze_inventories, prior_inventories, selected_campaign_inventories


def complete_cell(release, output, seed, plan, master):
    cell = plan['cells'][master]
    if len(cell['replayed']) == 36:
        return [checked(binding) for binding in cell['inventories']]
    kind = read(checked(cell['template']))['asyncControl']['kind']
    directory = output/kind
    directory.mkdir(exist_ok=True)
    with (directory/'acquisition.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        acquire(release, kind, directory, [], seed_path=seed)
        journal = read(directory/'run.json')
        finished = read(checked(journal['plan']))
        require(not journal['unresolved'] and finished['qualification'] == plan['qualification']
                and len(finished['cells'][master]['replayed']) == 36, 'Incomplete selected DFF')
        return [checked(binding) for binding in finished['cells'][master]['inventories']]


def run(release, output, priors, inspect_only=False, campaigns=(), acquisition=None, cell_workers=2):
    if acquisition is not None:
        require(inspect_only and not priors and not campaigns and not output.is_relative_to(acquisition)
                and not acquisition.is_relative_to(output), 'A pair snapshot requires a separate inspection output')
    output.mkdir(parents=True, exist_ok=True)
    with (output/'pair.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        delivery = read(release/'delivery.json')
        if acquisition is not None:
            source = acquisition/'source-plan.json'
            previous = read(source)
            require(previous['candidate'] == delivery['candidate'] and previous['qualification'] == delivery['qualification'],
                    'Acquisition belongs to a different selected candidate')
            binding = output/'acquisition-source.json'
            if binding.exists():
                require(read(binding) == ref(source), 'Snapshot belongs to another acquisition')
            else:
                save(binding, ref(source))
            priors = [source]
            allowed = [acquisition/role/group/'coverage.json' for role in ('reset','set') for group in ('normal','control')]
            checkpoint = output/'campaign-checkpoints.json'
            campaigns = ([Path(name) for name in read(checkpoint)['sources']] if checkpoint.exists()
                         else [path for path in allowed if path.is_file()])
            require(set(campaigns) <= set(allowed), 'Campaign checkpoint belongs to another acquisition')
        inputs = read(checked(delivery['inputs']))
        coordinate = inputs['coordinate']
        files = []
        default_plan = release/'event-acquisition-plan.json'
        for plan in ([default_plan] if default_plan.exists() else []) + priors:
            files.extend(prior_inventories(plan, coordinate))
        seed = output/'source-plan.json'
        external = output/'external-campaigns.json'
        paths = sorted({str(path.resolve()) for path in campaigns})
        if external.exists():
            frozen = read(external)
            require(not paths or paths==frozen['sources'], 'Output already uses different event campaigns')
            require(frozen['qualification']==delivery['qualification'], 'Campaigns belong to a different selection')
            files.extend(checked(source) for source in frozen['inventories'])
        elif paths or acquisition is not None or (output/'campaign-checkpoints.json').exists():
            checkpoint = output/'campaign-checkpoints.json'
            require(not seed.exists(), 'Use a new output directory when adding campaigns to a frozen plan')
            if checkpoint.exists():
                frozen = read(checkpoint)
                require(frozen['qualification']==delivery['qualification']
                        and (not paths or paths==frozen['sources']), 'Interrupted campaign inputs differ')
                paths = frozen['sources']
                snapshots = [checked(item) for item in frozen['snapshots']]
            else:
                snapshots = freeze_inventories([Path(path) for path in paths],output/'external-inventories/campaigns')
                save(checkpoint,dict(qualification=delivery['qualification'],sources=paths,snapshots=[ref(f) for f in snapshots]))
            captured = campaign_inventories(release,snapshots,output/'external-inventories')
            save(external,dict(qualification=delivery['qualification'],sources=paths,inventories=[ref(f) for f in captured]))
            files.extend(captured)
        linked = output/'selected-assertion-plans.json'
        if linked.exists() or not seed.exists():
            plans = []
            for master,item in inputs['pair'].items():
                template = read(checked(item['template']))
                if 'selectedAssertionEvidence' not in template:
                    continue
                assertion = read(checked(template['selectedAssertionEvidence']))
                archived = assertion['acquisition']
                source = read(checked(archived))
                require(assertion['withinFivePercent'] and master in assertion['cells']
                        and master in source['cells'] and source['coordinate']==coordinate,
                        'Selected assertion uses different event measurements')
                if archived not in plans:
                    plans.append(archived)
            if linked.exists():
                require(read(linked)==plans,'Selected assertion acquisition changed')
            elif plans:
                save(linked,plans)
            for archived in plans:
                files.extend(prior_inventories(checked(archived),coordinate))
        selected_dir = output/'campaign-inventories'
        # Preserve plans frozen by an earlier release while including selected
        # normal-event evidence when seeding a new acquisition.
        if not seed.exists() or selected_dir.exists():
            files.extend(selected_campaign_inventories(release, [], selected_dir))
        plan = build(release, freeze_inventories(files, output/'snapshots'))
        if seed.exists():
            require(read(seed) == plan, 'Pair output belongs to another selection or source plan')
        else:
            save(seed, plan)
        if inspect_only:
            return plan
        acquired = any(len(cell['replayed']) != 36 for cell in plan['cells'].values())
        selected = []
        with ThreadPoolExecutor(max_workers=cell_workers) as workers:
            jobs = [workers.submit(complete_cell, release, output, seed, plan, master) for master in plan['cells']]
            for job in jobs:
                selected.extend(job.result())
        # A complete source plan already replayed every raw waveform under this lock.
        joint = build(release, freeze_inventories(selected, output/'snapshots')) if acquired else plan
        merged = output/'paired-plan.json'
        save(merged, joint)
        loads = output/'loads'
        export_verified(joint, merged, loads)
        proof = loads/'verification.json'
        powers = {}
        for master in joint['cells']:
            folder = output/'power'/master
            power_views(proof, master, folder)
            powers[master] = ref(folder/'verification.json')
        save(output/'verification.json', dict(candidate=joint['candidate'], qualification=joint['qualification'],
                                              plan=ref(merged), loads=ref(proof), power=powers))
        return joint


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--prior-plan', type=Path, action='append', default=[])
    parser.add_argument('--campaign',type=Path,action='append',default=[],help='Freeze and replay a normal or control campaign checkpoint; repeat for both cells')
    parser.add_argument('--cell-workers',type=int,choices=(1,2),default=2,help='Number of DFFs to acquire concurrently')
    parser.add_argument('--inspect-only', action='store_true', help='Replay prior measurements and show missing events')
    parser.add_argument('--inspect-acquisition',type=Path,help='Snapshot and replay an existing pair job into a separate output')
    parser.add_argument('--publish-with-fixtures',type=Path,metavar='FIXTURES',
                        help='After both event sets are verified, publish both cells and build their joint web candidate')
    parser.add_argument('--complete-leakage', action='store_true',
                        help='After event publication, measure static leakage and publish both together')
    args = parser.parse_args()
    if args.complete_leakage and not args.publish_with_fixtures:
        parser.error('--complete-leakage requires --publish-with-fixtures')
    if args.publish_with_fixtures and (args.inspect_only or args.inspect_acquisition):
        parser.error('Publication requires acquisition mode')
    if args.inspect_acquisition:
        if args.prior_plan or args.campaign:
            parser.error('A pair snapshot uses the source plan and campaigns from its acquisition')
        plan = run(args.release.resolve(), args.output.resolve(), [], inspect_only=True, acquisition=args.inspect_acquisition.resolve())
    else:
        plan = run(args.release.resolve(), args.output.resolve(), [p.resolve() for p in args.prior_plan], args.inspect_only, args.campaign, cell_workers=args.cell_workers)
    for master, cell in plan['cells'].items():
        print(f"{master}: {len(cell['replayed'])}/36 verified events")
    if args.publish_with_fixtures:
        from m02_release_dff_event_pair import release
        acquisition = args.output.resolve()
        release(args.release.resolve(), acquisition, acquisition/'paired-publication', args.publish_with_fixtures.resolve(),
                complete_leakage=args.complete_leakage)
