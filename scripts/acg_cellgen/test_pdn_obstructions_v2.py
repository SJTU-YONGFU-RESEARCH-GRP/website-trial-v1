import unittest
import pdn_landing_obstructions_v2 as p
class Odb:
 def __init__(self,fail=False):self.created=[];self.removed=[];self.fail=fail
 def dbObstruction_create(self,b,l,*r):
  if self.fail and self.created:return None
  o=(l,r);self.created.append(o);return o
 def dbObstruction_destroy(self,o):self.removed.append(o)
class Tech:
 def findLayer(self,n):return n if n in ('met4','met5','via4') else None
class Tests(unittest.TestCase):
 def test_layer_spacing_and_owner(self):
  a=[{'layer':l,'box':[1000,2000,3000,4000],'net':None} for l in ('met4','met5','via4')]
  self.assertEqual(p.rectangles(a),[('met4',(700,1700,3300,4300)),('met5',(-600,400,4600,5600)),('via4',(200,1200,3800,4800))])
  self.assertEqual(p.rectangles([dict(x,net='VDD') for x in a]),[])
 def test_cleanup_owned_only(self):
  o=Odb();prior=('existing',());owned=p.create(None,Tech(),o,[{'layer':'met4','net':None,'box':[0,0,1,1]}]);p.remove(o,owned);self.assertEqual(o.removed,owned);self.assertNotIn(prior,o.removed)
 def test_partial_failure(self):
  o=Odb(True)
  with self.assertRaises(ValueError):p.create(None,Tech(),o,[{'layer':l,'box':[0,0,1,1]} for l in ('met4','met5')])
  self.assertEqual(o.removed,o.created)
 def test_invalid(self):
  with self.assertRaises(ValueError):p.rectangles([{'layer':'met5','box':[0,0,0,1]}])
if __name__=='__main__':unittest.main()
