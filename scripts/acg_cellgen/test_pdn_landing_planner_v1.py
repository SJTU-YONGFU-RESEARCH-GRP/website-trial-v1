import copy, unittest
from pdn_landing_planner_v1 import plan, connects

def fixture():
    template=[]
    for layer in ('met1','met2','met3','met4'): template.append({'layer':layer,'box':[-10,-10,10,10]})
    for layer in ('via','via2','via3'): template.append({'layer':layer,'box':[-5,-5,5,5]})
    return {'schema':'acg.pdn-landing-planner.v1','placementStatus':'PLACED','geometryDigest':'g','technologyDigest':'t','endpointMinOverlap':5,'minMet3RectArea':400,'nets':['VDD','VSS'],'spacing':{k:5 for k in ('met1','met2','met3','met4','via','via2','via3')},'template':template,'obstacles':[],'seeds':[{'net':'VDD','layer':'met1','box':[-20,-10,-5,10]},{'net':'VSS','layer':'met1','box':[80,-10,95,10]}],'stripes':[{'net':'VDD','layer':'met4','box':[-10,-10,10,10]},{'net':'VSS','layer':'met4','box':[90,-10,110,10]}],'candidates':[{'net':'VSS','center':[100,0]},{'net':'VDD','center':[0,0]}]}

class TestPlanner(unittest.TestCase):
    def test_selected_and_order_independent(self):
        r=fixture(); a=plan(r); r['candidates'].reverse(); self.assertEqual(a,plan(r)); self.assertEqual(len(a['selected']),2); self.assertEqual(a['qualification'],'necessary_screen_only')
    def test_edge_connectivity_not_corner(self):
        self.assertTrue(connects((0,0,10,10),(10,2,20,8))); self.assertFalse(connects((0,0,10,10),(10,10,20,20)))
        r=fixture(); r['seeds'][0]['box']=[-20,-20,-10,-10]; self.assertEqual(plan(r)['rejected'][0]['reason'],'disconnected_or_incomplete_stack')
    def test_signal_unknown_and_otherpg_obstacles(self):
        for net in (None,'signal','VSS'):
            r=fixture(); r['obstacles'].append({'layer':'met1','box':[-4,-4,4,4],'net':net}); self.assertEqual(plan(r)['rejected'][0]['reason'],'obstacle_clearance')
    def test_opposite_net_shared_edge_rejected_even_zero_spacing(self):
        r=fixture(); r["spacing"]["met1"]=0; r["obstacles"].append({"layer":"met1","box":[10,-5,20,5],"net":"VSS"}); self.assertEqual(plan(r)["rejected"][0]["reason"],"obstacle_clearance")
    def test_mcon_overlap_requires_proven_owner(self):
        for owner in (None,'VSS'):
            r=fixture(); r['obstacles'].append({'layer':'mcon','box':[-2,-2,2,2],'net':owner}); self.assertEqual(plan(r)['rejected'][0]['reason'],'obstacle_clearance')
        r=fixture(); r['obstacles'].append({'layer':'mcon','box':[-2,-2,2,2],'net':'VDD'}); self.assertEqual(len(plan(r)['selected']),2)
        r=fixture(); r['obstacles'].append({'layer':'mcon','box':[10,-2,12,2],'net':None}); self.assertEqual(len(plan(r)['selected']),2)
    def test_same_net_cut_never_reused(self):
        r=fixture(); r['obstacles'].append({'layer':'via','box':[-2,-2,2,2],'net':'VDD'}); self.assertEqual(plan(r)['rejected'][0]['reason'],'obstacle_clearance')
    def test_missing_and_disconnected_stack_fail(self):
        r=fixture(); r['template']=[s for s in r['template'] if s['layer']!='via2']; self.assertEqual(len(plan(r)['selected']),0)
        r=fixture(); r['template'].append({'layer':'met3','box':[50,50,60,60]}); self.assertEqual(len(plan(r)['selected']),0)
    def test_endpoint_and_m3_area_fail_closed(self):
        r=fixture(); r["endpointMinOverlap"]=16; self.assertEqual(len(plan(r)["selected"]),0)
        r=fixture(); r["minMet3RectArea"]=401; self.assertEqual(len(plan(r)["selected"]),0)
    def test_unplaced_and_missing_binding_rejected(self):
        r=fixture(); r['placementStatus']='UNPLACED'; self.assertRaises(ValueError,plan,r)
        r=fixture(); r['technologyDigest']=''; self.assertRaises(ValueError,plan,r)
    def test_duplicate_site_and_unknown_owner(self):
        r=fixture(); r['candidates'].append(copy.deepcopy(r['candidates'][0])); self.assertRaises(ValueError,plan,r)
        r=fixture(); r['seeds'][0]['net']='other'; self.assertRaises(ValueError,plan,r)
    def test_conditional_pair_clearance(self):
        r=fixture(); r['candidates'][0]['center']=[0,0]; r['seeds'][1]['box']=[-20,-10,-5,10]; r['stripes'][1]['box']=[-10,-10,10,10]; v=plan(r); self.assertEqual(len(v['selected']),1); self.assertEqual(v['rejected'][0]['reason'],'obstacle_clearance')


