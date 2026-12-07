import unittest
from postcts_pg_reconnect_v1 import rules
class Rules(unittest.TestCase):
 def test_typed_rules(self):
  self.assertEqual(rules([{'pin':'VPWR','type':'POWER','net':None},{'pin':'VGND','type':'GROUND','net':'VSS'}]),{'VPWR':'POWER','VGND':'GROUND'})
 def test_conflicting_pin_type(self):
  with self.assertRaises(ValueError):rules([{'pin':'P','type':'POWER','net':None},{'pin':'P','type':'GROUND','net':None}])
 def test_wrong_supply(self):
  with self.assertRaises(ValueError):rules([{'pin':'P','type':'POWER','net':'VSS'},{'pin':'G','type':'GROUND','net':'VSS'}])
 def test_missing_supply(self):
  with self.assertRaises(ValueError):rules([{'pin':'P','type':'POWER','net':None}])
if __name__=='__main__':unittest.main()
