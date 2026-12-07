import copy,hashlib,tempfile,unittest
from pathlib import Path
import paired_split_pdn_handoff_v1 as m

def item(instance,pin,kind,net,special=False):
 return dict(instance=instance,pin=pin,type=kind,net=net,netType=(kind if net and kind in ('POWER','GROUND') else ('SIGNAL' if net else None)),special=special)
def inventory(terms):return dict(schema='acg.pg-reconnect-inventory.v1',geometryDigest='g',signalNetlistDigest='s',terminals=terms)
class Tests(unittest.TestCase):
 def setUp(self):
  self.a=inventory([item('u','p','POWER',None),item('u','g','GROUND','VSS',True),item('u','a','OTHER','sig')])
  self.b=inventory([item('u','p','POWER','VDD',True),item('u','g','GROUND','VSS',True),item('u','a','OTHER','sig')])
 def test_reconnect_positive_and_order(self):
  self.b['terminals'].reverse();self.assertEqual(m.validate_reconnect(self.a,self.b)['terminalCount'],3)
 def test_reconnect_missing_pg(self):
  self.b['terminals'].pop(0)
  with self.assertRaises(ValueError):m.validate_reconnect(self.a,self.b)
 def test_reconnect_wrong_pg_and_signal(self):
  for key,value in [('net','VSS'),('netType','SIGNAL'),('special',False)]:
   b=copy.deepcopy(self.b);b['terminals'][0][key]=value
   with self.assertRaises(ValueError):m.validate_reconnect(self.a,b)
  b=copy.deepcopy(self.b);b['terminals'][2]['net']='else'
  with self.assertRaises(ValueError):m.validate_reconnect(self.a,b)
 def test_reconnect_geometry_changed(self):
  self.b['geometryDigest']='changed'
  with self.assertRaises(ValueError):m.validate_reconnect(self.a,self.b)
 def test_native_final_audit_closed_until_gds_producer_bound(self):
  with self.assertRaises(NotImplementedError):m.audit_final_native(None,None,None,None,None,None)
 def test_pre_cts_lineage_rejected(self):
  with self.assertRaises(ValueError):m.validate_lineage({'sha256':'old'},'reference',{})
 def test_final_gds_actual_master_closure(self):
  with tempfile.TemporaryDirectory() as d:
   refs=[]
   for name in ('a.odb','chip.gds'):
    p=Path(d)/name;p.write_text(name);refs.append({'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
   c=dict(schema='acg.actual-routed-gds-closure.v1',finalOdb=refs[0],actualGds=refs[1],actualMasterCounts={'BUF':1},allActualMastersPresent=True,physicalUnionExact=True,textIdentityExact=True,kind='postfill-routed-chip-export',eligibleForFlow=False)
   self.assertEqual(m.validate_actual_gds_closure(*refs,c,{'BUF':1}),['BUF'])
   for key,bad in [('actualMasterCounts',{'BUF':2}),('kind','common-superset'),('physicalUnionExact',False),('textIdentityExact',False)]:
    x=copy.deepcopy(c);x[key]=bad
    with self.assertRaises(ValueError):m.validate_actual_gds_closure(*refs,x,{'BUF':1})
   Path(refs[1]['path']).write_text('changed')
   with self.assertRaises(ValueError):m.validate_actual_gds_closure(*refs,c,{'BUF':1})
if __name__=='__main__':unittest.main()
