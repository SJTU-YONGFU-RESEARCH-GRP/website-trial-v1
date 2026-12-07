"""Materialize current-run presentation inputs, never scientific admission.

The coordinator module is trusted application code. Every stage and cleanup is
re-audited before writing; no caller-supplied producer outputs are accepted.
"""
import os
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
    """Write exclusive run-owned artifacts after actual producer/cleanup replay.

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
        output.mkdir(mode=0o700, exist_ok=False)
        lock_ref = _write(output / 'shared-lock.json', lock_bytes, proof)
        if lock_ref['sha256'] != run['commonLockSha256']:
            raise ValueError('materialized common lock digest mismatch')
        branch_refs = {}
        for branch, (result_ref, raw_ref, raw) in records.items():
            sta = _write(output / (branch + '-sta.rpt'), HEADER + raw, proof)
            provenance = dict(schemaVersion='acg.fresh-scientific-materialization-branch.v1',
                run=run_ref, branch=branch, commonLock=lock_ref, stages=stages,
                ppaResult=result_ref, rawClockReport=raw_ref, sta=sta,
                eligibleForFlow=False, eligibleForPpa=False)
            data = (proof.canonical(provenance) + '\n').encode()
            branch_refs[branch] = dict(sta=sta, provenance=_write(
                output / (branch + '-provenance.json'), data, proof),
                ppaResult=result_ref, rawClockReport=raw_ref)
        return dict(sharedLock=lock_ref, branches=branch_refs,
                    eligibleForFlow=False, eligibleForPpa=False)
