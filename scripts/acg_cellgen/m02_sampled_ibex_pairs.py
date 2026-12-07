"""Advance one admitted DOE library through three matched Ibex implementations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import re
from pathlib import Path
import subprocess

from m02_7t_dff_catalog import read, ref
from m02_architecture_doe import collect_samples, create_design, pair_directory, publish_baseline_comparison
from m02_compare_finished_coordinate import compare, sampled_reference_metrics
from m02_ibex_finish_from_floorplan import PhysicalOutputRejected, checked, finish, paired_settings, run_stage, save


def official_command(request_file, output):
    request = read(request_file)
    helpers = [checked(binding) for binding in request['observedHelpers']]
    runner, = [path for path in helpers if path.name == 'paired_ibex.py']
    return [str(checked(request['pythonExecutable'])), str(runner),
            '--input', str(request_file), '--output', str(output)]


def official_result(directory, pair, timeout=6*3600, campaign_root=None, *, reuse_only=False):
    directory.mkdir(exist_ok=True)
    with ExitStack() as stack:
        lock = stack.enter_context((directory/'official.lock').open('a'))
        fcntl.flock(lock, fcntl.LOCK_EX)
        locks = [lock.fileno()]
        if campaign_root is not None and not (directory/'official-reuse.json').exists():
            checked(pair['reference'])
            # Identical requests from different points can arrive before either has a readback.
            path = campaign_root/('.official-request-'+pair['reference']['sha256']+'.lock')
            request_lock = stack.enter_context(path.open('a'))
            fcntl.flock(request_lock, fcntl.LOCK_EX)
            locks.append(request_lock.fileno())
        return locked_official_result(directory,pair,tuple(locks),timeout,campaign_root,reuse_only=reuse_only)


def official_readback(result, pair):
    metrics, seeds = sampled_reference_metrics(result, pair)
    return dict(request=pair['reference'], result=ref(result), seeds=seeds, metrics=metrics)


def verify_official_attempt(result, pair, log):
    failure = log.with_suffix('.validation.json')
    try:
        save(result.parent/'official-readback.json', official_readback(result, pair))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        evidence = dict(status='failed', stage='official-result-verification',
                        reference=pair['reference'], seed=pair['seed'], reason=str(error))
        if log.is_file():
            evidence['log'] = ref(log)
        if result.is_file():
            evidence['result'] = ref(result)
        save(failure, evidence)
        raise
    return result


def shared_reference(directory, pair, receipt, *, assignment_reader=None):
    """Verify a common control against both points without rewriting the source run."""
    receipt = receipt.resolve(strict=True)
    source_dir = receipt.parent.parent
    if (receipt.name != 'official-readback.json' or not receipt.parent.match('official-attempt-*')
            or source_dir.name != directory.name or source_dir == directory.resolve()
            or not re.fullmatch(r'sampled-ibex-pairs(?:-[0-9a-f]{64})?', source_dir.parent.name)):
        raise ValueError('Expected another sampled point with the same official seed')
    reader = assigned_pairs if assignment_reader is None else assignment_reader
    _, _, assignments = reader(source_dir.parent.parent, official_only=True)
    source, = [other for _, other in assignments if other['seed'] == pair['seed']]
    if ((source['sample']['point']['pointId'] == pair['sample']['point']['pointId']
            and source_dir.parent.parent != directory.resolve().parent.parent)
            or source['sample']['design']['sha256'] != pair['sample']['design']['sha256']
            or checked(source['reference']).read_bytes() != checked(pair['reference']).read_bytes()
            or source['conditions'] != pair['conditions'] or source['hooks'] != pair['hooks']):
        raise ValueError('Shared official request or physical conditions differ')
    result = receipt.parent/'result.json'
    native = official_readback(result, pair)
    if read(receipt) != dict(native, request=source['reference']):
        raise ValueError('Shared official readback differs from native artifacts')
    return dict(native, sourceReadback=ref(receipt), sourcePoint=source['sample']['point']['pointId'],
                targetPoint=pair['sample']['point']['pointId'])


def has_local_control(directory):
    return (directory/'official-readback.json').exists() or any(directory.glob('official-attempt-*'))


def checked_shared_result(directory, pair, *, assignment_reader=None):
    if has_local_control(directory):
        raise ValueError('Ambiguous local and shared official controls')
    record = read(directory/'official-reuse.json')
    if record != shared_reference(directory, pair, checked(record['sourceReadback']),
                                  assignment_reader=assignment_reader):
        raise ValueError('Shared control binding differs from its source')
    return checked(record['result'])


def bind_shared_reference(directory, pair, receipt):
    directory.mkdir(exist_ok=True)
    with (directory/'official.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if has_local_control(directory):
            raise ValueError('Point already has a local official attempt')
        record = shared_reference(directory, pair, receipt)
        path = directory/'official-reuse.json'
        if path.exists() and read(path) != record:
            raise ValueError('Another shared control is already assigned')
        save(path, record)
        return checked(record['result'])


def discover_control(campaign_root, directory, pair):
    """Look for original runs in the flat and nested sampled library directories."""
    suffix = f'sampled-ibex-pairs*/{directory.name}/official-attempt-*/official-readback.json'
    candidates = sorted(path for prefix in ('*/', '*/*/') for path in campaign_root.glob(prefix+suffix))
    for receipt in candidates:
        if receipt.parent.parent == directory.resolve():
            continue
        try:
            if read(receipt)['request']['sha256'] != pair['reference']['sha256']:
                continue
            return shared_reference(directory, pair, receipt)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            # An unassigned candidate is optional. Existing assignments are verified strictly.
            continue
    return None


def locked_official_result(directory, pair, lock_fds, timeout, campaign_root, *, reuse_only=False):
    if (directory/'official-reuse.json').exists():
        return checked_shared_result(directory, pair)
    request_file = checked(pair['reference'])
    index = 1
    while True:
        output = directory/f'official-attempt-{index}'
        result = output/'result.json'
        log = directory/f'official-attempt-{index}.log'
        if result.is_file():
            return verify_official_attempt(result, pair, log)
        if not output.exists() and not log.exists():
            break
        index += 1
    if campaign_root is not None and not has_local_control(directory):
        control = discover_control(campaign_root, directory, pair)
        if control is not None:
            save(directory/'official-reuse.json', control)
            return checked(control['result'])
    if reuse_only:
        raise ValueError(f"No verified official result available for seed {pair['seed']}")
    command = official_command(request_file,output)
    try:
        run_stage(command,None,log,timeout,idle_timeout=min(1800,timeout),
                  pass_fds=lock_fds)
    except (subprocess.TimeoutExpired,subprocess.CalledProcessError) as error:
        save(log.with_suffix('.json'),dict(status='failed',reference=pair['reference'],
             seed=pair['seed'],command=command,reason=str(error),log=ref(log),
             timeoutSeconds=timeout))
        raise
    return verify_official_attempt(result, pair, log)


def await_publication(root, *, wait_for_campaign=False):
    """Wait for the active publisher to release its lock and check its final handoff."""
    with ExitStack() as stack:
        # A resumed baseline may build its floorplan after the library publisher exits.
        # run_through already owns this outer lock when calling us in-process.
        campaign_lock = root.parent/f'.{root.name}.campaign.lock'
        if wait_for_campaign and campaign_lock.is_file():
            campaign = stack.enter_context(campaign_lock.open('r'))
            fcntl.flock(campaign,fcntl.LOCK_SH)
        locks = [path for path in (root/'.latch-publication.lock',root/'campaign.lock') if path.is_file()]
        if len(locks)!=1:
            raise ValueError('Expected one active or archived publication lock in '+str(root))
        lock = stack.enter_context(locks[0].open('r'))
        fcntl.flock(lock,fcntl.LOCK_SH)
        floorplan = root/'sampled-ibex-floorplan.json'
        if not floorplan.is_file():
            raise ValueError('Publisher ended without a sampled Ibex floorplan: '+str(root))
        handoff = read(floorplan)
        admission = read(root/'latch-admission.json')
        library = read(checked(handoff['library']))
        if (handoff['library'] != ref(root/'sampled-library.json')
                or library['admission'] != admission['admission']
                or handoff['point'] != admission['point'] or handoff['design'] != admission['design']):
            raise ValueError('Floorplan belongs to another publication')
        checked(handoff['floorplan'])


def verify_seed_assignments(root, handoff, rows):
    published=read(root/'latch-admission.json')
    library=read(checked(handoff['library']))
    if (library['admission']!=published['admission'] or handoff['design']!=published['design']
            or handoff['point']!=published['point']):
        raise ValueError('Seed requests and floorplan have different library admissions')
    admission_path=checked(published['admission'])
    admission=read(admission_path)
    if (admission['point']['pointId']!=handoff['point']
            or admission['point']['preparation']['variables']!=handoff['variables']):
        raise ValueError('Seed assignment differs from the admitted sample')
    design_path=admission_path.parent/'ibex-doe.json'
    design=read(design_path)
    if design!=create_design(41,[1,2,3]):
        raise ValueError('Seed assignment differs from the published sample campaign')
    assigned={r['seed'] for r in design['pairs'] if r['pointId']==handoff['point']}
    binding=ref(design_path)
    if (len(rows)!=len(assigned) or {r['seed'] for r in rows}!=assigned
            or any(r['design']!=binding for r in rows)):
        raise ValueError('Expected all three seeds of the admitted campaign')


def assigned_pairs(root, *, official_only=False):
    handoff = read(root/'sampled-ibex-floorplan.json')
    requests = read(root/'sampled-ibex-requests.json')
    library = read(checked(requests['library']))
    if requests['library'] != handoff['library']:
        raise ValueError('Assigned seed requests belong to a different library')
    layout = checked(handoff['floorplan'])
    floorplan = read(layout)
    synthesis = read(checked(floorplan['source']))
    inputs = read(checked(synthesis['inputs']))
    if layout.name != 'floorplan.json' or any(
            floorplan[key] != inputs[key] for key in ('coordinate','pointId','variables','admission')):
        raise ValueError('Floorplan identity differs from the assigned synthesis inputs')
    if (handoff['synthesis'] != floorplan['source'] or handoff['inputs'] != synthesis['inputs']
            or inputs['receipt'] != library['receipt'] or inputs['variables'] != handoff['variables']
            or inputs['pointId'] != handoff['point'] or inputs['admission'] != library['admission']):
        raise ValueError('Floorplan does not match the admitted sample')
    from m02_placement_stream import required, prepare
    export = checked(library['receipt']).parent
    if not official_only and required(export):
        stream = prepare(export)['stream']
        if inputs['views']['commonGds'] != stream or inputs['resolved']['GDS_FILES'] != [stream['path']]:
            raise ValueError('Paired Ibex floorplan uses the original stream instead of placement coordinates')
    rows = requests['requests']
    verify_seed_assignments(root,handoff,rows)
    pairs = [(row,paired_settings(inputs,row)[1]) for row in rows]
    return handoff, layout, pairs


class BothImplementationsFailed(RuntimeError):
    """Both independently launched physical tools failed for this seed."""


def run_assigned_pair(directory, row, pair, layout, handoff, stage_timeout, campaign_root):
    directory.mkdir(exist_ok=True)
    research = directory/'research'
    with ThreadPoolExecutor(max_workers=1) as executor:
        official_job = executor.submit(official_result,directory,pair,stage_timeout,
                                      campaign_root)
        # The finish entry point acquires the per-side lock and validates saved checkpoints.
        if not (research/'physical-result.json').is_file():
            try:
                finish(layout.parent,research,stage_timeout,sample=row)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError, PhysicalOutputRejected) as research_error:
                try:
                    official_job.result()
                except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as official_error:
                    raise BothImplementationsFailed(
                        f'research: {research_error}\nofficial: {official_error}'
                    ) from research_error
                raise
        if read(research/'physical-result.json')['floorplan'] != handoff['floorplan']:
            raise ValueError('Finished research side belongs to another floorplan')
        if read(research/'pair-settings.json').get('sample') != row:
            raise ValueError('Finished research side belongs to another seed')
        official = official_job.result()
    result = directory/'paired-comparison.json'
    publish_baseline_comparison(result,compare(research,official))
    return result


def advance(root, stage_timeout=6*3600, reference_seed=None, *, seed=None, reference_readback=None, reuse_only=False):
    handoff, layout, pairs = assigned_pairs(root)
    campaign_root = Path(handoff['design']['path']).parent
    assigned_seeds = [row['seed'] for row, _ in pairs]
    if seed is not None:
        if reference_seed is not None:
            raise ValueError('Choose a paired seed or an official-only seed')
        pairs = [(row, pair) for row, pair in pairs if row['seed'] == seed]
        if len(pairs) != 1:
            raise ValueError('Paired seed is not assigned to this sample')
    campaign = pair_directory(root,handoff)
    campaign.mkdir(exist_ok=True)
    if reference_seed is not None:
        matches = [pair for row,pair in pairs if row['seed'] == reference_seed]
        if len(matches) != 1:
            raise ValueError('Official seed is not assigned to this sample')
        directory = campaign/f'seed-{reference_seed}'
        if reference_readback is not None:
            return bind_shared_reference(directory,matches[0],reference_readback)
        return official_result(directory,matches[0],stage_timeout,campaign_root,reuse_only=reuse_only)
    with (campaign/'campaign.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        failures = {}
        for row,pair in pairs:
            directory = campaign/f"seed-{row['seed']}"
            try:
                result = run_assigned_pair(directory,row,pair,layout,handoff,stage_timeout,campaign_root)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError, PhysicalOutputRejected, BothImplementationsFailed) as error:
                if seed is not None:
                    raise
                failures[row['seed']] = error
        if failures:
            details = '\n'.join(f'seed {n}: {error}' for n,error in failures.items())
            raise RuntimeError('Incomplete paired Ibex runs:\n'+details) from next(iter(failures.values()))
        reports = {str(n):campaign/f'seed-{n}'/'paired-comparison.json' for n in assigned_seeds}
        if seed is not None and not all(path.is_file() for path in reports.values()):
            return result
        verified = collect_samples(read(checked(row['design'])), [root])
        comparisons = {str(item['seed']):item['comparison'] for item in verified['pairs']
                       if item['pointId']==handoff['point'] and item['status']=='verified'}
        if comparisons != {n:ref(path) for n,path in reports.items()}:
            raise ValueError('Seed collection differs from the three baseline comparisons')
        save(campaign/'results.json',dict(point=handoff['point'],library=handoff['library'],
             floorplan=handoff['floorplan'],requests=ref(root/'sampled-ibex-requests.json'),comparisons=comparisons))
        if seed is not None:
            return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('measurement_directory',type=Path)
    parser.add_argument('--stage-timeout',type=int,default=6*3600,
                        help='Seconds per research stage and per complete official attempt')
    parser.add_argument('--after-publication',action='store_true',
                        help='Wait for the in-progress library publication before starting physical runs')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--seed',type=int,help='Run both libraries and publish the comparison for one assigned seed')
    selection.add_argument('--reference-seed',type=int,help='Prepare or verify the official branch for one assigned seed')
    parser.add_argument('--reference-readback',type=Path,help='Bind an existing measured official control with identical inputs')
    parser.add_argument('--reuse-only',action='store_true',
                        help='Verify or bind an existing official result without launching a physical run')
    args = parser.parse_args()
    if args.reuse_only and (args.reference_seed is None or args.reference_readback):
        parser.error('--reuse-only requires --reference-seed and automatic reference selection')
    if args.reference_readback and args.reference_seed is None:
        parser.error('--reference-readback requires --reference-seed')
    if args.after_publication:
        await_publication(args.measurement_directory.resolve(),wait_for_campaign=True)
    advance(args.measurement_directory.resolve(),args.stage_timeout,args.reference_seed,seed=args.seed,reference_readback=args.reference_readback,reuse_only=args.reuse_only)
