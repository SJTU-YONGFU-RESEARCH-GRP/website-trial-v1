"""Materialize current-run presentation inputs, never scientific admission.

The coordinator module is trusted application code. Every stage and cleanup is
re-audited before writing; no caller-supplied producer outputs are accepted.
"""
import os
import ctypes
import hashlib
import stat
import tempfile
from pathlib import Path

STAGES = ('rtl-map', 'initial-placement', 'repair', 'floorplan', 'placement',
          'cts', 'domain-pg', 'global-route', 'detail-route', 'fill-export',
          'final-gds', 'ppa')
BRANCHES = ('reference', 'treatment')
HEADER = b'finish report_clock_min_period\n'


def _write(path, data, proof):
    with Path(path).open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return proof.reference(path)


def materialize(run_ref, flow):
    """Atomically publish or reconcile exact artifacts after fresh producer replay.

    Returns references only. A separate scientific verifier must re-audit and
    decide eligibility; successful materialization does not confer admission.
    """
    proof = flow.proof
    if tuple(proof.STAGES) != STAGES:
        raise ValueError('unexpected stage inventory')
    run, recipe, root = flow.context(run_ref)
    with flow.locked(root):
        if flow.cancelled(root, run_ref):
            raise ValueError('cancelled run')
        stages = []
        previous = None
        for stage in STAGES:
            folder = flow.stage_path(root, stage)
            seal = proof.reference(folder / 'verified.json')
            cleanup = proof.reference(folder / 'cleanup.json')
            actual = flow.verify_stage(run_ref, stage)
            if proof.read(seal) != actual or actual.get('status') != 'VERIFIED_PAIR_STAGE':
                raise ValueError('stage seal mismatch: ' + stage)
            identity = flow.identity(run_ref, stage, previous)
            if any(actual.get(k) != v for k, v in identity.items()):
                raise ValueError('stage ancestry mismatch: ' + stage)
            native = flow.verify_cleanup(run_ref, stage)
            supervisor = flow.supervisor_cleanup(run_ref, stage)
            expected = dict(schemaVersion='acg.fresh-stage-cleanup.v1',
                run=run_ref, stage=stage, intent=proof.reference(folder / 'intent.json'),
                dispatch=proof.reference(folder / 'dispatch.json'),
                terminal=proof.reference(folder / 'terminal.json'), native=native,
                supervisor=supervisor, status='OWNED_ATTEMPT_CLEAN',
                eligibleForFlow=False, eligibleForPpa=False)
            if proof.read(cleanup) != expected:
                raise ValueError('stage cleanup mismatch: ' + stage)
            stages.append(dict(stage=stage, seal=seal, cleanup=cleanup,
                               producerRequest=actual['producerRequest'],
                               producerReceipt=actual['producerReceipt']))
            previous = seal
        ppa_stage = stages[-1]
        eff, outputs = proof.verify_producer('ppa', ppa_stage['producerRequest'],
                                             ppa_stage['producerReceipt'])
        proof.bind_effective(recipe, eff, 'ppa')
        if set(outputs) != set(BRANCHES):
            raise ValueError('two PPA branches required')
        lock = proof.lock_value(recipe)
        if proof.digest(lock) != run['commonLockSha256']:
            raise ValueError('common lock mismatch')
        lock_bytes = proof.canonical(lock).encode()
        records = {}
        for branch in BRANCHES:
            item = outputs[branch]
            result = proof.read(item['result'])
            raw_ref = result['artifacts']['clock-min.rpt']
            raw = proof.checked(raw_ref).read_bytes()
            if item['clockMinimum']['reportTimeScaleSeconds'] != 1e-9 or not raw:
                raise ValueError('nonempty nanosecond native clock report required')
            records[branch] = (item['result'], raw_ref, raw)
        for record in stages:
            proof.checked(record['seal']); proof.checked(record['cleanup'])
            proof.checked(record['producerRequest']); proof.checked(record['producerReceipt'])
        if flow.context(run_ref) != (run, recipe, root) or flow.cancelled(root, run_ref):
            raise ValueError('run changed during audit')
        for result_ref, raw_ref, raw in records.values():
            proof.checked(result_ref)
            if proof.checked(raw_ref).read_bytes() != raw:
                raise ValueError('native report changed during audit')
        output = root / 'scientific-materialized'
        payloads = {'shared-lock.json': lock_bytes}
        def expected_ref(name):
            return dict(path=str(output / name),
                        sha256=hashlib.sha256(payloads[name]).hexdigest())
        lock_ref = expected_ref('shared-lock.json')
        if lock_ref['sha256'] != run['commonLockSha256']:
            raise ValueError('materialized common lock digest mismatch')
        branch_refs = {}
        for branch, (result_ref, raw_ref, raw) in records.items():
            sta_name = branch + '-sta.rpt'
            payloads[sta_name] = HEADER + raw
            sta = expected_ref(sta_name)
            provenance = dict(schemaVersion='acg.fresh-scientific-materialization-branch.v1',
                run=run_ref, branch=branch, commonLock=lock_ref, stages=stages,
                ppaResult=result_ref, rawClockReport=raw_ref, sta=sta,
                eligibleForFlow=False, eligibleForPpa=False)
            name = branch + '-provenance.json'
            payloads[name] = (proof.canonical(provenance) + '\n').encode()
            branch_refs[branch] = dict(sta=sta, provenance=expected_ref(name),
                ppaResult=result_ref, rawClockReport=raw_ref)
        result = dict(sharedLock=lock_ref, branches=branch_refs,
                      eligibleForFlow=False, eligibleForPpa=False)
        completion = dict(schemaVersion='acg.fresh-scientific-materialization-completion.v2',
            run=run_ref, files={name: expected_ref(name) for name in sorted(payloads)},
            result=result, eligibleForFlow=False, eligibleForPpa=False)
        payloads['completion.json'] = (proof.canonical(completion) + '\n').encode()
        if os.path.lexists(output):
            _verify_directory(output, payloads)
        else:
            staging = Path(tempfile.mkdtemp(prefix='.scientific-materialized-', dir=root))
            # Interrupted staging directories have no authority and are never reused.
            for name, data in payloads.items():
                _write(staging / name, data, proof)
            _fsync_directory(staging)
            _publish(staging, output)
            _fsync_directory(root)
            _verify_directory(output, payloads)
        return dict(result, completion=expected_ref('completion.json'))


def _fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish(staging, output):
    # Linux RENAME_NOREPLACE: atomic publication cannot overwrite any prior target.
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(staging), -100, os.fsencode(output), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(output))


def _verify_directory(output, payloads):
    if not stat.S_ISDIR(output.lstat().st_mode):
        raise ValueError('regular materialization directory required')
    if set(x.name for x in output.iterdir()) != set(payloads):
        raise ValueError('materialization file set differs')
    for name, expected in payloads.items():
        path = output / name
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size != len(expected):
                raise ValueError('materialization file shape differs')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                actual = stream.read(len(expected) + 1)
            after = os.fstat(fd)
            fingerprint = lambda x: (x.st_dev, x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns)
            if actual != expected or fingerprint(before) != fingerprint(after) or fingerprint(path.lstat()) != fingerprint(after):
                raise ValueError('materialization bytes changed')
        finally:
            os.close(fd)
