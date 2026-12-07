"""Pure protocol/ancestry dispatch tests; no native export is fabricated."""
import copy,sys,types,unittest
from unittest.mock import patch
from pathlib import Path
sys.modules.setdefault('pya',types.ModuleType('pya'))
import postfill_source_frame_audit_saved_ap_v1 as audit

class SavedApFrame(unittest.TestCase):
 def setUp(self):
  self.q={'schema':'acg.postfill-source-frame-audit-request.v2','exportProtocol':'acg.saved-ap-fill.v1','eligibleForFlow':False}
  self.export={'schema':'acg.postfill-native-export-request.v2','fillProtocol':'acg.saved-ap-fill.v1','branch':'treatment'}
  self.fill={'detailProtocol':'acg.saved-ap-detail.v1','branch':'treatment','replay':{'plan':{'path':'/plan','sha256':'bound'}}}
 def test_exact_dispatch_and_legacy_preserved(self):
  old=types.ModuleType('old');new=types.ModuleType('new')
  with patch.dict(sys.modules,{'postfill_export_provenance_v8':old,'postfill_export_provenance_saved_ap_v1':new}):
   self.assertEqual(audit.export_verifier(self.q),(new,'acg.postfill-source-frame-audit-result.v2'))
   self.assertEqual(audit.export_verifier({'schema':'acg.postfill-source-frame-audit-request.v1','eligibleForFlow':False}),(old,'acg.postfill-source-frame-audit-result.v1'))
 def test_unknown_or_mixed_protocol_rejected(self):
  for q in ({**self.q,'exportProtocol':'unknown'},{**self.q,'schema':'acg.postfill-source-frame-audit-request.v1'},{**self.q,'eligibleForFlow':True},{k:v for k,v in self.q.items() if k!='exportProtocol'}):
   with self.assertRaises(ValueError):audit.export_verifier(q)
 def test_same_branch_exact_protocol_plan_only(self):
  self.assertEqual(audit.verify_export_lineage(self.q,self.export,self.fill),self.fill['replay']['plan'])
  self.assertEqual(audit.verify_export_lineage({'schema':'acg.postfill-source-frame-audit-request.v1'},{'branch':'reference'},{'branch':'reference','replay':{'plan':'old'}}),'old')
 def test_crossbranch_and_each_lineage_tag_rejected(self):
  for key in ('branch','schema','fillProtocol'):
   e=copy.deepcopy(self.export);e[key]='wrong'
   with self.assertRaises(ValueError):audit.verify_export_lineage(self.q,e,self.fill)
  for key in ('branch','detailProtocol'):
   f=copy.deepcopy(self.fill);f[key]='wrong'
   with self.assertRaises(ValueError):audit.verify_export_lineage(self.q,self.export,f)
 def test_legacy_cannot_accept_saved_ap(self):
  q={'schema':'acg.postfill-source-frame-audit-request.v1'}
  with self.assertRaises(ValueError):audit.verify_export_lineage(q,self.export,self.fill)
 def test_transitive_closure_binds_both_real_verifiers_and_saved_ancestry(self):
  import physical_continuation_closure_v1 as closure
  refs=closure.closure([Path(audit.__file__)])
  names={Path(p).name for p in refs}
  self.assertTrue({'postfill_export_provenance_v8.py','postfill_export_provenance_saved_ap_v1.py','physical_fill_provenance_saved_ap_v1.py','saved_ap_fill_lineage_v1.py','saved_ap_detail_request_v1.py'}<=names)

if __name__=='__main__':unittest.main()
