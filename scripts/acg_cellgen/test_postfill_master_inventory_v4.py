import pytest
import postfill_master_inventory_v4 as m
import physical_filler_policy_v1 as policy
import support_role_resolver as resolver

def test_library_present_but_not_lineage_selected_rejected(monkeypatch,tmp_path):
 lef=tmp_path/'x.lef';lef.write_text('lef');lib=tmp_path/'x.lib';lib.write_text('lib')
 monkeypatch.setattr(m,'checked',lambda x: x)
 monkeypatch.setattr(policy,'verify',lambda x:{'branches':{'reference':{'fill':{}}}})
 monkeypatch.setattr(resolver,'lef_blocks',lambda text,kind:{'approved':1,'fill':1,'unapproved':1})
 monkeypatch.setattr(resolver,'lib_groups',lambda text,kind:{'approved':1,'unapproved':1})
 class Master:
  def getName(self):return 'unapproved'
 class Inst:
  def getName(self):return 'wrong'
  def getMaster(self):return Master()
 class Block:
  def getInsts(self):return [Inst()]
 manifest={'branch':'reference','closureAudit':{'customLefFiles':[lef],'customLibertyFiles':[lib]},'finalAllowedMasters':['approved','fill']}
 with pytest.raises(ValueError,match='unapproved final master'):m.final_native_inventory(Block(),manifest,{},[])
