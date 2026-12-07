import json,sys,types
import pytest
import pdn_landing_split_readback_v2 as stage

def test_failed_read_db_does_not_collect_or_write_result(tmp_path,monkeypatch):
 calls=[]
 class Design:
  def __init__(self,tech):pass
  def evalTclString(self,script):
   calls.append(script)
   return 'ACG_CHECKED_TCL_V1 1 r:6572726f72 o:6572726f72'
  def getBlock(self):raise AssertionError('must not collect after read failure')
 class Tech: pass
 monkeypatch.setitem(sys.modules,'openroad',types.SimpleNamespace(Tech=Tech,Design=Design))
 monkeypatch.setitem(sys.modules,'odb',types.SimpleNamespace())
 monkeypatch.setattr(stage,'check',lambda m:{})
 out=tmp_path/'out';manifest=tmp_path/'manifest.json'
 manifest.write_text(json.dumps({'output':str(out),'striped':'/missing.odb'}))
 with pytest.raises(RuntimeError,match='Tcl evaluation failed'):stage.main(str(manifest),stage.digest(manifest))
 assert len(calls)==1 and not (out/'result.json').exists()
