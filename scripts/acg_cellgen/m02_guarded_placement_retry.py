"""Reuse verified placement inputs after an interrupted sampled DFF route."""
import fcntl
import shutil
from pathlib import Path
from tempfile import mkdtemp

from m02_7t_latch_assembly_v1 import OR, checked_work, run
from m02_buffer_placement import checked, read, ref, save


def finish_recorded_route(placement, record):
    """Finish an interrupted receipt from a completed, hash-bound native route."""
    from m02_sampled_cell_wire_bounds import verify

    work = placement.parent
    diagnostic_path = work / 'route-diagnostics.json'
    status_path = work / 'route.status.json'
    if not diagnostic_path.is_file() or not status_path.is_file():
        return None
    status = read(status_path)
    if status['exitCode'] != 0 or status['timedOutOrMemoryGuard'] or not status['processGroupAbsent']:
        return None
    diagnostic = read(diagnostic_path)
    if diagnostic['routeExitCode'] != 0 or not diagnostic['reportPresent']:
        return None
    checked_work(work)
    for key in ('plan', 'database', 'readback'):
        checked(record[key])
    if (status['argv'] != [str(OR), '-no_init', '-exit', str(work/'route.tcl')]
            or ref(OR) not in record['recipe']['tools']):
        raise ValueError('Recorded native command differs from the placement')
    files = diagnostic['files']
    for name in ('route.tcl','plan.json','route.status.json','route.log','route-drc.rpt','routed.odb','routed.def'):
        if ref(work/name) != files[name]:
            raise ValueError('Recorded route artifact differs: '+name)
    if files['plan.json'] != record['plan'] or files['route.log'] != status['log']:
        raise ValueError('Recorded route does not match the placed plan and execution log')
    report = work/'route-drc.rpt'
    markers = sum(line.startswith('violation type: ') for line in report.read_text().splitlines())
    if markers != diagnostic['markerCount'] or (report.stat().st_size and not markers):
        raise ValueError('Recorded native violations differ from the diagnostic')
    # Read the actual database even if an earlier boundary check was interrupted.
    logs = Path(mkdtemp(prefix='resume-bounds-',dir=work))
    bounds = verify(work, OR, lambda _,name,argv,timeout: run(logs,name,argv,timeout))
    if markers or bounds['outside']:
        target = work/'rejected-route.json'
        save(target,dict(recipe=record['recipe'],diagnostics=ref(diagnostic_path),bounds=ref(work/'wire-bounds.json')))
    else:
        # A clean recovery can become a published input. Recheck connectivity and DRC natively.
        check = logs/'recheck.tcl'
        drc = logs/'recheck.rpt'
        check.write_text(f'read_db {{{work/"routed.odb"}}}\n'
                         'if {![design_is_routed -verbose]} {error "Incomplete recovered route"}\n'
                         f'drt::check_drc -output_file {{{drc}}}\nexit\n')
        run(logs,'recheck',[str(OR),'-no_init','-exit',str(check)],60)
        if drc.stat().st_size:
            raise ValueError('Independent native DRC rejected the recovered route')
        target = work/'detailed-route.json'
        recipe = record['recipe']
        save(target,dict(recipe=recipe,parentRoutes=recipe['parentRoutes'],sourceSha256=recipe['sourceSha256'],
                         bounds=ref(work/'wire-bounds.json'),plan=files['plan.json'],database=files['routed.odb'],
                         drc=files['route-drc.rpt'],defFile=files['routed.def']))
    return target


def stage_retry(placement):
    old = placement.parent
    base = old.parent
    record = read(placement)
    height = record['recipe']['height']
    bounded_set = height == 9 and base.name == 'dff_set-layout'
    if height != 7 and not bounded_set:
        return placement
    with (base / 'route.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        completed_candidates = []
        prepared = None
        for path in sorted(base.glob('attempt-*/*.json')):
            if path.name not in ('placement.json', 'detailed-route.json', 'rejected-route.json'):
                continue
            if read(path).get('recipe') != record['recipe']:
                continue
            if path.name != 'placement.json':
                return path
            if (path.parent/'route.log').exists():
                completed_candidates.append(path)
            else:
                prepared = path
        for path in completed_candidates:
            terminal = finish_recorded_route(path, read(path))
            if terminal is not None:
                return terminal
        if prepared is not None:
            return prepared
        status_path = old / 'route.status.json'
        if not status_path.exists():
            return placement
        status = read(status_path)
        if not (status['timedOutOrMemoryGuard'] and status['processGroupAbsent'] and status['exitCode'] != 0):
            return placement
        log = checked(status['log'])
        if bounded_set:
            for candidate in completed_candidates:
                if read(candidate).get('routeIterationLimit') == 12:
                    raise ValueError('Bounded SET recovery already attempted; inspect '+str(candidate.parent/'route.log'))
            # Only shorten a rerun if the original router actually reached iteration 12.
            with log.open() as stream:
                if not any('[INFO DRT-0195] Start 12th ' in line for line in stream):
                    return placement
        checked_work(old)
        for key in ('plan', 'database', 'readback'):
            checked(record[key])
        work = Path(mkdtemp(dir=base, prefix='attempt-retry-'))
        for name in ('inv', 'nand'):
            (work / name).symlink_to(old / name, target_is_directory=True)
        for name in ('cards.json', 'inputs.json', 'cell.def', 'reference.sp', 'plan.json'):
            shutil.copyfile(old / name, work / name)
        for name in ('preflight.tcl', 'route.tcl'):
            script = (old / name).read_text()
            if bounded_set and name == 'route.tcl':
                option = '-droute_end_iter 30 '
                if script.count(option) != 1:
                    raise ValueError('Unexpected native iteration limit for guarded SET recovery')
                script = script.replace(option, '-droute_end_iter 12 ')
            (work / name).write_text(script.replace(str(old) + '/', str(work) + '/'))
        prepared = read(old / 'prepared.json')
        prepared['refs'] = {str(work / Path(p).name): ref(work / Path(p).name)['sha256']
                            for p in prepared['refs'] if Path(p).parent == old}
        if len(prepared['refs']) != len(read(old / 'prepared.json')['refs']):
            raise ValueError('Unexpected external preparation reference')
        save(work / 'prepared.json', prepared)
        checked_work(work)
        for key in ('database', 'readback'):
            source = checked(record[key])
            target = work / source.name
            shutil.copyfile(source, target)
            if ref(target)['sha256'] != record[key]['sha256']:
                raise ValueError(f'Copied {key} differs from verified placement')
            record[key] = ref(target)
        record.update(plan=ref(work / 'plan.json'), reusedPlacement=ref(placement),
                      interruptedRoute=ref(status_path))
        if bounded_set:
            record['routeIterationLimit'] = 12
        path = work / 'placement.json'
        save(path, record)
        return path
