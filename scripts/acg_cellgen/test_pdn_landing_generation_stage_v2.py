import json,sys,types
import pytest
import pdn_landing_generation_stage_v2 as stage


def test_failed_read_db_stops_before_access_or_mutation(tmp_path,monkeypatch):
 calls=[]
 class Design:
  def __init__(self,tech):pass
  def evalTclString(self,script):
   calls.append(script)
   return 'ACG_CHECKED_TCL_V1 1 r:6572726f72 o:6572726f72'
 class Tech:
  def getDB(self):raise AssertionError('must not access DB after Tcl failure')
 monkeypatch.setitem(sys.modules,'openroad',types.SimpleNamespace(Tech=Tech,Design=Design))
 monkeypatch.setitem(sys.modules,'odb',types.SimpleNamespace())
 monkeypatch.setattr(stage,'validate',lambda req:None)
 q=tmp_path/'request.json';out=tmp_path/'out'
 q.write_text(json.dumps({'outputDir':str(out),'inputOdb':str(tmp_path/'missing.odb')}))
 with pytest.raises(RuntimeError,match='Tcl evaluation failed'):stage.main(q)
 assert len(calls)==1
 assert not (out/'candidate.odb').exists()
 assert not (out/'generation-result.json').exists()
