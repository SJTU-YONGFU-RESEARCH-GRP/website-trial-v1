import pytest
import postfill_final_audit_v2 as a

def test_uses_verified_odb_and_derived_master_set(monkeypatch):
 odb={'path':'/final.odb','sha256':'a'};gds={'path':'/final.gds','sha256':'b'}
 monkeypatch.setattr(a,'checked',lambda r:None)
 monkeypatch.setattr(a,'verify_merge',lambda *args:{'inputOdb':odb,'candidate':gds,'masterCounts':{'m':2}})
 seen={}
 def audit(block,odb_module,odb_ref,gds_ref,closure,manifest,support):
  seen.update(closure);return {'pgGraph':{'verified':True}}
 monkeypatch.setattr(a,'_audit_final_block_unbound',audit)
 result=a.audit_block(None,None,odb,1,2,3,4,{},{});
 assert result['eligibleForFlow'] is False and result['eligibleForPpa'] is False
 assert seen['actualMasterCounts']=={'m':2} and seen['actualGds']==gds

def test_mismatched_odb_fails_before_audit(monkeypatch):
 monkeypatch.setattr(a,'checked',lambda r:None)
 monkeypatch.setattr(a,'verify_merge',lambda *args:{'inputOdb':{'path':'/other','sha256':'x'},'candidate':{},'masterCounts':{}})
 with pytest.raises(ValueError,match='not made from this final ODB'):
  a.audit_block(None,None,{'path':'/final','sha256':'y'},1,2,3,4,{}, {})
