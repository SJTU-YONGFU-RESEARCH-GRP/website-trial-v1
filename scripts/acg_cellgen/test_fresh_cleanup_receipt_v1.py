"""Seal boundary only; actual supervisor lifecycle is tested by its owner."""
import contextlib
import json
from pathlib import Path
import pytest
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof

@pytest.fixture
def attempt(tmp_path,monkeypatch):
    run_path=tmp_path/'run.json';run_path.write_text('{}');run=proof.reference(run_path)
    folder=flow.stage_path(tmp_path,'repair');folder.mkdir()
    for name in ('intent','dispatch','terminal'):(folder/(name+'.json')).write_text('{}')
    monkeypatch.setattr(flow,'context',lambda ref:({}, {},tmp_path))
    counters={'native':0,'supervisor':0}
    def native(*args):
        counters['native']+=1
        return {'scientificStatus':'FAILED','groupAbsent':True}
    def supervisor(*args):
        counters['supervisor']+=1
        return {'status':'CLEAN_WITH_SCIENTIFIC_FAILURE'}
    monkeypatch.setattr(flow,'verify_cleanup',native)
    monkeypatch.setattr(flow,'supervisor_cleanup',supervisor)
    return run,folder,counters

def test_failed_science_can_seal_but_each_read_reaudits(attempt):
    run,folder,counts=attempt
    first=flow.cleanup_receipt(run,'repair')
    assert first==flow.cleanup_receipt(run,'repair')
    assert counts=={'native':2,'supervisor':2}
    value=proof.read(first)
    assert value['native']['scientificStatus']=='FAILED'
    assert value['eligibleForFlow'] is False
    assert value['eligibleForPpa'] is False
    assert Path(first['path'])==folder/'cleanup.json'

def test_existing_receipt_cannot_hide_live_or_unknown_cleanup(attempt,monkeypatch):
    run,folder,_=attempt
    flow.cleanup_receipt(run,'repair')
    def live(*args):raise ValueError('actual owned supervisor live')
    monkeypatch.setattr(flow,'supervisor_cleanup',live)
    with pytest.raises(ValueError,match='live'):flow.cleanup_receipt(run,'repair')

def test_no_seal_without_supervisor_identity(attempt,monkeypatch):
    run,folder,_=attempt
    def missing(*args):raise NotImplementedError('actual supervisor witness unavailable')
    monkeypatch.setattr(flow,'supervisor_cleanup',missing)
    with pytest.raises(NotImplementedError):flow.cleanup_receipt(run,'repair')
    assert not (folder/'cleanup.json').exists()

def test_immutable_receipt_tamper_rejected(attempt):
    run,folder,_=attempt
    flow.cleanup_receipt(run,'repair')
    (folder/'cleanup.json').write_text('{}')
    with pytest.raises(ValueError,match='no longer reproduces'):flow.cleanup_receipt(run,'repair')

def test_no_cleanup_publication_inside_cache(attempt):
    run,_,_=attempt
    token=proof._ACTIVE.set(object())
    try:
        with pytest.raises(RuntimeError,match='inside'):flow.cleanup_receipt(run,'repair')
    finally:proof._ACTIVE.reset(token)


def test_cancellation_waits_for_actual_supervisor_cleanup(attempt,monkeypatch):
    run,folder,counts=attempt
    monkeypatch.setattr(flow,'cancelled',lambda *args:True)
    def live(*args):raise ValueError('owned supervisor still live')
    monkeypatch.setattr(flow,'supervisor_cleanup',live)
    assert flow.cancellation_status(run)==dict(status='CANCEL_PENDING_OWNED_CLEANUP',pendingStages=['repair'])
    monkeypatch.setattr(flow,'supervisor_cleanup',lambda *args:{'groupAbsent':True})
    assert flow.cancellation_status(run)==dict(status='CANCELLED_CLEAN',pendingStages=[])
