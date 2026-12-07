import tempfile, unittest
from pathlib import Path
import saved_ap_detail_guard_v1 as g

class TestGate(unittest.TestCase):
 def test_split_and_insert(self):
  a='source load.tcl\nread_db "x"\nsource restore.tcl\nsource_step_tcl PRE DETAIL_ROUTE\nif {1} {\n  log_cmd detailed_route {*}$all_args\n}\n'
  x,y,z=g.split_action(a)
  self.assertIn('read_db',x); self.assertIn('PRE DETAIL_ROUTE',y)
  self.assertIn('-no_pin_access',g.with_cache(z))
  with self.assertRaises(ValueError):g.split_action(a.replace('source_step_tcl PRE DETAIL_ROUTE',''))
 def test_complete_and_missing(self):
  good=dict(connectedSignalITerms=3,missingPreferredITerms=0,connectedSignalBPins=2,missingBPins=0)
  g.validate(good)
  for k in ('missingPreferredITerms','missingBPins'):
   with self.assertRaises(ValueError):g.validate(dict(good,**{k:1}))
  with self.assertRaises(ValueError):g.validate({})
 def test_restore_mutation(self):
  with tempfile.TemporaryDirectory() as d:
   a,b=Path(d)/'a',Path(d)/'b';a.write_bytes(b'geometry and ap');b.write_bytes(a.read_bytes());g.unchanged(a,b)
   b.write_bytes(b'changed geometry')
   with self.assertRaises(ValueError):g.unchanged(a,b)
 def test_stale_checkpoint_fails_before_eval(self):
  with tempfile.TemporaryDirectory() as d:
   a=Path(d)/'odb';a.write_bytes(b'actual');called=[]
   with self.assertRaises(ValueError):g.run(None,'',{'path':str(a),'sha256':'0'*64},None,None,lambda *x:called.append(x),None)
   self.assertEqual([],called)
if __name__=='__main__': unittest.main()

class TestRuntimeAP(unittest.TestCase):
 class Net:
  def getSigType(self):return 'SIGNAL'
 class Term:
  def getNet(self):return TestRuntimeAP.Net()
  def getBPins(self):return []
 class Block:
  def getInsts(self):return []
  def getBTerms(self):return [TestRuntimeAP.Term()]
 def test_connected_bterm_without_pin_fails(self):
  with self.assertRaises(ValueError):g.inventory(self.Block())
