import copy
import unittest
from postfill_source_frame_geometry_v1 import master_observations,check_boundary,check_pin_coverage

class Region:
 def __init__(self,covered):self.covered=covered
 def __sub__(self,other):return Region(self.covered and not other.covered)
 def is_empty(self):return not self.covered

def fixture():
 return {'dbuPerMicron':1000,'instances':[['u','M',[100,200],'R0','PLACED',[100,200,130,2900]]], 'masterCounts':{'M':1},'masterOrigins':{'M':[0,0]},'typedPgShapes':[['u','VP','POWER','VDD','met1',[100,2830,130,2970]],['u','VG','GROUND','VSS','met1',[100,130,130,270]]]}
class Geometry(unittest.TestCase):
 def test_actual_frame(self):
  x=master_observations(fixture())['M'];self.assertEqual(x['boundary'],(0,0,120,10800));self.assertEqual(len(x['pins']),2);check_boundary(x['boundary'],(0,0,120,10800));check_pin_coverage(Region(True),Region(True))
 def test_changed_frame_and_missing_conductor(self):
  with self.assertRaises(ValueError):check_boundary((1,0,120,10800),(0,0,120,10800))
  with self.assertRaises(ValueError):check_pin_coverage(Region(False),Region(True))
 def test_wrong_net_missing_power_mirror_or_count(self):
  for edit in (lambda x:x['typedPgShapes'][0].__setitem__(3,'VSS'),lambda x:x['typedPgShapes'].pop(),lambda x:x['instances'][0].__setitem__(3,'MX'),lambda x:x['masterCounts'].__setitem__('M',2)):
   x=fixture();edit(x)
   with self.assertRaises(ValueError):master_observations(x)
 def test_repeated_instance_missing_pg(self):
  x=fixture();x['instances'].append(['v','M',[200,200],'R0','PLACED',[200,200,230,2900]]);x['masterCounts']['M']=2
  with self.assertRaises(ValueError):master_observations(x)
 def test_origin_and_repeated_instance_consistency(self):
  x=fixture();x['masterOrigins']['M']=[10,20];self.assertEqual(master_observations(x)['M']['boundary'],(40,80,160,10880))
  x=fixture();x['instances'].append(['v','M',[200,200],'R0','PLACED',[200,200,231,2900]]);x['masterCounts']['M']=2
  with self.assertRaises(ValueError):master_observations(x)
if __name__=='__main__':unittest.main()
