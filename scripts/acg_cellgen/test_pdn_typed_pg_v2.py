import unittest
from pdn_landing_typed_pg_v2 import graph_shapes
from pdn_landing_pg_graph_v2 import check

def item(net,typ,terminal,layer,box):
 return dict(kind='iterm',net=net,terminalNet=net,signalType=typ,terminal=terminal,instance='i',layer=layer,box=box)
def s(layer,net,b,seed=False):return dict(layer=layer,net=net,box=b,seed=seed)
class TypedPgTests(unittest.TestCase):
 def test_exact_body_metadata_and_unknown(self):
  x={'wires':[],'seeds':[], 'masterItems':[item('VDD','POWER','VPB','nwell',[0,0,10,10]),item('VSS','GROUND','VNB','pwell',[0,0,10,10])]}
  self.assertEqual(graph_shapes(x,['VDD','VSS']),[])
  x['masterItems'][0]['terminal']='VPWR'
  with self.assertRaisesRegex(ValueError,'unclassified body'):graph_shapes(x,['VDD','VSS'])
  x['masterItems'][0]['layer']='mystery'
  with self.assertRaisesRegex(ValueError,'unsupported typed PG layer'):graph_shapes(x,['VDD','VSS'])
 def graph(self):
  shapes=[]
  for net,y in [('VDD',0),('VSS',100)]:
   b=[0,y,10,y+10]
   for l in ('met1','mcon','li1'): shapes.append(s(l,net,b,l=='met1'))
   for l in ('via','met2','via2','met3','via3','met4','via4','met5'):shapes.append(s(l,net,b))
  return shapes
 def test_li1_mcon_and_met1_graph(self):
  g=self.graph();r=check(g,['VDD','VSS'],20)
  self.assertTrue(all(x['allSeedsReachMet5'] for x in r.values()))
  # LI1 through MCON is real connectivity between separate M1 islands.
  g.extend([s('li1','VDD',[10,0,20,10]),s('mcon','VDD',[10,0,20,10]),s('met1','VDD',[10,0,20,10],True)])
  self.assertTrue(check(g,['VDD','VSS'],20)['VDD']['allSeedsReachMet5'])
  g=[x for x in g if not (x['layer']=='mcon' and x['box']==[10,0,20,10])]
  # Adjacent M1 edge touches; isolate second M1 to require a cut.
  for x in g:
   if x['layer']=='met1' and x['box']==[10,0,20,10]:x['box']=[11,0,20,10]
  self.assertFalse(check(g,['VDD','VSS'],20)['VDD']['allSeedsReachMet5'])
 def test_wrong_net_and_foreign(self):
  g=self.graph();g.append(s('mcon','VSS',[0,0,10,10]))
  with self.assertRaisesRegex(ValueError,'opposite PG'):check(g,['VDD','VSS'],20)
  g=self.graph()+[s('nwell','VDD',[0,0,10,10])]
  with self.assertRaisesRegex(ValueError,'unknown layer'):check(g,['VDD','VSS'],20)
 def test_cut_requires_area(self):
  g=self.graph();g=[x for x in g if not(x['net']=='VDD' and x['layer']=='via')];g.append(s('via','VDD',[10,0,20,10]))
  self.assertFalse(check(g,['VDD','VSS'],20)['VDD']['allSeedsReachMet5'])
if __name__=='__main__':unittest.main()
