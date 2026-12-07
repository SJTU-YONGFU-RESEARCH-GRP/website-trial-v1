"""One frozen whole-invocation deadline and Linux detached-child supervision.

No stage modules are imported here. The controller owns producer semantics; this
module binds its exact request/lease/argv and proves bounded process cleanup.
"""
import time
SCRIPT_STARTED = time.monotonic()
import ctypes
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

SCHEMA = 'acg.fresh-invocation-supervisor.v1'
RESULT = 'acg.fresh-invocation-result.v1'
POLL_SECONDS = .10


def ref(path, guard=lambda: None):
    path = Path(path).absolute()
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while True:
            guard()
            chunk = stream.read(1024*1024)
            if not chunk:
                break
            digest.update(chunk)
    guard()
    return dict(path=str(path), sha256=digest.hexdigest())


def write_new(path, value, guard=lambda: None):
    path = Path(path)
    guard()
    with path.open('x') as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write('\n')
    guard()
    return ref(path, guard)


def _number(value, name, minimum=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= minimum:
        raise ValueError('invalid '+name)
    return value


def _checked(value, guard=lambda: None):
    if not isinstance(value, dict) or set(value) != {'path', 'sha256'}:
        raise ValueError('exact frozen reference required')
    path = Path(value['path'])
    if not path.is_absolute() or path.is_symlink() or not re.fullmatch('[0-9a-f]{64}', value['sha256']):
        raise ValueError('invalid frozen reference')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while True:
            guard()
            chunk = stream.read(1024*1024)
            if not chunk:
                break
            digest.update(chunk)
    if digest.hexdigest() != value['sha256']:
        raise ValueError('frozen input hash mismatch: '+str(path))
    return path


def specification(request, lease, python, runner, stage, native_root, cpu,
                  wall_seconds, output, expected_lease, inputs=(), cleanup_seconds=3):
    """Return an immutable coordinator-owned spec; does not launch or write."""
    return dict(schemaVersion=SCHEMA, source=ref(__file__), request=request,
        lease=lease, python=python, runner=runner, stage=stage,
        nativeRoot=str(native_root), cpu=cpu, threads=1,
        wallSeconds=wall_seconds, cleanupSeconds=cleanup_seconds,
        output=str(output), expectedLease=expected_lease, inputs=list(inputs))


def _checked_spec(spec_ref, guard=lambda: None):
    if Path(spec_ref['path']).stat().st_size > 256*1024:
        raise ValueError('invocation spec exceeds 256 KiB')
    return _checked(spec_ref, guard)


def validate(spec_ref, guard=lambda: None, execution_inputs=True):
    path = _checked_spec(spec_ref, guard)
    value = json.loads(path.read_text())
    keys = {'schemaVersion','source','request','lease','python','runner','stage',
            'nativeRoot','cpu','threads','wallSeconds','cleanupSeconds','output',
            'expectedLease','inputs'}
    if set(value) != keys or value['schemaVersion'] != SCHEMA:
        raise ValueError('exact invocation specification required')
    if value['source'] != ref(__file__):
        raise ValueError('supervisor implementation differs')
    if type(value['cpu']) is not int or value['cpu'] < 0 or value['threads'] != 1:
        raise ValueError('one allocated CPU/thread required')
    if not isinstance(value['stage'], str) or not re.fullmatch('[a-z][a-z0-9-]*', value['stage']):
        raise ValueError('invalid stage')
    wall = _number(value['wallSeconds'], 'whole wall bound')
    cleanup = _number(value['cleanupSeconds'], 'cleanup bound')
    if cleanup < .3 or wall <= cleanup+.2:
        raise ValueError('cleanup reserve must fit whole wall bound')
    for key in ('nativeRoot','output'):
        if not Path(value[key]).is_absolute() or Path(value[key]).is_symlink():
            raise ValueError('absolute invocation paths required')
    native, output = Path(value['nativeRoot']), Path(value['output'])
    if native == output or native in output.parents or output in native.parents:
        raise ValueError('supervisor output must be separate from native output')
    if not isinstance(value['inputs'], list):
        raise ValueError('frozen input list required')
    for entry in [value[k] for k in ('source','request','lease','python','runner')]+value['inputs']:
        if (not isinstance(entry,dict) or set(entry) != {'path','sha256'}
            or not Path(entry['path']).is_absolute() or not re.fullmatch('[0-9a-f]{64}',entry['sha256'])):
            raise ValueError('invalid frozen execution identity')
        if execution_inputs:
            _checked(entry, guard)
    if execution_inputs and json.loads(_checked(value['lease'], guard).read_text()) != value['expectedLease']:
        raise ValueError('exact producer-specific owner lease differs')
    if not isinstance(value['expectedLease'], dict):
        raise ValueError('owner lease object required')
    # Producer schemas differ; keep their object unchanged. The coordinator
    # freezes its semantic validation; actual affinity is independently checked.
    if (type(value['expectedLease'].get('cpu')) is not int
        or value['expectedLease'].get('cpu') != value['cpu']
        or value['expectedLease'].get('threads') != 1):
        raise ValueError('owner lease CPU/thread differs')
    argv = [value['python']['path'], value['runner']['path'], '_controller',
            value['stage'], value['request']['path'], value['request']['sha256'],
            value['lease']['path'], value['lease']['sha256'], value['nativeRoot']]
    return value, argv


def stats():
    """pid -> parent/group/start ticks; zombies are absent from live evidence."""
    out = {}
    # scandir propagates directory permission/read errors; glob may hide them.
    for entry in os.scandir('/proc'):
        if not entry.name.isdecimal():
            continue
        path = Path(entry.path)/'stat'
        try:
            fields = path.read_text().rsplit(')', 1)[1].split()
            if fields[0] != 'Z':
                out[int(path.parent.name)] = (int(fields[1]), int(fields[2]), fields[19])
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ESRCH):
                raise
    return out


