"""Pure lifecycle/binding tests; intercepted producers are NOT flow evidence."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof


def artifact(path, text='input'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{}' if text == 'input' and path.suffix == '.json' else text)
    return proof.reference(path)


@pytest.fixture
def setup(tmp_path):
    common = {k: artifact(tmp_path / (k + ('.sdc' if k == 'sdc' else '.tcl' if k == 'rc' else '.json')))
              for k in proof.COMMON_REFS}
    common.update(rtl=[artifact(tmp_path / 'top.sv', 'module top; endmodule')], top='top')
    tool = artifact(tmp_path / 'dummy-openroad')
    tools = dict(schemaVersion='acg.fresh-mapping-toolchain.v1', flowRoot=str(tmp_path),
        flowInventory={}, make=tool, yosys=tool, abc=tool, python=tool, openroad=tool,
        runtimeRefs=[], abcLoadSource=tool)
    common['toolchain'] = artifact(tmp_path / 'toolchain.json', json.dumps(tools))
    catalog = artifact(tmp_path / 'contacts.json', '{}')
    common['physicalSupport'] = artifact(tmp_path / 'physicalSupport.json', json.dumps(dict(
        schemaVersion='acg.fresh-physical-support.v1', contactCatalog=catalog)))
    branches = {b: dict(liberty=artifact(tmp_path / (b + '.lib')),
                        lef=artifact(tmp_path / (b + '.lef'))) for b in proof.BRANCHES}
    r = flow.create_recipe(common, branches, tmp_path / 'recipe.json')
    run = flow.create_run(r, tmp_path / 'run')
    return SimpleNamespace(common=common, branches=branches, recipe=r, run=run,
                           root=tmp_path / 'run', tmp=tmp_path)


def effective(s):
    return dict(setRC=s.common['rc'], openroad=proof.read(s.common['toolchain'])['openroad'], branches={b: dict(
        library=s.branches[b]['liberty'], lefs=[s.branches[b]['lef']], additionalLefs=[],
        manifest=dict(branch=b, renderedSdc=s.common['sdc'],
                      activity=dict(policy=s.common['activity']))) for b in proof.BRANCHES})


def test_fresh_run_cannot_skip_first_stage_or_publish_final(setup):
    s = setup
    with pytest.raises((ValueError, FileNotFoundError, NotImplementedError)):
        flow.prepare_stage(s.run, 'initial-placement')
    with pytest.raises((ValueError, FileNotFoundError, NotImplementedError)):
        flow.verify_final(s.run)
    with pytest.raises(FileExistsError):
        flow.create_run(s.recipe, s.root)


@pytest.mark.parametrize('branch_key', ['checkpoint', 'script', 'sdc', 'reservation'])
def test_exact_two_substitutions_no_checkpoint_input(setup, branch_key):
    s = setup
    bad = copy.deepcopy(s.branches)
    bad['treatment'][branch_key] = s.common['sdc']
    with pytest.raises(ValueError, match='exactly Liberty'):
        flow.create_recipe(s.common, bad, s.tmp / 'bad.json')


@pytest.mark.parametrize('key', ['sdc', 'rc', 'activity', 'case'])
def test_common_byte_mutation_invalidates_run(setup, key):
    s = setup
    Path(s.common[key]['path']).write_text('changed')
    with pytest.raises(ValueError, match='bytes changed'):
        flow.context(s.run)


@pytest.mark.parametrize('field', ['policy', 'stageOrder', 'helperClosure', 'bounds'])
def test_resigned_recipe_cannot_override_pinned_contract(setup, field):
    s = setup
    recipe = proof.read(s.recipe)
    if field == 'policy':
        recipe[field]['repair']['maxFanout'] = 21
    elif field == 'stageOrder':
        recipe[field].reverse()
    elif field == 'helperClosure':
        recipe[field] = []
    else:
        recipe[field]['floorplan']['threads'] = 2
    recipe['commonLockSha256'] = proof.digest(proof.lock_value(recipe))
    bad = flow.write_new(s.tmp / ('bad-' + field + '.json'), recipe)
    with pytest.raises(ValueError, match='recipe/policy/helper'):
        proof.validate_recipe(bad)


def test_common_lock_excludes_only_branch_library_bytes(setup):
    s = setup
    other = copy.deepcopy(s.branches)
    other['treatment']['liberty'] = artifact(s.tmp / 'other.lib')
    second = flow.create_recipe(s.common, other, s.tmp / 'second.json')
    assert proof.read(second)['commonLockSha256'] == proof.read(s.recipe)['commonLockSha256']
    assert second['sha256'] != s.recipe['sha256']


def test_cancelled_fresh_run_has_no_dispatch(setup):
    assert flow.request_cancel(setup.run, 'user cancellation')['status'] == 'CANCELLED_CLEAN'
    with pytest.raises(RuntimeError, match='cancellation'):
        flow.prepare_stage(setup.run, 'rtl-map')


@pytest.fixture
def intercepted(setup, monkeypatch):
    """Intercept preparation only; this creates no native or scientific evidence."""
    s = setup
    previous = dict(producerRequest=artifact(s.root / 'test-upstream-request.json', '{}'),
                    producerReceipt=artifact(s.root / 'test-upstream-receipt.json', '{}'))
    s.previous_ref = flow.write_new(s.root / 'test-upstream-verified.json', previous)
    monkeypatch.setattr(flow, 'predecessor', lambda run, stage: s.previous_ref)
    s.effective = effective(s)
    def prepare(stage_input, output):
        identity = proof.read(stage_input)
        assert identity['predecessor'] == s.previous_ref
        Path(output).parent.mkdir(exist_ok=False)
        return flow.write_new(output, dict(stageInput=stage_input, predecessor=s.previous_ref,
            repairRequest=previous['producerRequest'], repairReceipt=previous['producerReceipt'],
            bounds=proof.BOUNDS['floorplan']))
    fake = SimpleNamespace(BOUNDS=proof.BOUNDS['floorplan'], prepare=prepare)
    monkeypatch.setattr(proof, 'producer', lambda stage: fake)
    s.intent = flow.prepare_stage(s.run, 'floorplan')
    return s


def test_preparation_is_idempotent_and_does_not_publish(intercepted):
    s = intercepted
    assert flow.prepare_stage(s.run, 'floorplan') == s.intent
    assert not (flow.stage_path(s.root, 'floorplan') / 'verified.json').exists()
    assert not (flow.stage_path(s.root, 'floorplan') / 'native').exists()


@pytest.mark.parametrize('field', ['library', 'lefs', 'additionalLefs', 'sdc', 'rc', 'runtime'])
def test_native_effective_contract_is_not_just_pass(intercepted, field):
    s = intercepted
    if field == 'runtime': s.effective['openroad'] = s.common['sdc']
    elif field == 'rc': s.effective['setRC'] = s.common['sdc']
    elif field == 'sdc': s.effective['branches']['treatment']['manifest']['renderedSdc'] = s.common['rc']
    else:
        s.effective['branches']['treatment'][field] = (s.branches['reference']['liberty']
            if field == 'library' else [s.branches['reference']['lef']])
    with pytest.raises(ValueError):
        proof.bind_effective(proof.read(s.recipe), s.effective, 'floorplan')


def test_crossrun_intent_rejected(intercepted):
    s = intercepted
    other = flow.create_run(s.recipe, s.tmp / 'other-run')
    target = flow.stage_path(s.tmp / 'other-run', 'floorplan')
    target.mkdir()
    (target / 'intent.json').write_bytes(Path(s.intent['path']).read_bytes())
    with pytest.raises(ValueError, match='cross-run'):
        flow.prepare_stage(other, 'floorplan')


def test_predecessor_request_injection_rejected(intercepted):
    s = intercepted
    intent = proof.read(s.intent)
    path = Path(intent['producerRequest']['path'])
    request = json.loads(path.read_text())
    request['repairRequest'] = artifact(s.tmp / 'historical-request.json', '{}')
    path.write_text(json.dumps(request))
    intent['producerRequest'] = proof.reference(path)
    Path(s.intent['path']).write_text(json.dumps(intent))
    with pytest.raises(ValueError, match='different predecessor'):
        flow.prepare_stage(s.run, 'floorplan')


def test_changed_predecessor_seal_is_not_idempotent(intercepted, monkeypatch):
    s = intercepted
    changed = flow.write_new(s.root / 'changed-predecessor.json', proof.read(s.previous_ref))
    monkeypatch.setattr(flow, 'predecessor', lambda *args: changed)
    with pytest.raises(ValueError, match='predecessor intent'):
        flow.prepare_stage(s.run, 'floorplan')


@pytest.mark.parametrize('kind', ['outside', 'other-branch', 'missing-branch'])
def test_native_pair_requires_two_owned_checkpoints(intercepted, monkeypatch, kind):
    s = intercepted
    root = flow.stage_path(s.root, 'floorplan') / 'native'
    outputs = {b: dict(checkpoint=artifact(root / b / 'out.odb')) for b in proof.BRANCHES}
    if kind == 'outside': outputs['reference']['checkpoint'] = artifact(s.tmp / 'other.odb')
    elif kind == 'other-branch': outputs['reference']['checkpoint'] = outputs['treatment']['checkpoint']
    else: del outputs['treatment']
    monkeypatch.setattr(proof, 'verify_producer', lambda *args: (s.effective, outputs))
    with pytest.raises(ValueError):
        proof.verify_native('floorplan', proof.read(s.recipe), {}, {}, root)


def test_current_adapter_receives_stage_input_and_exact_output(setup, monkeypatch):
    s = setup
    identity = flow.identity(s.run, 'placement', None)
    stage_input = flow.write_new(s.root / 'adapter-input.json', identity)
    output = s.root / 'adapter' / 'request.json'
    seen = []
    def prepare(ref, path):
        seen.append((ref, path))
        Path(path).parent.mkdir()
        return flow.write_new(path, dict(stageInput=ref))
    monkeypatch.setattr(proof, 'producer', lambda stage: SimpleNamespace(prepare=prepare))
    result = proof.prepare_producer('placement', proof.read(s.recipe), None, output, stage_input)
    assert seen == [(stage_input, output)] and proof.read(result)['stageInput'] == stage_input


def test_final_does_not_admit_structural_or_mock_completion(setup, monkeypatch):
    monkeypatch.setattr(flow, 'verify_stage', lambda *args: dict(status='PASS', eligibleForPpa=True))
    with pytest.raises(NotImplementedError, match='full-chain'):
        flow.verify_final(setup.run)


def test_closure_graph_cache_rehashes_and_discovers_new_imports(tmp_path, monkeypatch):
    # Cache is an optimization of graph discovery, never cached byte authority.
    base = tmp_path / 'helpers'
    base.mkdir()
    source = base / 'paired_stage_provenance_v1.py'
    source.write_text('import child\n')
    (base / 'paired_staged_flow_v1.py').write_text('import child\n')
    child = base / 'child.py'
    child.write_text('VALUE=1\n')
    (base / 'adapter.py').write_text('import child\n')
    (tmp_path / 'dtco').mkdir()
    (tmp_path / 'dtco' / 'scan_libchar.py').write_text('VALUE=1\n')
    monkeypatch.setattr(proof, '__file__', str(source))
    monkeypatch.setattr(proof, 'ADAPTERS', {'floorplan': 'adapter'})
    monkeypatch.setattr(proof, '_CLOSURE_CACHE', None)
    first = proof.helper_closure()
    assert first == proof.helper_closure()
    child.write_text('import new_child\nVALUE=2\n')
    (base / 'new_child.py').write_text('VALUE=3\n')
    second = proof.helper_closure()
    assert first != second
    assert str(base / 'new_child.py') in {r['path'] for r in second}


def test_future_first_stage_adapter_receives_null_predecessor_and_immutable_input(setup, monkeypatch):
    s = setup
    identity = flow.identity(s.run, 'rtl-map', None)
    stage_input = flow.write_new(s.root / 'first-stage-input.json', identity)
    seen = []
    def prepare(intent_ref, output):
        assert proof.read(intent_ref)['predecessor'] is None
        seen.append(intent_ref)
        Path(output).mkdir(exist_ok=True)
        return flow.write_new(Path(output) / 'request.json', dict(intent=intent_ref, status='PREPARED_NOT_EXECUTED'))
    monkeypatch.setattr(proof, 'producer', lambda stage: SimpleNamespace(prepare=prepare))
    result = proof.prepare_producer('rtl-map', proof.read(s.recipe), None,
                                   s.root / 'first-prepared' / 'request.json', stage_input)
    assert seen == [stage_input] and proof.read(result)['intent'] == stage_input


def test_shared_support_catalog_bytes_are_locked(setup):
    item=proof.physical_support(setup.common)['contactCatalog']
    Path(item['path']).write_text('{"changed":true}')
    with pytest.raises(ValueError):flow.context(setup.run)


@pytest.mark.parametrize('extra',['reference','treatment','provider','checkpoint'])
def test_shared_support_rejects_branch_or_provider_overrides(setup,extra):
    value=proof.read(setup.common['physicalSupport']);value[extra]='override'
    common=copy.deepcopy(setup.common)
    common['physicalSupport']=artifact(setup.tmp/'bad-support.json',json.dumps(value))
    with pytest.raises(ValueError,match='shared physical support'):
        flow.create_recipe(common,setup.branches,setup.tmp/'bad-recipe.json')
