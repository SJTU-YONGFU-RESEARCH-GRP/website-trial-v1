import pytest
from postfill_native_export_v1 import snapshot
class B:
 def xMin(self):return 0
 def yMin(self):return 0
 def xMax(self):return 10
 def yMax(self):return 20
class M:
 def getName(self):return 'M'
 def getOrigin(self):return (0,0)
class T:
 def getName(self):return 'A'
 def getSigType(self):return 'SIGNAL'
class N:
 def getName(self):return 'signal'
class IT:
 def getNet(self):return N()
 def getMTerm(self):return T()
class I:
 def __init__(self,status='PLACED'):self.status=status
 def getMaster(self):return M()
 def getName(self):return 'u1'
 def getBBox(self):return B()
 def getLocation(self):return (0,0)
 def getOrient(self):return 'R0'
 def getPlacementStatus(self):return self.status
 def getITerms(self):return [IT()]
class Block:
 def __init__(self,status='PLACED'):self.status=status
 def getInsts(self):return [I(self.status)]
 def getBTerms(self):return []
 def getDbUnitsPerMicron(self):return 1000
 def getName(self):return 'chip'
def test_actual_dynamic_inventory():
 got=snapshot(Block());assert got['masterCounts']=={'M':1} and got['masterOrigins']=={'M':[0,0]} and got['iterms']==[['u1','A','SIGNAL','signal']]
def test_unplaced_instance_fails():
 with pytest.raises(ValueError):snapshot(Block('UNPLACED'))

def test_typed_pg_transform_and_wrong_net():
 from postfill_native_export_v1 import typed_pg_shapes
 class Point:
  def __init__(self,x,y):self.x=x;self.y=y
  def getX(self):return self.x
  def getY(self):return self.y
 class Odb:pass
 Odb.Point=Point
 class Transform:
  def apply(self,p):p.x+=30;p.y+=40
 class Layer:
  def getName(self):return 'met1'
 class Box(B):
  def getTechLayer(self):return Layer()
 class Pin:
  def getGeometry(self):return [Box()]
 class PGTerm:
  def __init__(self,typ):self.typ=typ
  def getName(self):return self.typ
  def getSigType(self):return self.typ
  def getMPins(self):return [Pin()]
 class Net:
  def __init__(self,typ,wrong=False):self.typ=typ;self.wrong=wrong
  def getName(self):return 'VSS' if self.wrong else ('VDD' if self.typ=='POWER' else 'VSS')
  def getSigType(self):return self.typ
 class PGIT:
  def __init__(self,typ,wrong=False):self.typ=typ;self.wrong=wrong
  def getMTerm(self):return PGTerm(self.typ)
  def getNet(self):return Net(self.typ,self.wrong)
 class Inst(I):
  def __init__(self,wrong=False):self.wrong=wrong
  def getITerms(self):return [PGIT('POWER',self.wrong),PGIT('GROUND')]
  def getTransform(self):return Transform()
 class PGBlock:
  def __init__(self,wrong=False):self.wrong=wrong
  def getInsts(self):return [Inst(self.wrong)]
 shapes=typed_pg_shapes(PGBlock(),Odb)
 assert len(shapes)==2 and all(s[-1]==[30,40,40,60] for s in shapes)
 with pytest.raises(ValueError,match='wrong typed PG'):typed_pg_shapes(PGBlock(True),Odb)