def _identity(pid):
    try:
        f = Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
        return dict(pid=pid,parentPid=int(f[1]),pgid=int(f[2]),startTicks=f[19]),f[0]
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ESRCH):
            raise
        return None,None


def _children(pid):
    children = []
    try:
        for task in os.scandir('/proc/'+str(pid)+'/task'):
            try:
                children.extend(int(x) for x in (Path(task.path)/'children').read_text().split())
            except OSError as exc:
                if exc.errno not in (errno.ENOENT, errno.ESRCH):
                    raise
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ESRCH):
            raise
    return children


def owned_stats(known):
    """Walk kernel children lists, including subreaper-adopted detached orphans."""
    pending = [os.getpid()]+list(known); seen = set(); state = {}
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        item, kind = _identity(pid)
        if item is not None and kind != 'Z':
            state[pid] = (item['parentPid'],item['pgid'],item['startTicks'])
        pending.extend(_children(pid))
    return state


def _subreaper(enabled):
    libc = ctypes.CDLL(None, use_errno=True)
    previous = ctypes.c_int()
    if libc.prctl(37, ctypes.byref(previous), 0, 0, 0):
        raise OSError(ctypes.get_errno(), 'GET_CHILD_SUBREAPER')
    if libc.prctl(36, int(enabled), 0, 0, 0):
        raise OSError(ctypes.get_errno(), 'SET_CHILD_SUBREAPER')
    return previous.value


def _discover(known, state):
    live = {p for p, item in known.items() if p in state and state[p][2] == item['startTicks']}
    live.add(os.getpid())  # Detached orphans are adopted by this subreaper.
    while True:
        added = {p for p, item in state.items() if item[0] in live}-live
        if not added:
            break
        live |= added
    for pid in live-{os.getpid()}:
        if pid not in known:
            parent, group, ticks = state[pid]
            known[pid] = dict(pid=pid, parentPid=parent, pgid=group, startTicks=ticks)
    return live-{os.getpid()}


