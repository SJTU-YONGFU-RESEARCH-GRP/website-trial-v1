import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import physical_continuation_saved_ap_advance_v2 as m
import physical_continuation_closure_v1 as closure

def ref(p):return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
class Tests(unittest.TestCase):
 def test_merge_closure_includes_authenticated_sources(self):
  p=Path(m.__file__).parent
  names={'postfill_gds_merge_saved_ap_v1.py','postfill_merge_runner_saved_ap_v1.py','postfill_merge_provenance_saved_ap_v1.py','postfill_merge_frame_binding_saved_ap_v1.py','postfill_source_frame_audit_saved_ap_v1.py'}
  roots=[p/n for n in names];b=closure.closure(roots)
  self.assertTrue(names.issubset({Path(x).name for x in b}))
  for name in names:
   b2=dict(b);b2.pop(str((p/name).resolve()))
   with self.assertRaises(ValueError):closure.require(b2,roots)
 def test_failed_or_wrong_branch_export_rejected(self):
  with tempfile.TemporaryDirectory() as t:
   p=Path(t);q=p/'q';q.write_text(json.dumps({'branch':'treatment'}));e=p/'e';e.write_text(json.dumps({'request':ref(q)}));base=p/'base';base.write_text('{}');spec=p/'spec';spec.write_text(json.dumps({'schema':'acg.saved-ap-merge-advance.v1','branch':'reference','eligibleForFlow':False,'baseConfig':ref(base),'predecessorEvidence':ref(e)}))
   with self.assertRaises(ValueError):m.prepare_merge(ref(spec),str(p/'out'))
   self.assertFalse((p/'out').exists())
   q.write_text(json.dumps({'branch':'reference'}));e.write_text(json.dumps({'request':ref(q)}));spec.write_text(json.dumps({'schema':'acg.saved-ap-merge-advance.v1','branch':'reference','eligibleForFlow':False,'baseConfig':ref(base),'predecessorEvidence':ref(e)}))
   with patch.object(m.merge_prepare,'prepare',side_effect=ValueError('failed actual export')):
    with self.assertRaises(ValueError):m.prepare_merge(ref(spec),str(p/'out2'))
   self.assertFalse((p/'out2'/'prepared'/'request.json').exists())
if __name__=='__main__':unittest.main()
