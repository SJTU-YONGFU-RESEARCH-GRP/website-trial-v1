"""Rebuild Sky130 Ibex guides on a verified diagnostic reset D view."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from m02_finish_replayed_pair import routing_progress
from m02_ibex_finish_from_floorplan import checked, run_stage, save, verify_guides
from m02_7t_dff_catalog import read, ref

TOOLS = Path(__file__).resolve().parent


def read_outputs(destination, exe, view, checkpoint):
    database = destination/'refreshed.odb'
    guide = destination/'refreshed.guide'
    guide_check = verify_guides(database,guide,exe)
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        script = stage/'export.tcl'
        script.write_text('read_db $::env(M02_DB)\nwrite_def snapshot.def\n')
        subprocess.run([exe,'-no_init','-threads','1','-exit',str(script)],env=dict(os.environ,M02_DB=str(database)),
                       cwd=stage,capture_output=True,check=True,timeout=180)
        if ref(stage/'snapshot.def')['sha256']!=checkpoint['defSha256']:
            raise ValueError('Regenerated guides changed the checkpoint DEF')
        reports = []
        for name, source in [('before', checked(checkpoint['database'])), ('after', database)]:
            output = stage / (name + '.json')
            env = dict(os.environ, M02_DB=str(source), M02_ACCESS_REPORT=str(output))
            subprocess.run([exe, '-no_init', '-threads', '1', '-python', '-exit',
                            str(TOOLS/'m02_reset_d_access_readback.py')], env=env,
                           check=True, capture_output=True, timeout=180)
            reports.append(read(output))
        before, contacts = reports
        def networks(report):
            return {name: pin['net'] for name, pin in report['terminals'].items()}
        if networks(before) != networks(contacts):
            raise ValueError('Reset D connectivity differs after guide regeneration')
        if not contacts['connected'] or contacts['withoutPreferredContact'] or contacts['pointsOutsidePin']:
            raise ValueError('Incomplete preferred contact coverage on regenerated reset D terminals')
        allowed = {'met3': {'met3'}, 'met23': {'met2', 'met3'}}[view]
        if not set(contacts['pointsByLayer']) <= allowed:
            raise ValueError('Unexpected reset D contact layer')
        stored = destination/'preferred-contacts.json'
        if stored.exists():
            if read(stored) != contacts:
                raise ValueError('Stored contact report differs from native readback')
        else:
            save(stored, contacts)
    return dict(database=ref(database),guide=ref(guide),guideReadback=guide_check,
                contacts=ref(destination/'preferred-contacts.json'))


def guide_worker(log, executable, threads, script, proc=Path('/proc')):
    """Identify the exact guide run using its executable, arguments and open output file."""
    expected = ['-no_init', '-threads', str(threads), '-exit', str(script)]
    for process in proc.glob('[0-9]*'):
        try:
            if not (process/'fd/1').samefile(log) or not (process/'exe').samefile(executable):
                continue
            argv = os.fsdecode((process/'cmdline').read_bytes()).rstrip(chr(0)).split(chr(0))
            if argv[1:] == expected:
                return int(process.name)
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return None


def capacity_adjustment(plan):
    branch = plan['branches']['research']
    hook = plan.get('routingCapacityHook')
    if 'fullCapacity' in branch and branch['fullCapacity'] != bool(hook):
        raise ValueError('Branch routing capacity differs from the prepared plan')
    if hook:
        expected = TOOLS/'m02_full_routing_capacity.tcl'
        if checked(hook) != expected:
            raise ValueError('Unknown full-capacity routing hook')
        return 0.0
    return 0.2


def regenerate(plan_path, view, checkpoint, execute, timeout):
    if 'database' not in checkpoint:
        return dict(status='checkpoint required',checkpoint=checkpoint)
    source = checked(checkpoint['source'])
    route = read(source)
    database = checked(checkpoint['database'])
    plan = read(plan_path)
    config = plan['branches']['research']
    settings = config['effective']
    if (settings['MIN_ROUTING_LAYER'],settings['MAX_ROUTING_LAYER'],settings['VIA_IN_PIN_MIN_LAYER'],
        settings['VIA_IN_PIN_MAX_LAYER']) != (['met1'],['met5'],['met2'],[]):
        raise ValueError('Unexpected routing layers in the selected plan')
    exe, = settings['OPENROAD_EXE']
    lib, = settings['LIB_FILES']
    threads, = settings['NUM_CORES']
    seed, = settings['GRT_SEED']
    if int(seed)!=checkpoint['seed']:
        raise ValueError('Different global routing seed')
    script = TOOLS/'m02_regenerate_d_guides.tcl'
    binding = dict(plan=ref(plan_path),checkpoint=ref(database.parent/'checkpoint.json'),database=ref(database),
                   constraints=ref(checked(route['constraints'])),liberty=ref(Path(lib)),script=ref(script),
                   adjustment=capacity_adjustment(plan),seed=int(seed),threads=int(threads))
    root = database.parent/'regenerated-guides'
    if not execute and not root.is_dir():
        return dict(status='ready',inputs=binding)
    with (database.parent/'regenerate.lock').open('a') as lock:
        if execute:
            fcntl.flock(lock,fcntl.LOCK_EX)
        attempts = sorted(root.glob('attempt-*'),key=lambda p:int(p.name.split('-')[-1]))
        if attempts:
            last = attempts[-1]
            if read(last/'inputs.json')!=binding:
                raise ValueError('Previous diagnostic attempt belongs to different inputs')
            if (last/'verified.json').exists():
                current = read_outputs(last,exe,view,checkpoint)
                saved = read(last/'verified.json')
                if current!=saved['outputs'] or saved['inputs']!=ref(last/'inputs.json') or saved['log']!=ref(last/'run.log'):
                    raise ValueError('Regenerated route evidence changed')
                return saved
            if (last/'native-success.json').exists():
                expected = dict(inputs=ref(last/'inputs.json'),log=ref(last/'run.log'),exitCode=0)
                if read(last/'native-success.json')!=expected or not routing_progress(last/'run.log')['pinAccessComplete']:
                    raise ValueError('Native completion evidence changed')
                result = dict(status='verified diagnostic guides',inputs=expected['inputs'],log=expected['log'],
                              outputs=read_outputs(last,exe,view,checkpoint))
                if execute:
                    save(last/'verified.json',result)
                return result
            if not execute:
                state = read(last/'outcome.json') if (last/'outcome.json').is_file() else dict(status='unfinished')
                if (last/'run.log').is_file():
                    state['progress'] = routing_progress(last/'run.log')
                    if state['status'] == 'unfinished':
                        pid = guide_worker(last/'run.log', exe, threads, script)
                        if pid is not None:
                            state.update(status='running', pid=pid)
                return state
        if not execute:
            return dict(status='ready',inputs=binding)
        out = root/f'attempt-{len(attempts)+1}'
        out.mkdir(parents=True)
        save(out/'inputs.json',binding)
        env = dict(os.environ,M02_DB=str(database),M02_LIB=lib,M02_SDC=route['constraints']['path'],
                   M02_SEED=seed,M02_ADJUST=str(binding['adjustment']),M02_OUT=str(out))
        cmd = [exe,'-no_init','-threads',threads,'-exit',str(script)]
        log = out/'run.log'
        try:
            run_stage(cmd,env,log,timeout,pass_fds=(lock.fileno(),))
            save(out/'native-success.json',dict(inputs=ref(out/'inputs.json'),log=ref(log),exitCode=0))
            outputs = read_outputs(out,exe,view,checkpoint)
            progress = routing_progress(log)
            if not progress['pinAccessComplete']:
                raise ValueError('Missing native pin-access completion')
            result = dict(status='verified diagnostic guides',inputs=ref(out/'inputs.json'),log=ref(log),outputs=outputs)
            save(out/'verified.json',result)
            return result
        except (ValueError,subprocess.SubprocessError,OSError) as exc:
            failed = dict(status='timeout' if isinstance(exc,subprocess.TimeoutExpired) else 'failed',error=str(exc))
            if log.is_file():
                failed['progress'] = routing_progress(log)
            save(out/'outcome.json',failed)
            raise

def detail_from_guides(plan_path, guides, execute, timeout):
    if guides.get('status') != 'verified diagnostic guides':
        return dict(status='awaiting verified guides', guides=guides)
    from m02_sampled_routing_recovery import detailed_route
    inputs = checked(guides['inputs'])
    binding = read(inputs)
    if checked(binding['plan']) != plan_path:
        raise ValueError('Guides belong to another routing plan')
    receipt = inputs.parent/'verified.json'
    if not receipt.is_file() and not execute:
        return dict(status='awaiting guide receipt publication', inputs=guides['inputs'])
    if not receipt.is_file() or read(receipt) != guides:
        raise ValueError('Verified guide receipt differs from the selected inputs')
    source = inputs.parent/'global-route.json'
    checkpoint = dict(guideReceipt=ref(receipt), database=guides['outputs']['database'],
                      guide=guides['outputs']['guide'], constraints=binding['constraints'])
    for key in ('database', 'guide', 'constraints'):
        checked(checkpoint[key])
    if source.exists() and read(source) != checkpoint:
        raise ValueError('Detailed-route inputs differ from the verified guides')
    if not execute and not (inputs.parent/'detailed-route.json').is_file():
        from m02_sampled_routing_recovery import latest_recovery_attempt
        config = read(plan_path)['branches']['research']
        state = latest_recovery_attempt(inputs.parent,'detailed-route',config,
                                        config_branch=plan_path.parent/'research')
        if state:
            if not source.is_file():
                raise ValueError('Missing global route for recorded detailed-route attempt')
            if 'receipt' in state:
                return dict(read(checked(state['receipt'])),verifiedAttempt=state)
            return dict(status='unfinished detailed route',attempt=str(inputs.parent/state['attempt']),
                        progress=state.get('routingProgress'),verifiedAttempt=state)
        return dict(status='awaiting detailed route', inputs=checkpoint)
    if not source.exists():
        if not execute:
            raise ValueError('Missing archived global input to detailed routing')
        with NamedTemporaryFile(mode='w', dir=source.parent, delete=False) as tmp:
            json.dump(checkpoint,tmp,indent=2)
            tmp.write('\n')
        Path(tmp.name).replace(source)
    return detailed_route(plan_path.parent,'research',timeout,checkpoint,verify_only=not execute,guide_source=source)


def finish_from_preview(plan_path, view, preview, detail, execute, timeout, *, receiver=None):
    from m02_sampled_routing_recovery import finish_recovery, publish_comparison, shared_official_finish
    if preview['layout']['top'] != 'ibex_top':
        raise ValueError('Whole-chip Ibex detailed-route preview required before finish')
    source = checked(detail['globalRoute'])
    directory = source.parent
    if read(directory/'detailed-route-preview/preview.json') != preview:
        raise ValueError('Preview changed before finish')
    if not execute and not (directory/'finish.json').exists():
        return dict(status='awaiting whole-chip finish',preview=preview)
    recovery = plan_path.parent
    research = finish_recovery(recovery,'research',timeout,read(source),detail,
                               verify_only=not execute,guide_source=source)
    official = recovery/'official'
    plan = read(plan_path)
    shared = None
    if (official/'shared-finish.json').is_file() or (execute and not (official/'finish.json').exists()):
        shared = shared_official_finish(recovery, plan, bind=execute)
    if shared:
        binding, reference = shared
        official_receipt = binding['finish']
    else:
        official_finished = (official/'finish.json').is_file()
        if not official_finished:
            pending = [name for name in ('global-route.json', 'detailed-route.json')
                       if not (official/name).is_file()]
            if pending:
                return dict(status='awaiting official routing checkpoints', missing=pending, research=research)
            if not execute:
                return dict(status='awaiting matched official finish', research=research)
        reference = finish_recovery(recovery,'official',timeout,read(official/'global-route.json'),
                                    read(official/'detailed-route.json'),verify_only=official_finished)
        official_receipt = ref(official/'finish.json')
    comparison = dict(plan=ref(plan_path),point=plan['point'],seed=plan['seed'],researchDView=view,
                      finishes=dict(official=official_receipt,research=ref(directory/'finish.json')),
                      official=reference['metrics'],research=research['metrics'],
                      researchMinusOfficial={k:research['metrics'][k]-v for k,v in reference['metrics'].items()})
    if receiver is not None:
        if research.get('receiverTrial') != receiver:
            raise ValueError('Receiver comparison differs from finished research placement')
        del comparison['researchDView']
        comparison['researchReceiverTrial'] = receiver
    if execute:
        publish_comparison(directory,comparison)
    elif not (directory/'paired-comparison.json').exists():
        return dict(status='awaiting comparison publication',comparison=comparison)
    elif read(directory/'paired-comparison.json') != comparison:
        raise ValueError('Regenerated-guide comparison differs from verified finishes')
    return comparison

def published_view_comparisons(plan_path):
    """Read completed diagnostic runs against the selected plan and both final reports."""
    from m02_dff_route_checkpoint import checkpoint
    from m02_global_route_preview import export_preview

    comparisons = []
    for view, folder in [('met3', 'reset-d-routing-view'), ('met23', 'reset-d-met23-routing-view')]:
        base = plan_path.parent / 'research' / folder / 'regenerated-guides'
        for report in sorted(base.glob('attempt-*/paired-comparison.json')):
            receipt = report.parent / 'verified.json'
            guides = read(receipt)
            binding = read(checked(guides['inputs']))
            if (checked(guides['inputs']) != report.parent / 'inputs.json'
                    or checked(binding['checkpoint']) != base.parent / 'checkpoint.json'
                    or checked(binding['plan']) != plan_path):
                raise ValueError('Published D-view comparison belongs to another checkpoint')
            original = checkpoint(plan_path, False, include_met2=view == 'met23')
            exe, = read(plan_path)['branches']['research']['effective']['OPENROAD_EXE']
            if (binding['database'] != original['database'] or guides['log'] != ref(report.parent/'run.log')
                    or read_outputs(report.parent, exe, view, original) != guides['outputs']):
                raise ValueError('Published guide evidence differs from the research checkpoint')
            detail = detail_from_guides(plan_path, guides, False, 0)
            source = report.parent / 'detailed-route.json'
            if detail != read(source):
                raise ValueError('Published D-view comparison has a different detailed route')
            preview = export_preview(read(plan_path), 'research', source, detail, 'detailed-route', False)
            result = finish_from_preview(plan_path, view, preview, detail, False, 0)
            if result != read(report):
                raise ValueError('Published D-view comparison differs from final reports')
            comparisons.append(dict(view=view, comparison=ref(report), researchMinusOfficial=result['researchMinusOfficial']))
    from m02_sampled_routing_recovery import finish_receiver_capture
    for report in sorted((plan_path.parent/'research').glob('receiver-attempt-*/receiver-finish/paired-comparison.json')):
        capture = report.parent.parent/'capture.json'
        saved = read(report)
        trial = checked(saved['researchReceiverTrial'])
        verified = finish_receiver_capture(plan_path,trial,capture,False,0)
        if verified != saved:
            raise ValueError('Published receiver comparison differs from final reports')
        comparisons.append(dict(receiverTrial=ref(trial),comparison=ref(report),
                                researchMinusOfficial=verified['researchMinusOfficial']))
    return comparisons
