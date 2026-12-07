import unittest
from types import SimpleNamespace as N
import pdn_landing_odb_v1 as m

class Layer:
 def __init__(self,n): self.n=n
 def getName(self): return self.n
class Box:
 def __init__(self,l,coords): self.l=Layer(l); self.c=coords
 def getTechLayer(self): return self.l
 def xMin(self): return self.c[0]
 def yMin(self): return self.c[1]
 def xMax(self): return self.c[2]
 def yMax(self): return self.c[3]
class Net:
 def __init__(self,n): self.n=n
 def getName(self): return self.n
 def getWire(self): return None
 def getSWires(self): return []
class Term:
 def __init__(self,n,t,l): self.n=n; self.t=t; self.l=l
 def getName(self): return self.n
 def getSigType(self): return self.t
 def getMPins(self): return [N(getGeometry=lambda:[Box(self.l,(0,0,100,20))])]
class ITerm:
 def __init__(self,n,t,l,net): self.term=Term(n,t,l); self.net=net
 def getMTerm(self): return self.term
 def getNet(self): return self.net
class Master:
 def getOrigin(self): return (0,0)
 def getObstructions(self): return [Box('met2',(10,30,50,70))]
 def getSite(self): return N(getName=lambda:'site',getWidth=lambda:30,getHeight=lambda:2100)
class Inst:
 def __init__(self):
  self.master=Master(); self.orient='R0'; self.status='PLACED'; self.terms=[ITerm('VP','POWER','met1',Net('VDD')),ITerm('VG','GROUND','met1',Net('VSS')),ITerm('A','INPUT','met2',Net('A'))]
 def getPlacementStatus(self): return self.status
 def getOrient(self): return self.orient
 def getLocation(self): return (1000,2000)
 def getTransform(self): return N(apply=lambda r: r.move(1000,2000))
 def getMaster(self): return self.master
 def getBBox(self): return Box('met1',(1000,2000,1300,4100))
 def getITerms(self): return self.terms
 def getName(self): return 'u0'
class Block:
 def __init__(self): self.inst=Inst(); self.nets=[Net('VDD'),Net('VSS')]
 def getInsts(self): return [self.inst]
 def getBTerms(self): return [N(getName=lambda:'PORT',getNet=lambda:Net('PORT'),getSigType=lambda:'INPUT',getBPins=lambda:[N(getBoxes=lambda:[Box('met3',(5,6,7,8))])])]
 def getNets(self): return self.nets
 def findNet(self,n): return next((x for x in self.nets if x.n==n),None)
class Via:
 def __init__(self,layers): self.layers=layers
 def getBoxes(self): return [Box(l,(0,0,10,10)) for l in self.layers]
class Tech:
 def __init__(self): self.v={'M1M2_PR':Via(['met1','via','met2']),'M2M3_PR':Via(['met2','via2','met3']),'M3M4_PR':Via(['met3','via3','met4'])}
 def findVia(self,n): return self.v.get(n)
 def findLayer(self,n): return Layer(n)
class Rect:
 def __init__(self,*a): self.c=list(a)
 def move(self,x,y): self.c=[self.c[0]+x,self.c[1]+y,self.c[2]+x,self.c[3]+y]
 def xMin(self): return self.c[0]
 def yMin(self): return self.c[1]
 def xMax(self): return self.c[2]
 def yMax(self): return self.c[3]
class Point:
 def __init__(self,x,y): self.x=x; self.y=y
 def move(self,x,y): self.x+=x; self.y+=y
 def getX(self): return self.x
 def getY(self): return self.y
class Odb:
 Point=Point
 def __init__(self): self.calls=[]
 def dbSWire_create(self,*a): self.calls.append(('wire',a)); return object()
 def dbSBox_create(self,*a): self.calls.append(('box',a)); return object()
def ledger():
 t=Tech(); sites=[]
 for net,x in [('VDD',100),('VSS',200)]:
  shapes=[]
  for name,via in t.v.items():
   for b in via.getBoxes(): shapes.append({'net':net,'purpose':name,'layer':b.l.n,'box':[x,0,x+10,10]})
  shapes.append({'net':net,'purpose':'area-patch','layer':'met3','box':[x,0,x+20,20]})
  sites.append({'net':net,'center':[x,0],'shapes':shapes})
 return {'schema':'acg.pdn-landing-ledger.v1','netsWithoutSelection':[],'selected':sites}
