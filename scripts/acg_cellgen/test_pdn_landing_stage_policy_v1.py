import unittest
from pdn_landing_stage_policy_v1 import candidates, stripe_commands, placed_rails
class Tests(unittest.TestCase):
 def test_stripes_use_actual_rail_and_keep_local_stack(self):
  c=stripe_commands({'layer':'met1','widthDbu':140,'sameNetPitchDbu':5400,'powerEdgeDbu':2700,'groundEdgeDbu':0,'heightDbu':2700},1000)
  self.assertIn('-width 0.14 -pitch 5.4',c[2]); self.assertIn('{met4 met5}',c[-2]); self.assertFalse(any('{met1 met4}' in v for v in c))
 def test_bad_rails_fail(self):
  with self.assertRaises(ValueError): stripe_commands({'layer':'met1','powerEdgeDbu':0,'heightDbu':2700,'groundEdgeDbu':2700},1000)
 def test_actual_intersections_only_unique_and_bounded(self):
  seeds=[{'net':'VDD','layer':'met1','box':[0,90,100,110]}]*2
  stripes=[{'net':'VDD','layer':'met4','box':[40,0,60,200]},{'net':'VSS','layer':'met4','box':[40,0,60,200]}]
  self.assertEqual(candidates(seeds,stripes,10,1),[{'net':'VDD','center':[50,100]}])
  stripes.append({'net':'VDD','layer':'met4','box':[70,0,90,200]})
  with self.assertRaisesRegex(ValueError,'bound exceeded'): candidates(seeds,stripes,10,1)
if __name__=='__main__': unittest.main()

class TestPlacedRails(unittest.TestCase):
 def test_transformed_pins_and_nonzero_instance_origin(self):
  inst=[{'name':'cell','site':'site','siteWidth':30,'siteHeight':2100,'bbox':[1000,2000,1300,4100]}]
  seeds=[{'instance':'cell','net':'VDD','box':[950,4030,1350,4170]}, {'instance':'cell','net':'VSS','box':[950,1930,1350,2070]}]
  r=placed_rails(inst,seeds,5)
  self.assertEqual(r['rail']['widthDbu'],140)
  seeds[0]['box']=[950,4010,1350,4099]
  with self.assertRaisesRegex(ValueError,'missing placed edge rail'): placed_rails(inst,seeds,5)

class TestStripeClearance(unittest.TestCase):
 def test_unknown_signal_and_opposite_supply_rejected(self):
  from pdn_landing_stage_policy_v1 import screen_stripes
  w=[{'layer':'met4','net':'VDD','box':[0,0,100,100]}]
  for net in (None,'signal','VSS'):
   with self.assertRaises(ValueError):screen_stripes(w,[{'layer':'met4','net':net,'box':[100,20,120,80]}],{'met4':0})
  screen_stripes(w,[{'layer':'met4','net':'VDD','box':[100,20,120,80]}],{'met4':0})

 def test_mcon_overlap_requires_owner(self):
  from pdn_landing_stage_policy_v1 import screen_stripes
  w=[{'layer':'met1','net':'VDD','box':[0,0,100,100]}]
  for net in (None,'VSS'):
   with self.assertRaises(ValueError): screen_stripes(w,[{'layer':'mcon','net':net,'box':[20,20,40,40]}],{'met1':0})
  screen_stripes(w,[{'layer':'mcon','net':'VDD','box':[20,20,40,40]}],{'met1':0})
  screen_stripes(w,[{'layer':'mcon','net':None,'box':[100,20,120,40]}],{'met1':0})

class TestInventoryDiff(unittest.TestCase):
 def make(self):
  base={'masterItems':[{'instance':'i','kind':'iterm','box':[0,0,3,4]}], 'seeds':[{'instance':'i','net':'VDD','box':[0,0,3,4]}], 'placements':[{'name':'i','bbox':[0,0,10,10]}], 'btermItems':[{'terminal':'A','terminalNet':'A','signalType':'INPUT','net':None,'layer':'met3','box':[1,1,2,2]}]}
  new={k:[dict(x) for x in v] for k,v in base.items()}
  new['btermItems'].append({'terminal':'VDD','terminalNet':'VDD','signalType':'POWER','net':'VDD','layer':'met5','box':[10,10,15,15]})
  wires=[{'layer':'met5','net':'VDD','box':[5,5,20,20]}]
  return base,new,wires
 def test_only_pg_pin_on_matching_stripe_allowed(self):
  from pdn_landing_stage_policy_v1 import geometry_inventory_diff,require_pdn_inventory_diff
  a,b,w=self.make(); require_pdn_inventory_diff(geometry_inventory_diff(a,b),w)
 def test_changed_master_or_removed_existing_pin_rejected(self):
  from pdn_landing_stage_policy_v1 import geometry_inventory_diff,require_pdn_inventory_diff
  a,b,w=self.make(); b['masterItems'][0]['box']=[0,0,3,5]
  with self.assertRaisesRegex(ValueError,'placed geometry'): require_pdn_inventory_diff(geometry_inventory_diff(a,b),w)
  a,b,w=self.make(); del b['btermItems'][0]
  with self.assertRaisesRegex(ValueError,'removed existing'): require_pdn_inventory_diff(geometry_inventory_diff(a,b),w)
 def test_unknown_net_wrong_layer_or_uncovered_rejected(self):
  from pdn_landing_stage_policy_v1 import geometry_inventory_diff,require_pdn_inventory_diff
  for field,value in [('net',None),('terminalNet','other'),('signalType','INPUT'),('layer','met4'),('box',[21,21,22,22])]:
   a,b,w=self.make(); b['btermItems'][-1][field]=value
   with self.assertRaises(ValueError): require_pdn_inventory_diff(geometry_inventory_diff(a,b),w)
 def test_reordering_is_not_a_geometry_change(self):
  from pdn_landing_stage_policy_v1 import geometry_inventory_diff,require_pdn_inventory_diff
  a,b,w=self.make(); a['masterItems'].append({'instance':'j','box':[2,3,4,5]}); b['masterItems'].append(dict(a['masterItems'][-1]));b['masterItems'].reverse()
  require_pdn_inventory_diff(geometry_inventory_diff(a,b),w)
