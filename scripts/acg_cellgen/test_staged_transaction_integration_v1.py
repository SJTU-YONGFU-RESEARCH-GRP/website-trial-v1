import json
import os
from pathlib import Path
import pytest
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow


def fixture(tmp_path,monkeypatch):
    recipe=tmp_path/'recipe.json';recipe.write_text(json.dumps({'commonLockSha256':'a'*64}))
    run=tmp_path/'run.json';run.write_text(json.dumps({'root':str(tmp_path),'recipe':proof.reference(recipe)}))
    stage=flow.stage_path(tmp_path,'rtl-map');stage.mkdir()
    artifact=stage/'derived.log';artifact.write_text('authentic')
    (stage/'intent.json').write_text(json.dumps({'actualConsumedArtifact':proof.reference(artifact)}))
    monkeypatch.setattr(proof,'helper_closure',lambda:[proof._reference(__file__),proof._reference(proof.__file__),proof._reference(flow.__file__)])
    return proof.reference(run),artifact


@proof.transaction_verifier
def repeated(request,depth,calls):
    calls.append(depth)
    if depth:return repeated(request,depth-1,calls),repeated(request,depth-1,calls)
    return {'observed':proof.read(request)}


def test_complete_derived_artifact_is_fenced(tmp_path,monkeypatch):
    run,artifact=fixture(tmp_path,monkeypatch)
    refs=proof.discover_closure(run,'rtl-map')
    assert proof.reference(artifact) in refs
    assert proof.reference(__file__) in refs


def test_restored_mtime_and_bytes_are_rejected(tmp_path,monkeypatch):
    run,artifact=fixture(tmp_path,monkeypatch);stat=artifact.stat()
    def compute():
        artifact.write_text('tampered!');artifact.write_text('authentic')
        os.utime(artifact,ns=(stat.st_atime_ns,stat.st_mtime_ns))
    with pytest.raises(ValueError,match='closure changed'):
        proof.fenced_evaluate(run,'rtl-map',compute)


def test_derived_file_created_during_compute_rejected(tmp_path,monkeypatch):
    run,artifact=fixture(tmp_path,monkeypatch)
    with pytest.raises(ValueError,match='closure changed'):
        proof.fenced_evaluate(run,'rtl-map',lambda:(artifact.parent/'terminal.json').write_text('{}'))


def test_out_of_fence_reference_rejected(tmp_path,monkeypatch):
    run,_=fixture(tmp_path,monkeypatch);external=tmp_path/'unreferenced';external.write_text('x')
    with pytest.raises(ValueError,match='outside complete fence'):
        proof.fenced_evaluate(run,'rtl-map',lambda:proof.reference(external))


def test_publication_and_native_authorization_forbidden(tmp_path,monkeypatch):
    run,artifact=fixture(tmp_path,monkeypatch)
    with pytest.raises(RuntimeError,match='publication inside'):
        proof.fenced_evaluate(run,'rtl-map',lambda:flow.write_new(artifact.parent/'seal.json',{}))
    assert not (artifact.parent/'seal.json').exists()
    with pytest.raises(RuntimeError,match='native authorization inside'):
        proof.fenced_evaluate(run,'rtl-map',lambda:flow.dispatch_stage(run,'rtl-map'))


def test_cache_copies_values_and_is_transaction_local(tmp_path,monkeypatch):
    run,_=fixture(tmp_path,monkeypatch);calls=[]
    @proof.transaction_verifier
    def evaluate(request):calls.append(1);return {'values':[]}
    def compute():
        a=evaluate(run);a['values'].append('mutation')
        assert evaluate(run)=={'values':[]}
    proof.fenced_evaluate(run,'rtl-map',compute)
    proof.fenced_evaluate(run,'rtl-map',compute)
    assert len(calls)==2


def test_exception_discards_cache(tmp_path,monkeypatch):
    run,_=fixture(tmp_path,monkeypatch);calls=[]
    @proof.transaction_verifier
    def evaluate(request):calls.append(1);return 7
    def bad():evaluate(run);raise RuntimeError('fixture')
    with pytest.raises(RuntimeError,match='fixture'):proof.fenced_evaluate(run,'rtl-map',bad)
    assert proof.fenced_evaluate(run,'rtl-map',lambda:evaluate(run))==7
    assert len(calls)==2


def test_recursive_verifier_duplicate_calls_are_linear(tmp_path,monkeypatch):
    run,_=fixture(tmp_path,monkeypatch)
    # Mutable counting arguments change cache keys, so use a separate closure
    # counter and immutable request/depth arguments, matching actual adapters.
    counts=[]
    @proof.transaction_verifier
    def verify(request,depth):
        counts.append(depth)
        if depth:verify(request,depth-1);verify(request,depth-1)
        return depth
    for depth in range(1,6):
        counts.clear();proof.fenced_evaluate(run,'rtl-map',lambda:verify(run,depth))
        assert len(counts)==depth+1


def test_source_bytes_mutated_during_compute_rejected(tmp_path,monkeypatch):
    run,_=fixture(tmp_path,monkeypatch);source=tmp_path/'source.py';source.write_text('value=1')
    original=proof.helper_closure;monkeypatch.setattr(proof,'helper_closure',lambda:original()+[proof._reference(source)])
    with pytest.raises(ValueError,match='hash mismatch'):
        proof.fenced_evaluate(run,'rtl-map',lambda:source.write_text('value=2'))


def test_dispatch_never_accepts_a_caller_lease_or_process_witness():
    with pytest.raises(TypeError):
        flow.dispatch_stage({},'rtl-map',{})
