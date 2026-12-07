import json
from contextlib import nullcontext
from types import SimpleNamespace
import pytest
import paired_stage_provenance_v1 as proof
import fresh_scientific_materializer_v1 as m


def fixture(tmp_path):
    root = tmp_path / 'run'; root.mkdir()
    def ref(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
        return proof.reference(path)
    recipe = {'common': {}, 'branches': {}}
    lock = {'locked': 'current'}
    run_ref = ref(root / 'run.json', {'runId': 'current'})
    run = {'commonLockSha256': proof.digest(lock)}
    seals, cleanups = {}, {}
    previous = None
    for i, stage in enumerate(m.STAGES):
        folder = root / ('%02d-' % i + stage); folder.mkdir()
        request = ref(folder / 'request.json', {'stage': stage})
        receipt = ref(folder / 'receipt.json', {'stage': stage})
        identity = dict(stage=stage, predecessor=previous)
        actual = dict(identity, status='VERIFIED_PAIR_STAGE', producerRequest=request, producerReceipt=receipt)
        seal = ref(folder / 'verified.json', actual)
        intent = ref(folder / 'intent.json', {})
        dispatch = ref(folder / 'dispatch.json', {})
        terminal = ref(folder / 'terminal.json', {})
        cleanup = dict(schemaVersion='acg.fresh-stage-cleanup.v1', run=run_ref,
            stage=stage, intent=intent, dispatch=dispatch, terminal=terminal,
            native={'ok': True}, supervisor={'ok': True}, status='OWNED_ATTEMPT_CLEAN',
            eligibleForFlow=False, eligibleForPpa=False)
        ref(folder / 'cleanup.json', cleanup)
        seals[stage] = actual; cleanups[stage] = cleanup
        previous = seal
    outputs = {}
    for b in m.BRANCHES:
        raw = root / (b + '-raw.rpt'); raw.write_text('core_clk period_min = 0.59 fmax = 1692.05\n')
        result = ref(root / (b + '-result.json'), {'artifacts': {'clock-min.rpt': proof.reference(raw)}})
        outputs[b] = {'result': result, 'clockMinimum': {'reportTimeScaleSeconds': 1e-9}}
    p = SimpleNamespace(STAGES=m.STAGES, reference=proof.reference, read=proof.read,
        checked=proof.checked, canonical=proof.canonical, digest=proof.digest,
        lock_value=lambda value: lock, verify_producer=lambda *args: ({}, outputs),
        bind_effective=lambda *args: None)
    f = SimpleNamespace(proof=p, context=lambda _: (run, recipe, root),
        locked=lambda _: nullcontext(), cancelled=lambda *args: False,
        stage_path=lambda _, stage: root / ('%02d-' % m.STAGES.index(stage) + stage),
        verify_stage=lambda _, stage: seals[stage],
        identity=lambda _, stage, prev: dict(stage=stage, predecessor=prev),
        verify_cleanup=lambda *args: {'ok': True}, supervisor_cleanup=lambda *args: {'ok': True})
    return run_ref, f, root, seals, outputs


def test_materializes_exact_lock_reports_and_ancestry(tmp_path):
    run, flow, root, seals, outputs = fixture(tmp_path)
    result = m.materialize(run, flow)
    assert result['sharedLock']['sha256'] == flow.context(run)[0]['commonLockSha256']
    assert proof.read(result['sharedLock']) == {'locked': 'current'}
    for branch in m.BRANCHES:
        item = result['branches'][branch]
        assert proof.checked(item['sta']).read_bytes() == m.HEADER + proof.checked(item['rawClockReport']).read_bytes()
        provenance = proof.read(item['provenance'])
        assert [x['stage'] for x in provenance['stages']] == list(m.STAGES)
        assert provenance['ppaResult'] == outputs[branch]['result']
        assert provenance['eligibleForPpa'] is False
    with pytest.raises(FileExistsError): m.materialize(run, flow)


@pytest.mark.parametrize('failure', ['seal', 'cleanup', 'lineage', 'scale', 'branch', 'raw'])
def test_rejects_invalid_inputs_before_creating_output(tmp_path, failure):
    run, flow, root, seals, outputs = fixture(tmp_path)
    if failure == 'seal': seals['cts']['status'] = 'PASS'
    elif failure == 'cleanup': flow.verify_cleanup = lambda *args: {'ok': False}
    elif failure == 'lineage': seals['cts']['predecessor'] = None
    elif failure == 'scale': outputs['reference']['clockMinimum']['reportTimeScaleSeconds'] = 1e-12
    elif failure == 'branch': del outputs['treatment']
    else: proof.checked(proof.read(outputs['reference']['result'])['artifacts']['clock-min.rpt']).write_text('changed')
    with pytest.raises((ValueError, KeyError)): m.materialize(run, flow)
    assert not (root / 'scientific-materialized').exists()