class Tests(unittest.TestCase):
 def test_collect_translates_pg_signal_and_obstruction(self):
  r=m.collect(Block(),{'VDD':'POWER','VSS':'GROUND'},Odb())
  self.assertEqual(len(r['seeds']),2)
  self.assertIn({'layer':'met3','net':None,'box':[5,6,7,8]},r['obstacles'])
  self.assertIn({'layer':'met2','net':None,'box':[1010,2030,1050,2070]},r['obstacles'])
  self.assertIn({'layer':'met2','net':None,'box':[1000,2000,1100,2020]},r['obstacles'])
 def test_retained_odb_obstruction_uses_native_point_coordinates(self):
  # Captured from the reference ODB transform probe, including negative local y.
  b=Block(); b.inst.getTransform=lambda:N(apply=lambda p:p.move(372140,296480))
  b.inst.master.getObstructions=lambda:[Box('met2',(0,-85,1380,85))]
  r=m.collect(b,{'VDD':'POWER','VSS':'GROUND'},Odb())
  self.assertIn({'layer':'met2','net':None,'box':[372140,296395,373520,296565]},r['obstacles'])
 def test_lower_layer_is_retained(self):
  b=Block(); b.inst.terms[2].term.l='li1'
  result=m.collect(b,{'VDD':'POWER','VSS':'GROUND'},Odb())
  self.assertIn({'layer':'li1','net':None,'box':[1000,2000,1100,2020]},result['obstacles'])
 def test_unplaced_and_oriented_rejected(self):
  b=Block(); b.inst.status='UNPLACED'
  with self.assertRaises(ValueError): m.collect(b,{'VDD':'POWER','VSS':'GROUND'},Odb())
  b.inst.status='PLACED'; b.inst.orient='MX'
  with self.assertRaises(ValueError): m.collect(b,{'VDD':'POWER','VSS':'GROUND'},Odb())
 def test_unknown_origin_or_layer_and_missing_pg_rejected(self):
  b=Block(); b.inst.terms.pop(1)
  with self.assertRaises(ValueError): m.collect(b,{'VDD':'POWER','VSS':'GROUND'},Odb())
  b=Block(); b.inst.terms[2].term.l='mystery'
  with self.assertRaises(ValueError): m.collect(b,{'VDD':'POWER','VSS':'GROUND'},Odb())
 def test_tech_mismatch_rejected_before_any_mutation(self):
  odb=Odb(); v=ledger(); v['selected'][1]['shapes'][0]['box']=[1,2,3,4]
  with self.assertRaises(ValueError): m.apply_ledger(Block(),Tech(),odb,v,{'VDD':'POWER','VSS':'GROUND'})
  self.assertEqual(odb.calls,[])
 def test_apply_exact_and_incomplete_ledger_rejected(self):
  odb=Odb(); m.apply_ledger(Block(),Tech(),odb,ledger(),{'VDD':'POWER','VSS':'GROUND'})
  self.assertEqual(len(odb.calls),10)
  v=ledger(); del v['netsWithoutSelection']; odb=Odb()
  with self.assertRaises(ValueError): m.apply_ledger(Block(),Tech(),odb,v,{'VDD':'POWER','VSS':'GROUND'})
  self.assertEqual(odb.calls,[])
if __name__=='__main__': unittest.main()

class TestReadback(unittest.TestCase):
 def test_digest_mismatch_fails_before_graph(self):
  from pdn_landing_readback_v1 import verify
  with self.assertRaisesRegex(ValueError,'binding'):
   verify({}, {'geometryDigest':'wrong'}, {}, ['VDD','VSS'], 'right','tech',100)
 def test_pin_mutation_rejected(self):
  from pdn_landing_readback_v1 import verify
  before={'obstacles':[],'seeds':[],'instances':1,'wires':[]}
  after=dict(before,obstacles=[{'bad':1}])
  v=ledger(); v.update(geometryDigest='geo',technologyDigest='tech')
  with self.assertRaisesRegex(ValueError,'geometry changed'):
   verify(before,v,after,['VDD','VSS'],'geo','tech',100)

class TestMconOwnership(unittest.TestCase):
 def test_retained_inv_power_cut_full_coverage(self):
  c={'layer':'mcon','box':[434845,734315,435015,734485]}
  p={'layer':'met1','box':[434700,734160,436080,734640],'net':'VDD','kind':'iterm','signalType':'POWER'}
  self.assertEqual(m.infer_mcon_owner(c,[p]),'VDD')
 def test_partial_signal_or_opposite_overlap_rejected(self):
  c={'box':[10,10,20,20]}; p={'layer':'met1','box':[0,0,30,30],'net':'VDD','kind':'iterm','signalType':'POWER'}
  for x in ({**p,'box':[11,0,30,30]},{**p,'net':'VSS','signalType':'POWER'},{**p,'net':None,'signalType':'INPUT'}):
   self.assertIsNone(m.infer_mcon_owner(c,[x]))
  for other in ({**p,'net':None,'signalType':'INPUT'}, {**p,'net':'VSS','signalType':'GROUND'}, {**p,'net':None,'kind':'obstruction'}):
   self.assertIsNone(m.infer_mcon_owner(c,[p,other]))
 def test_same_supply_coverage_with_unrelated_disjoint_metal(self):
  c={'box':[10,10,20,20]};p={'layer':'met1','box':[0,0,30,30],'net':'VSS','kind':'iterm','signalType':'GROUND'}
  self.assertEqual(m.infer_mcon_owner(c,[p,{'layer':'met1','box':[40,40,50,50],'net':None}]),'VSS')
