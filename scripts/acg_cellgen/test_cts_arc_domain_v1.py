import unittest
from cts_arc_domain_v1 import arc_coordinates
class ArcCoordinates(unittest.TestCase):
 def setUp(self):
  self.rows=[dict(instance='u',master='N',pin=p,direction=d,net=n,slewRise='.03',slewFall='.04',totalCap=c)
   for p,d,n,c in [('A','INPUT','a','1e-12'),('B','INPUT','b','3e-12'),('Y','OUTPUT','y','2e-14')]]
  self.arcs={'N':[('A','Y'),('B','Y')]}
  self.domain={'N':dict(slewSeconds=[20e-12,100e-12],loadFarads=[10e-15,40e-15])}
 def run_rows(self,unknown=set()):
  return arc_coordinates(self.rows,self.arcs,self.domain,unknown)['arcs']
 def test_output_load_not_input_fanout(self):
  before=self.run_rows();self.rows[0]['totalCap']='9e-9'
  self.assertEqual(before,self.run_rows())
  self.assertEqual(before[0]['outputLoadFarads'],2e-14)
  self.assertTrue(before[0]['withinCharacterizedRectangle'])
 def test_related_input_transition_not_output_transition(self):
  self.rows[2]['slewRise']='9'
  for actual,expected in zip(self.run_rows()[0]['inputSlewSeconds'],[.03e-9,.04e-9]):self.assertAlmostEqual(actual,expected,places=24)
 def test_unknown_ancestry_is_unavailable(self):
  self.assertEqual(self.run_rows({'a'})[0]['status'],'UNAVAILABLE')
 def test_missing_and_null_numeric_is_unavailable(self):
  for value in (None,'UNAVAILABLE'):
   self.rows[0]['slewRise']=value
   self.assertEqual(self.run_rows()[0]['status'],'UNAVAILABLE')
  self.rows[0].pop('slewRise')
  self.assertEqual(self.run_rows()[0]['status'],'UNAVAILABLE')
 def test_missing_arc_metadata_is_not_assumed(self):
  self.assertEqual(arc_coordinates(self.rows,{},self.domain,set())['arcs'],[])
if __name__=='__main__':unittest.main()