def _signal_owned(known, state, sig):
    state = stats()  # Full group-membership check only when actually signaling.
    live = {p for p,item in known.items() if p in state and state[p][2] == item['startTicks']}
    groups = {state[p][1] for p in live}
    own_group = os.getpgrp()
    for group in groups:
        members = {p for p,item in state.items() if item[1] == group}
        if group != own_group and members <= live:
            try:
                os.killpg(group, sig)
            except ProcessLookupError:
                pass
        else:  # Never signal a group containing an unrelated process or self.
            for pid in members & live:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass


def run(spec_ref, started=None):
    """Supervise one invocation; no retry and no deadline reset between phases."""
    started = SCRIPT_STARTED if started is None else started
    cancelled = []
    def stop(sig, frame):
        cancelled.append(sig)
    previous_handlers = {sig:signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    for sig in previous_handlers:
        signal.signal(sig, stop)
    value = None; process = None; known = {}; prior_reaper = None; output_created = False
    term_at = None; killed = False; inputs_ok = False; error = None
    monitor_cpu = 0.; monitor_polls = 0
    status = 'FAILED'; phase = 'preflight'; timings = {}
    def elapsed():
        return time.monotonic()-started
    def guard():
        if cancelled:
            raise InterruptedError('invocation cancelled')
        if value is not None and elapsed() >= value['wallSeconds']-.1:
            raise TimeoutError('whole invocation deadline')
    try:
        # Authenticate the spec once, then use its bound while hashing all refs.
        spec_path = _checked_spec(spec_ref, guard)
        value = json.loads(spec_path.read_text())
        _number(value.get('wallSeconds'), 'whole wall bound')
        value, argv = validate(spec_ref, guard)
        guard()
        if elapsed() >= value['wallSeconds']-value['cleanupSeconds']:
            raise TimeoutError('no controller budget remains after preflight')
        if sorted(os.sched_getaffinity(0)) != [value['cpu']]:
            raise ValueError('actual singleton affinity differs')
        output = Path(value['output']); output.mkdir(exist_ok=False); output_created = True
        if Path(value['nativeRoot']).exists():
            raise ValueError('native output already exists; retry forbidden')
        log = output/'controller.log'
        # This must be a dedicated supervisor process, never an app parent with
        # unrelated children that a subreaper could otherwise adopt and signal.
        if _children(os.getpid()):
            raise ValueError('supervisor requires an exclusive child-free process')
        prior_reaper = _subreaper(True)
        oldmask = signal.pthread_sigmask(signal.SIG_BLOCK, set(previous_handlers))
        try:
            with log.open('xb') as stream:
                if cancelled or signal.sigpending().intersection(previous_handlers):
                    raise InterruptedError('pending cancellation before controller spawn')
                guard()
                if elapsed() >= value['wallSeconds']-value['cleanupSeconds']:
                    raise TimeoutError('controller spawn cleanup reserve')
                process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stream,
                    stderr=subprocess.STDOUT, start_new_session=True,
                    preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, oldmask),
                    env={'PATH':'/usr/bin:/bin','LC_ALL':'C','PYTHONNOUSERSITE':'1',
                         'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1'})
            identity, _ = _identity(process.pid)  # Unreaped zombie still has a stable start tick.
            if identity is None:
                raise RuntimeError('missing controller identity after spawn')
            known[process.pid] = identity
            controller = dict(known[process.pid], argv=argv, launchAffinity=sorted(os.sched_getaffinity(process.pid)))
            write_new(output/'start.json', dict(spec=spec_ref, supervisor=os.getpid(),
                controller=controller, startedMonotonic=started, boundSeconds=value['wallSeconds']))
        finally:
            # Pending TERM/INT is delivered while our cancellation handler lives.
            signal.pthread_sigmask(signal.SIG_SETMASK, oldmask)
        timings['preflightSeconds'] = elapsed()
        phase = 'controller'; child_started = time.monotonic()
        while True:
            poll_cpu = time.process_time()
            state = owned_stats(known); live = _discover(known, state)
            monitor_cpu += time.process_time()-poll_cpu; monitor_polls += 1
            code = process.poll()
            due = elapsed() >= value['wallSeconds']-value['cleanupSeconds']
            orphaned = code is not None and bool(live)
            if term_at is None and (cancelled or due or orphaned):
                term_at = time.monotonic()
                _signal_owned(known, state, signal.SIGTERM)
                status = 'CANCELLED' if cancelled else ('TIMED_OUT' if due else 'FAILED')
                error = 'cancelled' if cancelled else ('whole invocation deadline' if due else 'controller left live descendants')
            kill_due = term_at is not None and (time.monotonic()-term_at >= value['cleanupSeconds']-.2 or elapsed() >= value['wallSeconds']-.2)
            if kill_due:
                _signal_owned(known, state, signal.SIGKILL); killed = True
            if code is not None and not live:
                break
            if elapsed() >= value['wallSeconds']:
                raise TimeoutError('owned cleanup exceeded whole bound')
            time.sleep(min(POLL_SECONDS, max(.005, value['wallSeconds']-elapsed())))
        timings['controllerSeconds'] = time.monotonic()-child_started
        phase = 'postflight'; post = time.monotonic()
        validate(spec_ref, guard)
        inputs_ok = True
        timings['postflightSeconds'] = time.monotonic()-post
        if term_at is None:
            status = 'SUCCESS' if process.returncode == 0 else 'FAILED'
            if status != 'SUCCESS':
                error = 'controller exited nonzero'
    except BaseException as exc:
        error = type(exc).__name__+': '+str(exc)
        status = 'CANCELLED' if cancelled else ('TIMED_OUT' if isinstance(exc, TimeoutError) else 'FAILED')
    finally:
        cleanup_start = time.monotonic()
        if process is not None:
            # Cleanup runs even when exceptions occur between spawn and registration.
            if process.pid not in known:
                # Held Popen owns this newly created private session. Registration
                # failure must not hide a leader-exits/stubborn-child group.
                try: os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError: pass
                until = min(started+value['wallSeconds']-.2, time.monotonic()+value['cleanupSeconds']-.2)
                while process.poll() is None and time.monotonic() < until:
                    time.sleep(.02)
                try: os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError: pass
                killed = True
                try: process.wait(timeout=max(.001,min(.19,started+value['wallSeconds']-time.monotonic())))
                except subprocess.TimeoutExpired:
                    status='FAILED';error='unregistered controller actual wait unavailable'
            state = owned_stats(known); _discover(known, state)
            if any(p in state and state[p][2] == item['startTicks'] for p,item in known.items()):
                _signal_owned(known, state, signal.SIGTERM)
                limit = min(started+value['wallSeconds'], cleanup_start+value['cleanupSeconds'])
                while time.monotonic() < limit:
                    state = owned_stats(known); live = _discover(known, state)
                    if not live:
                        break
                    if time.monotonic() >= limit-.2:
                        _signal_owned(known, state, signal.SIGKILL); killed = True
                    process.poll()
                    time.sleep(.02)
            state = owned_stats(known); live = _discover(known, state)
            if live:
                _signal_owned(known, state, signal.SIGKILL); killed = True
            process.poll()
            # Reap adopted zombies after Popen has reaped its own controller.
            if process.returncode is not None:
                while True:
                    try:
                        pid, _ = os.waitpid(-1, os.WNOHANG)
                        if not pid:
                            break
                    except ChildProcessError:
                        break
        state = stats()
        if process is not None:
            _discover(known, state)
        groups = sorted({item['pgid'] for item in known.values()})
        members = {str(g):sorted(p for p,item in state.items() if item[1] == g) for g in groups}
        live_ids = [p for p,item in known.items() if p in state and state[p][2] == item['startTicks']]
        if live_ids or any(members.values()):
            status = 'FAILED'; error = 'owned process cleanup incomplete'
        if prior_reaper is not None:
            _subreaper(prior_reaper)
        timings['cleanupSeconds'] = time.monotonic()-cleanup_start
        timings['monitorCpuSeconds'] = monitor_cpu
        timings['monitorPolls'] = monitor_polls
    try:
        result = dict(schemaVersion=RESULT, spec=spec_ref, status=status, error=error,
            phase=phase, inputsUnchanged=inputs_ok, timings=timings,
            controller=locals().get('controller'), exitCode=process.returncode if process else None,
            descendants=sorted(known.values(), key=lambda x:x['pid']), groups=groups,
            liveMembers=members, liveIdentities=live_ids, groupAbsent=not live_ids and not any(members.values()),
            cancelledSignals=cancelled, termSent=term_at is not None, killSent=killed)
        if output_created:
            output = Path(value['output'])
            if (output/'controller.log').exists():
                try:
                    result['log'] = ref(output/'controller.log', guard)
                except (TimeoutError, InterruptedError) as exc:
                    result['status'] = 'CANCELLED' if cancelled else 'TIMED_OUT'
                    result['error'] = str(exc)
                    result['logUnavailable'] = 'evidence hashing exceeded whole deadline'
            if (output/'start.json').exists():
                result['start'] = ref(output/'start.json')
            timings['totalSeconds'] = elapsed()  # After streamed evidence hashing.
            result_ref = write_new(output/'result.json', result)
            # Completion follows result serialization/hash; no phase resets the timer.
            completion = dict(schemaVersion='acg.fresh-invocation-completion.v1',
                spec=spec_ref, result=result_ref, status=result['status'], totalSeconds=elapsed())
            if completion['totalSeconds'] >= value['wallSeconds']:
                completion['status'] = 'TIMED_OUT'
            completion_ref = write_new(output/'completion.json', completion)
            if result['status'] == 'SUCCESS':
                guard()  # External watchdog also covers blocking filesystem I/O edges.
            return completion_ref
        raise RuntimeError('invocation preflight failed before output creation: '+str(error))
    
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)


