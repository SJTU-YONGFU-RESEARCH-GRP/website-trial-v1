import pytest
import postfill_master_inventory_v3 as inv
import support_role_integration_v1 as support
import support_role_resolver as resolver
class Master:
 def getName(self):return 'TAP'
class Inst:
 def getName(self):return 'tap0'
 def getMaster(self):return Master()
 def getOrient(self):return 'R0'
 def getPlacementStatus(self):return 'PLACED'
 def getITerms(self):return [Term('VDD','POWER'),Term('VSS','GROUND')]
class Port:
 def __init__(self,n,t):self.n=n;self.t=t
 def getName(self):return self.n
 def getSigType(self):return self.t
class Net(Port):
 def isSpecial(self):return True
class Term:
 def __init__(self,n,t):self.n=n;self.t=t
 def getMTerm(self):return Port(self.n,self.t)
 def getNet(self):return Net(self.n,self.t)
class Block:
 def getInsts(self):return [Inst()]
def test_only_authenticated_physical_only_master_is_accepted(tmp_path,monkeypatch):
 p=tmp_path/'cells';p.write_text('')
 monkeypatch.setattr(inv,'checked',lambda _:p)
 monkeypatch.setattr(support,'recheck',lambda _:None)
 monkeypatch.setattr(support,'selected_support_audit',lambda *_:None)
 monkeypatch.setattr(resolver,'lef_blocks',lambda *_:{'TAP':{}})
 monkeypatch.setattr(resolver,'lib_groups',lambda *_:{'INV':{}})
 manifest={'finalAllowedMasters':['TAP'],'closureAudit':{'customLefFiles':[{}],'customLibertyFiles':[{}]}}
 report={'supportMasters':[]}
 with pytest.raises(ValueError,match='absent from selected'):inv.final_native_inventory(Block(),manifest,report,[])
 result=inv.final_native_inventory(Block(),manifest,report,['TAP'])
 assert result['masterCounts']=={'TAP':1}
 manifest['finalAllowedMasters']=['TAP','UNRELATED']
 with pytest.raises(ValueError,match='absent from selected'):inv.final_native_inventory(Block(),manifest,report,['TAP'])
