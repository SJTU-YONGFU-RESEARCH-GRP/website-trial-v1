"""Dedicated CPU11 parent for the frozen supervisor; no caller-supplied witness."""
import time
STARTED = time.monotonic()
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import fresh_invocation_supervisor_v1 as supervisor

FROZEN_SUPERVISOR = '166639362967592fde08a8d5845b633b639086393daf9e95d94ed8434cb3ecc3'
SCHEMA = 'acg.staged-supervisor-transport.v1'
SIGNALS = {signal.SIGTERM, signal.SIGINT, signal.SIGALRM}


def specification(command, lease, python, runner, stage, native_root, output,
                  expected_lease, inputs, wall_seconds, cpu=11):
    value = json.loads(supervisor._checked(command).read_text())
    if (value.get('operation') != 'dispatch_stage'
        or value.get('arguments', {}).get('stage') != stage or cpu != 11):
        raise ValueError('private CPU11 dispatch command required')
    return supervisor.specification(command, lease, python, runner, stage,
        native_root, cpu, wall_seconds, output, expected_lease, inputs)


def command_result(log):
    values = []
    for line in log.splitlines():
        try: value = json.loads(line)
        except (ValueError, TypeError): continue
        if isinstance(value, dict) and value.get('schemaVersion') == 'acg.paired-staged-command-result.v1':
            values.append(value)
    if len(values) != 1:
        raise ValueError('one actual command-result envelope required')
    value = values[0]
    if (set(value) != {'schemaVersion','operation','ok','value'}
        or value['operation'] != 'dispatch_stage' or value['ok'] is not True
        or not isinstance(value['value'], dict)
        or set(value['value']) != {'execution','candidate'}):
        raise ValueError('successful dispatch envelope required')
    return value


def _reap(process):
    process.poll()
    if process.returncode is not None:
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
                if not pid: break
            except ChildProcessError: break