def _verify(spec_ref, result_ref, supervisor_exit, success):
    """Parent-owned Popen witness is mandatory, never caller-supplied authority.

    The parent starts its clock before launch, observes actual wait/cleanup, and
    binds this witness into its dispatch receipt. It covers final seal I/O and
    supervisor SIGKILL edges that a self-written completion cannot attest.
    """
    value, argv = validate(spec_ref, execution_inputs=success)
    expected = [value['python']['path'],str(Path(__file__).absolute()),spec_ref['path'],spec_ref['sha256']]
    keys = {'argv','exitCode','elapsedSeconds','timedOut','cancelled','groupAbsent'}
    if (not isinstance(supervisor_exit,dict) or set(supervisor_exit) != keys
        or supervisor_exit['argv'] != expected
        or isinstance(supervisor_exit['exitCode'],bool) or not isinstance(supervisor_exit['exitCode'],int)
        or not isinstance(supervisor_exit['timedOut'],bool) or not isinstance(supervisor_exit['cancelled'],bool)
        or supervisor_exit['groupAbsent'] is not True
        or (success and (supervisor_exit['exitCode'] != 0 or supervisor_exit['timedOut'] or supervisor_exit['cancelled']))):
        raise ValueError('clean parent-owned supervisor exit witness required')
    observed = supervisor_exit['elapsedSeconds']
    if (isinstance(observed,bool) or not isinstance(observed,(float,int))
        or not math.isfinite(observed) or observed < 0 or (success and observed > value['wallSeconds'])):
        raise ValueError('parent observed invocation deadline exceeded')
    completion_path = _checked(result_ref)
    if completion_path != Path(value['output'])/'completion.json':
        raise ValueError('foreign invocation completion')
    completion = json.loads(completion_path.read_text())
    if (completion.get('schemaVersion') != 'acg.fresh-invocation-completion.v1'
        or completion.get('spec') != spec_ref
        or completion.get('status') not in ('SUCCESS','FAILED','TIMED_OUT','CANCELLED')
        or (success and completion['status'] != 'SUCCESS')):
        raise ValueError('invocation completion did not succeed')
    complete_seconds = completion.get('totalSeconds')
    if (isinstance(complete_seconds,bool) or not isinstance(complete_seconds,(float,int))
        or not math.isfinite(complete_seconds) or complete_seconds < 0
        or (success and complete_seconds > value['wallSeconds'])):
        raise ValueError('completion exceeds whole invocation bound')
    result_path = _checked(completion['result'])
    if result_path != Path(value['output'])/'result.json':
        raise ValueError('foreign supervisor result')
    result = json.loads(result_path.read_text())
    if (result.get('schemaVersion') != RESULT or result.get('spec') != spec_ref
        or result.get('status') not in ('SUCCESS','FAILED','TIMED_OUT','CANCELLED')
        or result.get('groupAbsent') is not True or result.get('liveIdentities') != []
        or (success and (result.get('status') != 'SUCCESS' or result.get('inputsUnchanged') is not True
            or result.get('exitCode') != 0 or result.get('cancelledSignals') != []
            or result.get('termSent') is not False or result.get('killSent') is not False))):
        raise ValueError('invocation did not complete cleanly')
    controller = result['controller']
    start_path = _checked(result['start'])
    start = json.loads(start_path.read_text())
    if (start_path != Path(value['output'])/'start.json' or start['spec'] != spec_ref
        or start['controller'] != controller or start['boundSeconds'] != value['wallSeconds']):
        raise ValueError('controller start witness differs')
    identities = result['descendants']
    if (not any(x == {k:controller[k] for k in ('pid','parentPid','pgid','startTicks')} for x in identities)
        or result['groups'] != sorted({x['pgid'] for x in identities})
        or result['liveMembers'] != {str(g):[] for g in result['groups']}):
        raise ValueError('owned descendant/group inventory differs')
    if (controller['argv'] != argv or controller['pgid'] != controller['pid']
        or controller['launchAffinity'] != [value['cpu']]
        or not isinstance(controller['startTicks'], str) or not controller['startTicks'].isdigit()):
        raise ValueError('controller identity/argv/affinity differs')
    total = result['timings']['totalSeconds']
    if (isinstance(total, bool) or not isinstance(total,(int,float)) or not math.isfinite(total)
        or not 0 <= total <= complete_seconds or (success and complete_seconds > value['wallSeconds'])):
        raise ValueError('whole invocation bound exceeded')
    state = stats()
    if any(p in state and state[p][2] == item['startTicks'] for item in result['descendants'] for p in [item['pid']]):
        raise ValueError('owned identity still live')
    if any(item[1] in result['groups'] for item in state.values()):
        raise ValueError('owned process group still live')
    if 'log' in result:
        if _checked(result['log']) != Path(value['output'])/'controller.log':
            raise ValueError('foreign controller log')
    elif success or result.get('logUnavailable') != 'evidence hashing exceeded whole deadline':
        raise ValueError('controller log evidence absent')
    return result


def verify(spec_ref, completion_ref, supervisor_exit):
    """Strict success gate: unchanged inputs, exit zero, bounded whole invocation."""
    return _verify(spec_ref, completion_ref, supervisor_exit, True)


def verify_cleanup(spec_ref, completion_ref, supervisor_exit):
    """Cleanup only; never stage success or successor authority.

    The immutable original spec/start identities survive execution-input drift.
    Actual parent exit/cleanup and fresh OS absence remain mandatory. Deadline,
    cancellation and input-integrity failures are retained in the returned result.
    A killed supervisor without its complete seal cannot use this boundary.
    """
    return _verify(spec_ref, completion_ref, supervisor_exit, False)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('SPEC SPEC_SHA')
    result_ref = run(dict(path=sys.argv[1], sha256=sys.argv[2]), started=SCRIPT_STARTED)
    result = json.loads(_checked(result_ref).read_text())
    print(json.dumps(dict(completion=result_ref, status=result['status'])), flush=True)
    if result['status'] != 'SUCCESS':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
