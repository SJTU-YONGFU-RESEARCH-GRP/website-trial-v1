import pytest
import postcts_pg_reconnect_v7 as p
class Design:
 def __init__(self):self.calls=[]
 def evalTclString(self,script):
  self.calls.append(script)
  return "ACG_CHECKED_TCL_V1 1 r:6661696c o:6572726f72"
def test_failed_tcl_stops_before_other_rules_and_connect():
 d=Design()
 terms=[{'pin':'VPWR','type':'POWER','net':None},{'pin':'VGND','type':'GROUND','net':None}]
 with pytest.raises(RuntimeError,match='Tcl evaluation failed'):p.connect(d,terms)
 assert len(d.calls)==1
