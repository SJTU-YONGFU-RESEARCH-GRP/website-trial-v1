import json
import pytest
import postfill_master_lineage_v4 as m
from physical_continuation_sdc_v1 import ref

def test_master_set_is_derived_from_checked_replay(tmp_path, monkeypatch):
 def put(name, obj):
  p=tmp_path/name;p.write_text(json.dumps(obj));return ref(p)
 r=put('reservation.json', {'plan':{'cells':[]},'actualTapMaster':{'name':'tap'}})
 l=put('lineage.json', {'reservation':r})
 p=put('plan.json', {'branches':{'reference':{'allowedMasters':['inv','nand'],'tapMaster':'tap'}}})
 receipt=put('receipt.json', {})
 monkeypatch.setattr(m.replay, 'verify', lambda a,b,c: {'lineage':l,'branch':c})
 result=m.derive(p,receipt,'reference')
 assert result['allowedMasters']==['inv','nand','tap']
 assert result['fillerInsertionAuthenticated'] is False
 bad=put('bad.json', {'plan':{'cells':[]},'actualTapMaster':{'name':'other'}})
 l2=put('lineage2.json', {'reservation':bad})
 monkeypatch.setattr(m.replay, 'verify', lambda a,b,c: {'lineage':l2,'branch':c})
 with pytest.raises(ValueError,match='tap master'):m.derive(p,receipt,'reference')

def test_failed_replay_is_not_accepted(monkeypatch):
 def fail(*args):raise ValueError('replay failed')
 monkeypatch.setattr(m.replay,'verify',fail)
 with pytest.raises(ValueError,match='replay failed'):m.derive({}, {}, 'reference')
