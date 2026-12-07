import pytest
from pathlib import Path
import fresh_scientific_materializer_v2 as m
from test_fresh_scientific_materializer_v1 import fixture
import paired_stage_provenance_v1 as proof


def test_restart_reaudits_and_reconciles(tmp_path):
    run, flow, root, seals, outputs = fixture(tmp_path)
    first = m.materialize(run, flow)
    assert m.materialize(run, flow) == first
    assert proof.read(first['completion'])['result']['sharedLock'] == first['sharedLock']
    for b in m.BRANCHES:
        assert proof.checked(first['branches'][b]['sta']).read_bytes() == m.HEADER + proof.checked(first['branches'][b]['rawClockReport']).read_bytes()
    seals['cts']['status'] = 'FAILED'
    with pytest.raises(ValueError): m.materialize(run, flow)


def test_interrupted_write_leaves_no_published_partial(tmp_path, monkeypatch):
    run, flow, root, _, _ = fixture(tmp_path)
    original = m._write
    calls = []
    def interrupted(path, data, p):
        calls.append(path)
        if len(calls) == 3: raise RuntimeError('interrupted')
        return original(path, data, p)
    monkeypatch.setattr(m, '_write', interrupted)
    with pytest.raises(RuntimeError): m.materialize(run, flow)
    assert not (root / 'scientific-materialized').exists()
    assert list(root.glob('.scientific-materialized-*'))
    monkeypatch.setattr(m, '_write', original)
    assert proof.checked(m.materialize(run, flow)['completion']).is_file()


@pytest.mark.parametrize('failure', ['bytes', 'extra', 'missing', 'symlink', 'directory', 'completion'])
def test_existing_target_requires_exact_complete_bytes(tmp_path, failure):
    run, flow, root, _, _ = fixture(tmp_path)
    result = m.materialize(run, flow)
    folder = root / 'scientific-materialized'
    target = folder / 'reference-sta.rpt'
    if failure == 'bytes': target.write_bytes(b'X' * target.stat().st_size)
    elif failure == 'extra': (folder / 'extra').write_text('x')
    elif failure == 'missing': target.unlink()
    elif failure == 'symlink':
        target.unlink(); target.symlink_to(root / 'reference-raw.rpt')
    elif failure == 'directory':
        target.unlink(); target.mkdir()
    else: (folder / 'completion.json').write_text('{}')
    with pytest.raises((ValueError, OSError)): m.materialize(run, flow)


def test_atomic_no_replace(tmp_path):
    source = tmp_path / 'source'; source.mkdir(); (source / 'x').write_text('new')
    target = tmp_path / 'target'; target.mkdir()
    with pytest.raises(FileExistsError): m._publish(source, target)
    assert source.exists() and not list(target.iterdir())


def test_crash_after_rename_reconciles(tmp_path, monkeypatch):
    run, flow, root, _, _ = fixture(tmp_path)
    original = m._publish
    def interrupted(source, target):
        original(source, target)
        raise RuntimeError('after rename')
    monkeypatch.setattr(m, '_publish', interrupted)
    with pytest.raises(RuntimeError): m.materialize(run, flow)
    monkeypatch.setattr(m, '_publish', original)
    assert proof.checked(m.materialize(run, flow)['completion']).is_file()
