import copy,tempfile,unittest
from pathlib import Path
from scoped_async_snapshot_v1 import rebind_helpers
from paired_physical_flow_v1 import reference
import scoped_async_runtime_v1 as scoped

class RebindTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  root=Path(self.tmp.name);self.source=root/'original';self.target=root/'snapshot'
  self.source.mkdir();self.target.mkdir()
  for name in scoped.HELPERS:
   (self.source/name).write_text(name);(self.target/name).write_text(name)
  self.targets=[reference(self.target/n) for n in scoped.HELPERS]
  self.policy={'helpers':[reference(self.source/n) for n in scoped.HELPERS],
   'policy':{'inactive':True},'mapped':{'identity':'exact'}}
 def test_identical_bytes_only_paths_change(self):
  derived=rebind_helpers(self.policy,self.targets)
  self.assertEqual(derived['helpers'],self.targets)
  self.assertEqual({k:v for k,v in derived.items() if k!='helpers'},
   {k:v for k,v in self.policy.items() if k!='helpers'})
  self.assertNotEqual(self.policy['helpers'],self.targets)
 def test_changed_snapshot_bytes_rejected(self):
  (self.target/scoped.HELPERS[0]).write_text('changed')
  with self.assertRaises(ValueError):rebind_helpers(self.policy,[reference(self.target/n) for n in scoped.HELPERS])
 def test_changed_source_after_binding_rejected(self):
  (self.source/scoped.HELPERS[1]).write_text('changed')
  with self.assertRaises(ValueError):rebind_helpers(self.policy,self.targets)
 def test_incomplete_closure_rejected(self):
  with self.assertRaises(ValueError):rebind_helpers(self.policy,self.targets[:-1])
 def test_wrong_order_rejected(self):
  with self.assertRaises(ValueError):rebind_helpers(self.policy,list(reversed(self.targets)))

if __name__=='__main__':unittest.main()
