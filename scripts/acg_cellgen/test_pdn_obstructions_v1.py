import unittest
import pdn_landing_obstructions_v1 as p
class Odb:
 def __init__(self,fail=False):self.created=[];self.removed=[];self.fail=fail
 def dbObstruction_create(self,b,l,*r):
  if self.fail and self.created:return None
  self.created.append(r);return r
 def dbObstruction_destroy(self,o):self.removed.append(o)
class Tech:
 def findLayer(self,n):return n if n=='met5' else None
class Tests(unittest.TestCase):
 def test_signal_pg_unknown_all_blocked_and_deduped(self):
  a={'layer':'met5','box':[0,0,100,200],'net':None};self.assertEqual(p.rectangles([a,a,{'layer':'met4','box':[0,0,1,1]}]),[(-1600,-1600,1700,1800)])
 def test_known_pg_not_obstructed(self):
  self.assertEqual(p.rectangles([{'layer':'met5','box':[0,0,1,1],'net':'VDD'},{'layer':'met5','box':[1,1,2,2],'net':'VSS'}]),[])
 def test_preexisting_objects_not_removed(self):
  odb=Odb(); existing=('prior',); owned=p.create(None,Tech(),odb,[{'layer':'met5','box':[0,0,1,1]}]);p.remove(odb,owned);self.assertNotIn(existing,odb.removed);self.assertEqual(odb.removed,owned)
 def test_exact_owned_cleanup(self):
  odb=Odb(); owned=p.create(None,Tech(),odb,[{'layer':'met5','box':[0,0,1,1]}]);p.remove(odb,owned);self.assertEqual(odb.removed,owned)
 def test_partial_failure_cleanup(self):
  odb=Odb(True)
  with self.assertRaises(ValueError):p.create(None,Tech(),odb,[{'layer':'met5','box':[0,0,1,1]},{'layer':'met5','box':[4000,0,4001,1]}])
  self.assertEqual(odb.removed,odb.created)
 def test_invalid_shape_rejected(self):
  with self.assertRaises(ValueError):p.rectangles([{'layer':'met5','box':[0,0,0,1]}])
if __name__=='__main__':unittest.main()
