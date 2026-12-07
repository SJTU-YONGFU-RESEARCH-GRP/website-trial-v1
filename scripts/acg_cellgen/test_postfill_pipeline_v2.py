import ast,json,hashlib
from pathlib import Path
import pytest
import postfill_final_native_v1 as native
import postfill_final_audit_v3 as audit

ROOT=Path(__file__).parent

def test_versioned_chain_and_persistent_tech():
 source=(ROOT/'postfill_native_export_v2.py').read_text()
 assert 'tech=Tech();d=Design(tech)' in source and 'Design(Tech())' not in source
 assert 'postfill_export_provenance_v2 import verify' in (ROOT/'postfill_gds_merge_v2.py').read_text()
 assert 'postfill_merge_provenance_v2 import verify' in (ROOT/'postfill_final_audit_v3.py').read_text()
 assert 'postfill_native_export_v2.py' in (ROOT/'postfill_export_runner_v2.py').read_text()

def test_final_audit_rejects_different_actual_odb(monkeypatch):
 monkeypatch.setattr(audit,'checked',lambda r:None)
 monkeypatch.setattr(audit,'verify_merge',lambda *args:{'inputOdb':{'path':'/wrong','sha256':'x'},'candidate':{},'masterCounts':{}})
 with pytest.raises(ValueError,match='not made from this final ODB'):
  audit.audit_block(None,None,{'path':'/final','sha256':'y'},1,2,3,4,{}, {})

def test_missing_binding_never_reaches_native(tmp_path):
 q={'schema':'acg.postfill-final-native-request.v1','eligibleForFlow':False,'bindings':{}}
 p=tmp_path/'req.json';p.write_text(json.dumps(q));h=hashlib.sha256(p.read_bytes()).hexdigest()
 with pytest.raises(ValueError,match='unbound producer'):native.run(str(p),h)

def test_request_tamper_rejected_before_native(tmp_path):
 p=tmp_path/'req.json';p.write_text('{}')
 with pytest.raises(ValueError,match='request identity'):native.run(str(p),'0'*64)

def test_final_inventory_reads_all_bound_lefs_and_liberties(monkeypatch,tmp_path):
 import postfill_master_inventory_v2 as inv
 import support_role_integration_v1 as support
 import support_role_resolver as resolver
 monkeypatch.setattr(support,'recheck',lambda r:None)
 monkeypatch.setattr(support,'selected_support_audit',lambda m,r:None)
 monkeypatch.setattr(resolver,'lef_blocks',lambda text,kind:{x:None for x in text.split()})
 monkeypatch.setattr(resolver,'lib_groups',lambda text,kind:{x:None for x in text.split()})
 monkeypatch.setattr(inv,'checked',lambda ref:Path(ref))
 files=[]
 for n,content in [('a.lef','A'),('b.lef','B'),('a.lib','A'),('b.lib','B')]:
  path=tmp_path/n;path.write_text(content);files.append(str(path))
 class Net:
  def __init__(self,n,t):self.n=n;self.t=t
  def getName(self):return self.n
  def getSigType(self):return self.t
  def isSpecial(self):return True
 class Term:
  def __init__(self,n,t):self.n=n;self.t=t
  def getMTerm(self):return self
  def getName(self):return self.n
  def getSigType(self):return self.t
  def getNet(self):return Net('VDD' if self.t=='POWER' else 'VSS',self.t)
 class Inst:
  def getName(self):return 'i'
  def getMaster(self):return self
  def getOrient(self):return 'R0'
  def getPlacementStatus(self):return 'PLACED'
  def getITerms(self):return [Term('VPWR','POWER'),Term('VGND','GROUND')]
 class Block:
  def getInsts(self):return [Inst()]
 # Separate object ensures instance and master names differ.
 instance=Inst();instance.getMaster=lambda:type('M',(),{'getName':lambda self:'B'})()
 block=Block();block.getInsts=lambda:[instance]
 manifest={'closureAudit':{'customLefFiles':files[:2],'customLibertyFiles':files[2:]},'finalAllowedMasters':['B']}
 assert inv.final_native_inventory(block,manifest,{'supportMasters':[]})['masterCounts']=={'B':1}
 manifest['finalAllowedMasters']=['A']
 with pytest.raises(ValueError,match='unapproved final master'):inv.final_native_inventory(block,manifest,{'supportMasters':[]})
 manifest['finalAllowedMasters']=['B']
 manifest['closureAudit']['customLefFiles']=files[:1]
 with pytest.raises(ValueError,match='absent from selected LEF'):inv.final_native_inventory(block,manifest,{'supportMasters':[]})

def test_fresh_audit_uses_typed_terminal_graph_and_actual_odb(monkeypatch):
 import postfill_final_audit_v4 as a
 final={'path':'/actual.odb','sha256':'x'};gds={'path':'/actual.gds','sha256':'y'};calls=[]
 monkeypatch.setattr(a,'checked',lambda r:None)
 monkeypatch.setattr(a,'verify_merge',lambda *args:{'inputOdb':final,'candidate':gds,'masterCounts':{'m':1}})
 monkeypatch.setattr(a,'final_native_inventory',lambda *args:{'masterCounts':{'m':1}})
 monkeypatch.setattr(a,'validate_actual_gds_closure',lambda *args:None)
 actual={'wires':[],'regularWires':[],'obstacles':[],'terminals':['typed']}
 monkeypatch.setattr(a,'_collect_final',lambda *args:actual)
 monkeypatch.setattr(a,'graph_shapes',lambda data,nets:(calls.append(data) or ['typed-pg']))
 monkeypatch.setattr(a,'check',lambda shapes,*args:(calls.append(shapes) or {'ok':True}))
 monkeypatch.setattr(a,'_require_pg_graph',lambda graph:None)
 monkeypatch.setattr(a,'screen_stripes',lambda *args:None)
 result=a.audit_block(None,None,final,1,2,3,4,{}, {})
 assert calls==[actual,['typed-pg']] and result['eligibleForFlow'] is False

def test_final_runner_lease_budget_and_singleton_affinity():
 import postfill_final_runner_v1 as r
 q={'timeoutSeconds':900,'output':'/native'};allocation={'schemaVersion':'acg.scheduler.allocation.v1','operation':'postfill-final-typed-pg-audit','plan':{'path':'/request','sha256':'hash'},'executionOutput':'/out','nativeOutput':'/native','threads':1,'cpu':17,'nativeWallSeconds':900,'wallSeconds':904,'geometryMutation':False,'noRetry':True}
 r.validate_allocation(allocation,'/request','hash','/out',q,{17})
 for changed,affinity in [({'cpu':18},{17}),({'threads':2},{17}),({'nativeWallSeconds':899},{17}),({'executionOutput':'/other'},{17}),({}, {17,18}),({'plan':{'path':'/wrong','sha256':'hash'}},{17})]:
  with pytest.raises(ValueError,match='allocation'):r.validate_allocation(dict(allocation,**changed),'/request','hash','/out',q,affinity)
