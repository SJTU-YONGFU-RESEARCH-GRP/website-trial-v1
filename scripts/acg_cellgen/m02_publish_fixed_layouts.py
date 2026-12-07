"""Publish verified fixed-candidate Ibex layouts for the DTCO Results catalog."""
import argparse
import fcntl
import json
import re
import tempfile
from pathlib import Path

from m02_release_state_delivery import checked, load, ref, selected_placement_plan
from m02_web_layout_entry import checked_gds, file_ref, render_preview, write_catalog


def publish(root):
    with (root/'web-layout-publication.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return publish_locked(root)


def stopped_clock_branch(state, root):
    if state['state'] != 'failed':
        return None
    receipt = checked(state['result'])
    record = load(state['result'])
    stem = state['stage']
    if (receipt != root/(stem+'-result.json') or record['status'] != 'failed'
            or record['request'] != state['request']):
        raise ValueError('Terminal clock-rule failure differs from selected branch')
    expected = ('resume' if 'restart' in record else 'run') if stem == 'routing' else stem
    log = checked(record['log'])
    if log != root/(expected+'.log'):
        raise ValueError('Clock-rule failure log belongs to another stage')
    stage = {'routing':'grt','detail':'route','finish':'finish'}[stem]
    reason = record['error']
    timeout = re.search(r' timed out after ([0-9]+(?:\.[0-9]+)?) seconds$',reason)
    if timeout:
        return dict(stage=stage,type='TimeoutExpired',seconds=float(timeout[1]))
    failure = dict(stage=stage,type='Stage failed')
    if stem == 'routing':
        from m02_paired_clock_rules import terminal_layer_congestion
        congestion = terminal_layer_congestion(log)
        if congestion:
            failure['congestion'] = congestion
    return failure


def routing_selections(root, coordinate):
    from m02_paired_clock_rules import collect_control, control_branch_result, finish_identity, fixed_control_progress
    for policy in ('default', 'full-capacity', 'full-capacity-clock-met2'):
        selected = selected_placement_plan(root, coordinate, 'ibex-paired-comparison',
                                          policy != 'default', policy == 'full-capacity-clock-met2')['selection']
        comparison = selected.get('comparison')
        yield policy, selected, selected.get('routingBranches', {}), (load(comparison)['comparison'] if comparison else None)
        if policy != 'default' or 'checkpoint' not in selected:
            continue
        status = fixed_control_progress(checked(selected['checkpoint']))
        if not status:
            continue
        receipt = checked(status['control'])
        control = load(status['control'])
        identity = finish_identity(control)
        branches = {side: {} for side in control['branches']}
        for side in branches:
            final = control_branch_result(receipt, control, identity, side)
            if final:
                branches[side]['finalResult'] = final
            else:
                failure = stopped_clock_branch(status['branches'][side],Path(control['branches'][side]['standard']['path']).parent)
                if failure:
                    branches[side]['routingFailure'] = failure
        pair = collect_control(receipt) if all('finalResult' in row for row in branches.values()) else None
        yield 'standard-clock', selected, branches, (ref(pair) if pair else None)


def publish_locked(root):
    selection = ref(root/'delivered-web-qualifications.json')
    store = root/'web-layout-previews'
    store.mkdir(exist_ok=True)
    rows = []
    for coordinate in ('h7-v095', 'h7-v105', 'h9-v095', 'h9-v105'):
        for policy, selected, branches, comparison in routing_selections(root, coordinate):
            for side, branch in branches.items():
                final = branch.get('finalResult')
                if not final:
                    continue
                placed = load(load(selected['placement'])['branches'][side])
                seed = load(placed['inputs'])['settings']['seed']
                path, gds = checked_gds(final['gds'], root)
                if final['gds'] != dict(path=str(path), sha256=gds['sha256']):
                    raise ValueError('GDS differs from selected finish')
                preview = render_preview(path, gds['sha256'], store, root, coordinate)
                peer_side = 'official' if side == 'research' else 'research'
                peer = branches[peer_side]
                failure = peer.get('routingFailure')
                extra = {'routingPolicy': policy}
                if failure and 'finalResult' not in peer:
                    extra['peerFailure'] = {k: failure[k] for k in ('stage','type','seconds') if k in failure}
                    if congestion := failure.get('congestion'):
                        extra['peerFailure']['congestion'] = {k: congestion[k] for k in ('code', 'totalOverflow') if k in congestion}
                if comparison:
                    report = load(comparison)
                    metrics = ({s: row['metrics'] for s,row in report['branches'].items()}
                               if policy=='standard-clock' else report['metrics'])
                    public = dict(metrics=metrics, researchMinusOfficial=report['researchMinusOfficial'])
                    public.update(candidate=selected['candidate'], coordinate=coordinate, seed=seed)
                    target = store/(comparison['sha256']+'-comparison.json')
                    with tempfile.NamedTemporaryFile(dir=store, mode='w', delete=False) as tmp:
                        json.dump(public, tmp, allow_nan=False)
                    Path(tmp.name).replace(target)
                    extra['comparison'] = file_ref(target, root)
                rows.append(dict(point=coordinate, seed=seed, branch=side, stage='finish', gds=gds,
                                 candidate=selected['candidate'], preview=preview, **extra,
                                 metrics={k: final['metrics'][k] for k in ('maxFrequencyMHz','areaUm2','powerW')}))
    checked(selection)
    catalog = write_catalog(rows, root)
    with tempfile.NamedTemporaryFile(dir=root, mode='w', delete=False) as tmp:
        tmp.write(catalog.stem.removeprefix('web-layouts-')+'\n')
    Path(tmp.name).replace(root/'web-layouts-current.sha256')
    return catalog


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    args = parser.parse_args()
    print(publish(args.release.resolve()))
