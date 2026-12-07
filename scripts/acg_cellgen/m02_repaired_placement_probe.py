"""Capture a sampled Ibex branch after electrical repair and replay placement in isolation."""
import argparse
import fcntl
import re
import subprocess
import tempfile
from pathlib import Path

from m02_architecture_doe import pair_directory

from m02_sampled_routing_recovery import (checked, copy_checkpoint, prepare, read, recovery_path,
                                         ref, run_stage, runtime_environment, save)


def marker(log, tag):
    matches = re.findall(r'(?m)^'+tag+r' (\d+) (\d+)$', log.read_text())
    if len(matches) != 1:
        raise ValueError('Missing or ambiguous native '+tag)
    return tuple(map(int, matches[0]))


def execute(command, environment, attempt, timeout):
    log = attempt/'run.log'
    try:
        run_stage(command, environment, log, timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        save(attempt/'outcome.json', dict(status='timeout' if isinstance(exc,subprocess.TimeoutExpired) else 'failed',
             command=command, timeoutSeconds=timeout, error=str(exc), log=ref(log) if log.exists() else None))
        raise
    return log


def probe(root, seed, side, estimate, placer, timeout):
    plan = prepare(root, seed, 4, True, True)
    recovery = recovery_path(pair_directory(root)/f'seed-{seed}', 4, True, True)
    config = plan['branches'][side]
    branch = recovery/side
    folder = branch/('placement-probe-'+estimate)
    folder.mkdir(exist_ok=True)
    environment = runtime_environment(plan)
    capture_script = Path(__file__).with_name('m02_capture_repaired_placement.tcl').resolve()
    replay_script = Path(__file__).with_name('m02_replay_repaired_placement.tcl').resolve()
    if placer=='free-sites':
        replay_script = Path(__file__).with_name('m02_place_repair_buffers.py').resolve()
    parent_hook = Path(config['effective']['PRE_GLOBAL_ROUTE_TCL'][0])
    identity = dict(plan=ref(recovery/'prepared.json'), side=side, estimate=estimate,
                    sourceHook=ref(parent_hook), captureHook=ref(capture_script))
    with (folder/'capture.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        receipt = folder/'capture.json'
        if not receipt.exists():
            attempt = Path(tempfile.mkdtemp(prefix='capture-', dir=folder))
            work = attempt/'work'
            variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(branch/'work/results')
            results = work/'results'/variant
            results.mkdir(parents=True)
            for key, name in [('database','4_cts.odb'),('constraints','4_cts.sdc')]:
                copy_checkpoint(checked(config[key]), results/name)
            hook = attempt/'probe.tcl'
            hook.write_text(f'source {{{parent_hook}}}\nsource {{{capture_script}}}\n')
            command = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else
                       f'PRE_GLOBAL_ROUTE_TCL={hook}' if arg.startswith('PRE_GLOBAL_ROUTE_TCL=') else arg
                       for arg in config['command']]
            log = execute(command, dict(environment, M02_REPAIR_ESTIMATE=estimate), attempt, timeout)
            count, pad = marker(log, 'M02_REPAIR_CAPTURE')
            lines = log.read_text().splitlines()
            if not all(item in lines for item in ('read_db -hier '+str(results/'4_cts.odb'),
                                                   'read_sdc '+str(results/'4_cts.sdc'), 'repair_design -verbose')):
                raise ValueError('Missing native CTS or electrical repair')
            if ('global_route -start_incremental' in lines) != (estimate=='routing'):
                raise ValueError('Unexpected routed parasitics or capture stage')
            save(receipt, dict(identity=identity, command=command, hook=ref(hook), log=ref(log),
                               database=ref(results/'m02-repaired.odb'), instances=count, padding=pad))
        capture = read(receipt)
        if (capture['identity'] != identity or
                marker(checked(capture['log']),'M02_REPAIR_CAPTURE') != (capture['instances'],capture['padding'])):
            raise ValueError('Different repaired design or repair setting')
        database = checked(capture['database'])
        if not placer:
            return
        replay_id = dict(capture=ref(receipt),script=ref(replay_script),placer=placer)
        verdict = folder/(placer+'-legal.json')
        if verdict.exists():
            old = read(verdict)
            if old['identity']!=replay_id or marker(checked(old['log']),'M02_REPAIR_LEGAL')!=(capture['instances'],)*2:
                raise ValueError('Different verified placement')
            return
        attempt = Path(tempfile.mkdtemp(prefix=placer+'-',dir=folder))
        exe, = config['effective']['OPENROAD_EXE']
        language = ['-python'] if placer=='free-sites' else []
        log = execute([exe,*language,'-threads','4','-no_init','-exit',str(replay_script)], dict(environment,
                  M02_REPAIRED_DB=str(database), M02_PLACER=placer, M02_REPAIR_PADDING=str(capture['padding'])),
                  attempt, timeout)
        if marker(log,'M02_REPAIR_LEGAL')!=(capture['instances'],)*2:
            raise ValueError('Legalization changed the instance count')
        save(verdict, dict(identity=replay_id,log=ref(log),scope='isolated placement only'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample', type=Path)
    parser.add_argument('--seed', type=int, required=True)
    parser.add_argument('--side', choices=('official','research'), required=True)
    parser.add_argument('--estimate', choices=('placement','routing'), required=True)
    parser.add_argument('--placer', choices=('negotiation','diamond','free-sites'))
    parser.add_argument('--timeout', type=int, required=True, help='Seconds per capture or replay')
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error('Expected a positive timeout')
    probe(args.sample.resolve(), args.seed, args.side, args.estimate, args.placer, args.timeout)
