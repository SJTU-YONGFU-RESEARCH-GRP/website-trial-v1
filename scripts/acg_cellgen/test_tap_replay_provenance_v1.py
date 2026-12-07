import json,hashlib
import pytest
import tap_replay_provenance_v1 as p

def ref(path,obj):
 path.write_text(json.dumps(obj));return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}

def test_no_cts7_or_incomplete_receipt_transfer(tmp_path):
 plan=ref(tmp_path/'plan.json',{'schemaVersion':'acg.tap-reserved-cts-diagnostic.v1','publishPpa':False})
 incomplete=ref(tmp_path/'receipt.json',{'status':'STRUCTURAL_CTS_ONLY','plan':plan})
 with pytest.raises(ValueError,match='completed replay receipt'):p.verify(plan,incomplete,'reference')
 legacy=ref(tmp_path/'legacy.json',{'schemaVersion':'acg.postcts-physical-preparation-handoff.v1'})
 with pytest.raises(ValueError,match='wrong plan'):p.verify(legacy,incomplete,'reference')

def test_mutated_receipt_rejected(tmp_path):
 plan=ref(tmp_path/'plan.json',{});receipt=ref(tmp_path/'receipt.json',{})
 (tmp_path/'receipt.json').write_text('{"changed":true}')
 with pytest.raises(ValueError):p.verify(plan,receipt,'reference')

def test_reconnect_accepts_only_authenticated_new_replay(monkeypatch):
 import paired_split_pdn_handoff_v2 as h
 refs={'plan':{'path':'/new-plan','sha256':'a'},'receipt':{'path':'/new-receipt','sha256':'b'}}
 checkpoint={'path':'/new.odb','sha256':'c'}
 monkeypatch.setattr(p,'verify',lambda plan,receipt,branch:{'checkpoint':checkpoint})
 assert h.validate_lineage(refs,'reference',checkpoint)==checkpoint
 with pytest.raises(ValueError,match='exact tap replay'):h.validate_lineage({'path':'/cts7','sha256':'old'},'reference',checkpoint)
 with pytest.raises(ValueError,match='not exact'):h.validate_lineage(refs,'reference',{'path':'/old.odb','sha256':'old'})

def test_reconnect_lease_binds_outputs_and_single_cpu():
 import postcts_pg_reconnect_runner_v2 as r
 q={'outputDir':'/native'};a={'schemaVersion':'acg.scheduler.allocation.v1','operation':'tap-replay-pg-reconnect','plan':{'path':'/request','sha256':'h'},'executionOutput':'/out','nativeOutput':'/native','threads':1,'cpu':17,'nativeWallSeconds':240,'wallSeconds':244,'geometryMutation':True,'noRetry':True}
 r.validate_allocation(a,'/request','h','/out',q,{17})
 for patch,cpus in [({'nativeOutput':'/other'},{17}),({'threads':2},{17}),({},{17,18}),({'plan':{'path':'/old','sha256':'h'}},{17})]:
  with pytest.raises(ValueError,match='allocation'):r.validate_allocation(dict(a,**patch),'/request','h','/out',q,cpus)
