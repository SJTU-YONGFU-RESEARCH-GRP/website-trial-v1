import copy
import unittest
from postfill_merge_frame_binding_saved_ap_v1 import validate

class FrameBindingTest(unittest.TestCase):
 def setUp(self):
  self.e={k:{'path':k,'sha256':k} for k in ('request','producer','invocation','execution','lease')}
  self.inv={'path':'inv','sha256':'i'};self.ar={'path':'audit','sha256':'a'}
  m={'gds':{'path':'g','sha256':'g'},'lef':{'path':'l','sha256':'l'},'top':'cell'}
  self.merge={'frameAuditRequest':self.ar,'masters':{'cell':m},**{v:self.e[k] for k,v in (('request','exportRequest'),('producer','exportResult'),('invocation','exportInvocation'),('execution','exportExecution'),('lease','exportLease'))}}
  self.req={'schema':'acg.postfill-source-frame-audit-request.v2','exportProtocol':'acg.saved-ap-fill.v1','eligibleForFlow':False,'inventory':self.inv,'exportEvidence':self.e,'masters':{'cell':{**m,'sourceFrameNm':[4,5]}}}
  self.res={'schema':'acg.postfill-source-frame-audit-result.v2','exportProtocol':'acg.saved-ap-fill.v1','eligibleForFlow':False,'status':'PASS','request':self.ar,'inventory':self.inv,'masters':{'cell':{**m,'sourceFrameNm':[4,5]}}}
 def test_bound(self):self.assertEqual(validate(self.merge,self.req,self.res,self.inv),{'cell':[4,5]})
 def test_cross_branch_export_rejected(self):
  self.req['exportEvidence']=copy.deepcopy(self.e);self.req['exportEvidence']['request']['sha256']='other'
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
 def test_changed_master_rejected(self):
  self.res['masters']['cell']['gds']={'path':'other','sha256':'other'}
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
 def test_offset_mismatch_rejected(self):
  self.res['masters']['cell']['sourceFrameNm']=[4,6]
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
 def test_wrong_request_rejected(self):
  self.res['request']={'path':'audit','sha256':'wrong'}
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
 def test_missing_master_rejected(self):
  self.res['masters']={}
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
 def test_changed_inventory_rejected(self):
  self.res['inventory']={'path':'other','sha256':'other'}
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
 def test_wrong_protocol_rejected(self):
  self.req['exportProtocol']='legacy'
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
 def test_merge_offset_mismatch_rejected(self):
  self.merge['masters']['cell']['sourceFrameNm']=[0,0]
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
 def test_missing_audit_result_rejected(self):
  with self.assertRaises((KeyError,ValueError)):validate(self.merge,self.req,{},self.inv)
 def test_normalized_frame(self):
  evidence={'path':'e','sha256':'e'};self.merge['masters']['cell']['frameEvidence']=evidence
  self.req['legacyMasters']={'cell':{**self.merge['masters']['cell'],'sourceFrameNm':[0,0]}};self.req['masters']={}
  self.res['masters']['cell']={'kind':'normalized-inverse-exact-v1','gds':self.merge['masters']['cell']['gds'],'lef':self.merge['masters']['cell']['lef'],'frameEvidence':evidence,'allShapesTextPropertiesExact':True}
  self.assertEqual(validate(self.merge,self.req,self.res,self.inv),{'cell':[0,0]})
  self.res['masters']['cell']['allShapesTextPropertiesExact']=False
  with self.assertRaises(ValueError):validate(self.merge,self.req,self.res,self.inv)
if __name__=='__main__':unittest.main()
