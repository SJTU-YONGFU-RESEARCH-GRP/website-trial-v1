import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import saved_ap_fill_lineage_v1 as m
import physical_continuation_saved_ap_advance_v1 as advance

def ref(p):return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.candidate=self.root/'candidate';self.candidate.write_text('odb')
  self.replay={'plan':{'path':'p','sha256':'h'},'receipt':{'path':'r','sha256':'h'}}
  self.glob=self.put('global',{'stage':'global','branch':'reference','splitEvidence':{'cts':self.replay}})
  self.base=self.put('base',{'stage':'detail','branch':'reference','previousRequest':self.glob})
  self.req=self.put('request',{'baseRequest':self.base});self.ev={'request_ref':self.req,'execution_ref':{},'invocation_ref':{},'result_ref':{}}
  self.result={'schema':'acg.saved-ap-detail-result.v1','branch':'reference','candidate':ref(self.candidate)}
 def tearDown(self):self.tmp.cleanup()
 def put(self,name,obj):
  p=self.root/name;p.write_text(json.dumps(obj));return ref(p)
 def verify(self,branch='reference',replay=None,candidate=None):
  with patch.object(m.detail,'verify',return_value=self.result):return m.verify(self.ev,branch,self.replay if replay is None else replay,candidate)
 def test_correct_lineage(self):self.assertEqual(self.verify()['candidate'],ref(self.candidate))
 def test_changed_candidate_rejected(self):
  self.candidate.write_text('tampered')
  with self.assertRaises(Exception):self.verify()
 def test_changed_ancestry_file_rejected(self):
  Path(self.glob['path']).write_text('{}')
  with self.assertRaises(Exception):self.verify()
 def test_wrong_branch_and_replay_rejected(self):
  with self.assertRaises(ValueError):self.verify(branch='treatment')
  with self.assertRaises(ValueError):self.verify(replay={'other':True})
 def test_candidate_identity_rejected(self):
  with self.assertRaises(ValueError):self.verify(candidate={'path':'other','sha256':'x'})
 def test_failed_detail_cannot_capture(self):
  with patch.object(advance.detail,'verify',side_effect=ValueError('failed execution')):
   with self.assertRaises(ValueError):advance.capture_detail({}, {}, {}, {}, 'reference',str(self.root/'output'))
  self.assertFalse((self.root/'output').exists())
 def test_detail_capture_requires_matching_branch_and_fresh_output(self):
  with patch.object(advance.detail,'verify',return_value=self.result):
   with self.assertRaises(ValueError):advance.capture_detail({}, {}, {}, {}, 'treatment',str(self.root/'output'))
   advance.capture_detail({}, {}, {}, {}, 'reference',str(self.root/'output'))
   with self.assertRaises(ValueError):advance.capture_detail({}, {}, {}, {}, 'reference',str(self.root/'output'))
class ExportTests(unittest.TestCase):
 def test_export_rejects_failed_fill_before_writing_request(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp); base=root/'base';base.write_text(json.dumps({'branch':'reference'})); evidence=root/'evidence';evidence.write_text('{}')
   spec=root/'spec';spec.write_text(json.dumps({'schema':'acg.saved-ap-export-advance.v1','branch':'reference','eligibleForFlow':False,'baseConfig':ref(base),'predecessorEvidence':ref(evidence)}))
   with patch.object(advance.export_prepare,'prepare',side_effect=ValueError('failed fill')):
    with self.assertRaises(ValueError):advance.prepare_export(ref(spec),str(root/'out'))
   self.assertFalse((root/'out'/'prepared'/'request.json').exists())
 def test_export_branch_override_rejected(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);base=root/'base';base.write_text(json.dumps({'branch':'treatment'}));e=root/'e';e.write_text('{}')
   spec=root/'s';spec.write_text(json.dumps({'schema':'acg.saved-ap-export-advance.v1','branch':'reference','eligibleForFlow':False,'baseConfig':ref(base),'predecessorEvidence':ref(e)}))
   with self.assertRaises(ValueError):advance.prepare_export(ref(spec),str(root/'out'))
   self.assertFalse((root/'out').exists())
if __name__=='__main__':unittest.main()
