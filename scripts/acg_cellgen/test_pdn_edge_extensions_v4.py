import unittest
from pdn_landing_stage_policy_v4 import planned_edge_extensions,screen_edge_extensions,filter_edge_extensions
S={'met1':140,'met2':140,'met3':300,'met4':300,'via':170,'via2':200,'via3':200,'via4':800,'met5':1600}
def r(layer,net,b):return {'layer':layer,'net':net,'box':b}
class TestEdges(unittest.TestCase):
 def setUp(self):
  self.w=[r('met4','VDD',[0,1000,1600,5000]),r('via4','VDD',[500,2000,600,2100]),r('met4','VSS',[3000,1000,4600,5000]),r('via4','VSS',[3500,2000,3600,2100])]
  self.seed=[r('met1','VDD',[0,500,100,700]),r('met1','VDD',[0,5200,100,5400]),r('met1','VSS',[0,200,100,400]),r('met1','VSS',[0,5600,100,5800])]
 def test_extensions_and_originals(self):
  z=planned_edge_extensions(self.w,self.seed);self.assertEqual(len(z),4);self.assertIn(r('met4','VDD',[0,500,1600,1000]),z);self.assertIn(r('met4','VSS',[3000,5000,4600,5800]),z);screen_edge_extensions(z,self.w,[],S)
 def test_missing_net_seed(self):
  with self.assertRaises(ValueError):planned_edge_extensions(self.w,self.seed[:2])
 def test_no_actual_via(self):
  with self.assertRaises(ValueError):planned_edge_extensions(self.w[:1]+self.w[2:],self.seed)
 def test_wrong_via_net(self):
  w=[dict(z) for z in self.w];w[1]=r('via4','VSS',[500,2000,600,2100])
  with self.assertRaises(ValueError):planned_edge_extensions(w,self.seed)
 def test_opposite_or_unknown_metal(self):
  z=planned_edge_extensions(self.w,self.seed)
  for net in ('VSS',None):
   with self.assertRaises(ValueError):screen_edge_extensions(z,self.w,[r('met4',net,[500,500,700,700])],S)
 def test_opposite_cut(self):
  z=planned_edge_extensions(self.w,self.seed)
  with self.assertRaises(ValueError):screen_edge_extensions(z,self.w+[r('via4','VSS',[500,500,700,700])],[],S)
 def test_already_covered(self):
  seed=[r('met1',n,[0,2000,100,2200]) for n in ('VDD','VSS')];self.assertEqual(planned_edge_extensions(self.w,seed),[])
 def test_split_segments_never_bridge_interior(self):
  w=[r('met4','VDD',[0,1000,1600,3000]),r('via4','VDD',[500,2000,600,2100]),r('met4','VDD',[0,5000,1600,7000]),r('via4','VDD',[500,6000,600,6100]),r('met4','VSS',[3000,1000,4600,7000]),r('via4','VSS',[3500,2000,3600,2100])]
  z=planned_edge_extensions(w,self.seed)
  self.assertEqual([x for x in z if x['net']=='VDD'],[r('met4','VDD',[0,500,1600,1000])])
  screen_edge_extensions(z,w,[r('met4',None,[100,3500,1500,4500])],S)
 def test_spacing_and_corner_rejected(self):
  z=planned_edge_extensions(self.w,self.seed)
  with self.assertRaises(ValueError):screen_edge_extensions(z,self.w,[r('met4','VSS',[1600,700,1800,900])],S)
 def test_disconnected_seed_remains_detected(self):
  from pdn_landing_pg_graph_v1 import check
  shapes=[dict(r('met1','VDD',[0,0,100,100]),seed=True),r('met5','VDD',[0,0,100,100]),dict(r('met1','VSS',[1000,0,1100,100]),seed=True),r('met5','VSS',[1000,0,1100,100])]
  result=check(shapes,['VDD','VSS'],1000)
  self.assertFalse(result['VDD']['allSeedsReachMet5']);self.assertFalse(result['VSS']['allSeedsReachMet5'])
 def test_blocked_optional_extension_omitted_and_recorded(self):
  z=planned_edge_extensions(self.w,self.seed); obstacle=r('met4',None,[500,500,700,700])
  yes,no=filter_edge_extensions(z,self.w,[obstacle],S)
  self.assertEqual(len(no),1);self.assertEqual(no[0]['obstacle'],obstacle);self.assertNotIn(no[0]['extension'],yes)
  screen_edge_extensions(yes,self.w,[obstacle],S)
 def test_cut_and_opposite_spacing_not_waived(self):
  z=planned_edge_extensions(self.w,self.seed)
  for obstacle in (r('via4','VSS',[500,500,700,700]),r('met4','VSS',[1600,700,1800,900])):
   yes,no=filter_edge_extensions(z,self.w,[obstacle],S)
   self.assertTrue(no);screen_edge_extensions(yes,self.w,[obstacle],S)
 def test_clear_filter_identical(self):
  z=planned_edge_extensions(self.w,self.seed);yes,no=filter_edge_extensions(z,self.w,[],S)
  self.assertEqual(yes,z);self.assertEqual(no,[])
if __name__=='__main__':unittest.main()