def run(spec_ref, output, started=None):
    started = STARTED if started is None else started
    if supervisor.ref(supervisor.__file__)['sha256'] != FROZEN_SUPERVISOR:
        raise ValueError('frozen supervisor changed')
    spec, _ = supervisor.validate(spec_ref, execution_inputs=False)
    output = Path(output)
    if (not output.is_absolute() or output.exists()
        or any(output == Path(spec[k]) or output in Path(spec[k]).parents
               or Path(spec[k]) in output.parents for k in ('output','nativeRoot'))):
        raise ValueError('fresh separate transport output required')
    if spec['cpu'] != 11 or os.sched_getaffinity(0) != {11}:
        raise ValueError('whole harness must inherit singleton CPU11')
    if supervisor._children(os.getpid()):
        raise ValueError('dedicated child-free transport required')
    output.mkdir()
    argv = [spec['python']['path'], str(Path(supervisor.__file__).absolute()), spec_ref['path'], spec_ref['sha256']]
    handlers = {sig:signal.getsignal(sig) for sig in SIGNALS}
    old_timer = signal.getitimer(signal.ITIMER_REAL)
    if old_timer[0]: raise ValueError('transport requires its own deadline timer')
    cancelled = []; process = None; known = {}; prior = None; error = None
    timed_out = False; result = None; cleanup_result = None; completion = None
    cleanup = False
    def elapsed(): return time.monotonic()-started
    def stop(sig, frame):
        nonlocal timed_out
        if sig == signal.SIGALRM: timed_out = True
        else: cancelled.append(sig)
        # Same protected-handler pattern as fresh_native_lifecycle_v1:
        # pending signals are recorded, never raised, while cleanup is active.
        if not cleanup:
            raise TimeoutError('transport deadline') if sig == signal.SIGALRM else InterruptedError('transport cancelled')
    def guard():
        if elapsed() >= spec['wallSeconds']-.05: raise TimeoutError('transport deadline')
    for sig in SIGNALS: signal.signal(sig, stop)
    try:
        guard()
        signal.setitimer(signal.ITIMER_REAL, max(.001,spec['wallSeconds']-elapsed()-.05))
        prior = supervisor._subreaper(True)
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        try:
            with (output/'supervisor.log').open('xb') as stream:
                process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stream,
                    stderr=subprocess.STDOUT, start_new_session=True,
                    preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, mask),
                    env={'PATH':'/usr/bin:/bin','LC_ALL':'C','PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1'})
            identity, _ = supervisor._identity(process.pid)
            if identity is None: raise RuntimeError('supervisor identity unavailable')
            known[process.pid] = identity
            supervisor.write_new(output/'start.json', dict(spec=spec_ref,source=supervisor.ref(__file__),
                supervisor=identity,argv=argv,cpu=11,wallSeconds=spec['wallSeconds']))
        finally: signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        while True:
            state = supervisor.owned_stats(known)
            live = supervisor._discover(known, state)
            code = process.poll()
            if code is not None:
                if live: raise RuntimeError('supervisor exited with live descendants')
                break
            if elapsed() >= spec['wallSeconds']-spec['cleanupSeconds']:
                raise TimeoutError('transport cleanup reserve reached')
            time.sleep(supervisor.POLL_SECONDS)
        waited = elapsed()
        state = supervisor.stats()
        groups = {x['pgid'] for x in known.values()}
        absent = not any(x[1] in groups for x in state.values())
        witness = dict(argv=argv,exitCode=code,elapsedSeconds=waited,timedOut=False,
            cancelled=False,groupAbsent=absent)
        completion = supervisor.ref(Path(spec['output'])/'completion.json', guard)
        cleanup_result = supervisor.verify_cleanup(spec_ref, completion, witness)
        verified = supervisor.verify(spec_ref, completion, witness)
        log = supervisor._checked(verified['log'])
        if log.stat().st_size > 16*1024*1024: raise ValueError('command log exceeds 16 MiB')
        result = command_result(log.read_text())
        guard()
    except BaseException as exc:
        error = type(exc).__name__+': '+str(exc)
        timed_out = isinstance(exc, TimeoutError)
    finally:
        cleanup = True
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        signal.setitimer(signal.ITIMER_REAL, 0)
        try:
            if process is not None:
                state = supervisor.owned_stats(known); live = supervisor._discover(known,state)
                if live:
                    supervisor._signal_owned(known,state,signal.SIGTERM)
                    limit = min(started+spec['wallSeconds'],time.monotonic()+spec['cleanupSeconds'])
                    while live and time.monotonic()<limit-.2:
                        _reap(process);time.sleep(.02)
                        state=supervisor.owned_stats(known);live=supervisor._discover(known,state)
                    if live: supervisor._signal_owned(known,state,signal.SIGKILL)
                until=time.monotonic()+.15
                while time.monotonic()<until:
                    _reap(process)
                    state=supervisor.owned_stats(known);live=supervisor._discover(known,state)
                    if not live: break
                    time.sleep(.01)
            state=supervisor.stats()
            groups=sorted({x['pgid'] for x in known.values()})
            members={str(g):sorted(p for p,x in state.items() if x[1]==g) for g in groups}
            live_ids=[p for p,x in known.items() if p in state and state[p][2]==x['startTicks']]
            absent=not live_ids and not any(members.values())
            if not absent: error='owned cleanup incomplete';result=None
            if prior is not None:supervisor._subreaper(prior)
            if process is not None:
                witness=dict(argv=argv,exitCode=process.returncode,elapsedSeconds=locals().get('waited',elapsed()),
                    timedOut=timed_out,cancelled=bool(cancelled),groupAbsent=absent)
        finally:
            # Pending signals reach the installed non-raising cleanup handler.
            signal.pthread_sigmask(signal.SIG_SETMASK,mask)
            cleanup = False
    if process is not None:
        witness.update(timedOut=timed_out,cancelled=bool(cancelled))
    if cancelled or timed_out:
        error='transport cancelled' if cancelled else 'transport deadline'
    if error is not None: result=None
    receipt=dict(schemaVersion=SCHEMA,source=supervisor.ref(__file__),spec=spec_ref,
        status='VERIFIED_DISPATCH' if result is not None else 'FAILED',error=error,
        supervisorSource=supervisor.ref(supervisor.__file__),parentObservation=locals().get('witness'),
        start=supervisor.ref(output/'start.json') if (output/'start.json').exists() else None,
        completion=completion,supervisorCleanupVerified=cleanup_result is not None,
        descendants=sorted(known.values(),key=lambda x:x['pid']),groups=groups,liveMembers=members,
        groupAbsent=absent,commandResult=result,elapsedSeconds=elapsed())
    if receipt['elapsedSeconds']>=spec['wallSeconds']:
        receipt['status']='FAILED';receipt['error']='whole transport deadline exceeded';receipt['commandResult']=None
    try:
        signal.setitimer(signal.ITIMER_REAL,max(.001,spec['wallSeconds']-elapsed()-.05))
        receipt_ref=supervisor.write_new(output/'receipt.json',receipt)
        if elapsed()>=spec['wallSeconds']:raise TimeoutError('receipt publication exceeded deadline')
        return receipt_ref,receipt
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        for sig,handler in handlers.items():signal.signal(sig,handler)


def main():
    if len(sys.argv)!=4:raise ValueError('SPEC SHA FRESH_OUTPUT required')
    reference,result=run(dict(path=sys.argv[1],sha256=sys.argv[2]),sys.argv[3],STARTED)
    print(json.dumps(dict(receipt=reference,status=result['status'],commandResult=result['commandResult'])),flush=True)
    if result['status']!='VERIFIED_DISPATCH':raise SystemExit(1)


if __name__=='__main__':main()