class TestUnionAudit(unittest.TestCase):
    def test_exact_union_and_split_shapes(self):
        from pdn_landing_audit_v1 import audit
        led=plan(fixture()); added=[s for x in led['selected'] for s in x['shapes']]; self.assertTrue(audit([],led,added)['exact'])
        altered=copy.deepcopy(added); altered[0]['box']=[-10,-10,9,10]; self.assertFalse(audit([],led,altered)['exact'])
        altered=copy.deepcopy(added); altered[0]['net']='VSS'; self.assertFalse(audit([],led,altered)['exact'])
    def test_equal_area_different_union_and_spurious(self):
        from pdn_landing_audit_v1 import union_equal,audit
        self.assertFalse(union_equal([(0,0,10,10)],[(1,0,11,10)]))
        led=plan(fixture()); added=[s for x in led['selected'] for s in x['shapes']]; added.append({'layer':'met4','net':'VSS','box':[500,0,510,10]}); self.assertFalse(audit([],led,added)['exact'])


class TestPgGraph(unittest.TestCase):
    def test_complete_and_short(self):
        from pdn_landing_pg_graph_v1 import check
        shapes=[]
        for n,x in [('VDD',0),('VSS',100)]:
            for l in ('met1','via','met2','via2','met3','via3','met4','via4','met5'):
                shapes.append({'net':n,'layer':l,'box':[x,0,x+10,10],'seed':l=='met1'})
        self.assertTrue(all(v['allSeedsReachMet5'] for v in check(shapes,['VDD','VSS'],8).values()))
        shapes[-1]['box']=[0,0,10,10]; self.assertRaises(ValueError,check,shapes,['VDD','VSS'],8)
        shapes[-1]['box']=[100,100,110,110]; self.assertFalse(check(shapes,['VDD','VSS'],8)['VSS']['allSeedsReachMet5'])
    def test_opposite_edge_short_and_corner_not_short(self):
        from pdn_landing_pg_graph_v1 import check
        shapes=[{'net':'VDD','layer':'met1','box':[0,0,10,10],'seed':True},{'net':'VSS','layer':'met1','box':[10,0,20,10],'seed':True}]
        self.assertRaises(ValueError,check,shapes,['VDD','VSS'],10)
        shapes[1]['box']=[10,10,20,20]; self.assertFalse(check(shapes,['VDD','VSS'],10)['VDD']['allSeedsReachMet5'])

if __name__=='__main__': unittest.main()

class TestSpatialEquivalence(unittest.TestCase):
 def test_random_index_contains_every_actual_conflict(self):
  import random
  from pdn_landing_planner_v1 import SpatialIndex,near,connects
  rng=random.Random(411); index=SpatialIndex(100); records=[]
  for i in range(500):
   x=rng.randrange(-1000,1000);y=rng.randrange(-1000,1000)
   r={'layer':'met1' if i%2 else 'via','box':(x,y,x+rng.randrange(1,200),y+rng.randrange(1,200)),'net':None}
   records.append(r);index.add(r)
  for _ in range(400):
   x=rng.randrange(-1000,1000);y=rng.randrange(-1000,1000);b=(x,y,x+80,y+70);spacing=rng.randrange(0,100)
   for layer in ('met1','via'):
    brute=[r for r in records if r['layer']==layer and (near(b,r['box'],spacing) or (layer=='met1' and connects(b,r['box'])))]
    indexed=list(index.query(layer,b,spacing))
    self.assertTrue(all(r in indexed for r in brute))

 def test_planner_matches_bruteforce_with_conditional_insertions(self):
  import random
  import pdn_landing_planner_v1 as module
  from unittest.mock import patch
  class Brute:
   def __init__(self,*args): self.items=[]
   def add(self,x): self.items.append(x)
   def query(self,layer,b,margin): return iter([x for x in self.items if x['layer']==layer])
  rng=random.Random(73)
  for _ in range(50):
   r=fixture()
   for i in range(30):
    x=rng.randrange(-100,200); y=rng.randrange(-30,30)
    r['obstacles'].append({'net':rng.choice([None,'VDD','VSS']),'layer':rng.choice(['met1','met2','via']),'box':[x,y,x+10,y+10]})
   indexed=module.plan(r)
   with patch.object(module,'SpatialIndex',Brute): brute=module.plan(r)
   self.assertEqual(indexed,brute)
