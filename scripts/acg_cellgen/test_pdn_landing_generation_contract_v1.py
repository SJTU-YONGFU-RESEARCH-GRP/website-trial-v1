import json,tempfile,unittest
from unittest.mock import patch
import pdn_landing_split_readback_v1 as readback
from pathlib import Path
from pdn_landing_generation_contract_v1 import NAMES,digest,validate_checkpoint
class CheckpointTest(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.p=Path(self.t.name);self.req={'outputDir':str(self.p)}
  for n in NAMES:(self.p/n).write_text(n)
  self.r={'schema':'acg.placed-pdn-generation-result.v1','status':'CHECKPOINT_ONLY','diagnosticOnly':True,'eligibleForFlow':False,'requestSha256':'abc','artifacts':{str(self.p/n):digest(self.p/n) for n in NAMES}}
  self.r['candidateOdbSha256']=self.r['artifacts'][str(self.p/'candidate.odb')];self.save()
 def tearDown(self):self.t.cleanup()
 def save(self):(self.p/'generation-result.json').write_text(json.dumps(self.r))
 def test_valid(self):self.assertEqual(validate_checkpoint(self.req,'abc')['status'],'CHECKPOINT_ONLY')
 def test_changed_candidate(self):
  (self.p/'candidate.odb').write_text('changed')
  with self.assertRaises(ValueError):validate_checkpoint(self.req,'abc')
 def test_missing_artifact(self):
  self.r['artifacts'].pop(str(self.p/'ledger.json'));self.save()
  with self.assertRaises(ValueError):validate_checkpoint(self.req,'abc')
 def test_wrong_request_and_scope(self):
  with self.assertRaises(ValueError):validate_checkpoint(self.req,'wrong')
  self.r['eligibleForFlow']=True;self.save()
  with self.assertRaises(ValueError):validate_checkpoint(self.req,'abc')
 def test_readback_rejects_changed_checkpoint_binding(self):
  request=self.p/'request.json';request.write_text(json.dumps(self.req))
  self.r['requestSha256']=digest(request);self.save()
  names={'candidate':'candidate.odb','striped':'striped-checkpoint.odb','ledger':'ledger.json','extensions':'stripe-extensions.json','candidates':'edge-candidates.json','rejected':'rejected-stripe-extensions.json','operands':'edge-operands-digest.json'}
  paths={k:str(self.p/v) for k,v in names.items()}
  for key in ('script','runner','supervisor','openroad'):
   path=self.p/key;path.write_text(key);paths[key]=str(path)
  paths.update(originalRequest=str(request),generationResult=str(self.p/'generation-result.json'))
  m={'schema':'acg.pdn-readback-resume.v1','eligibleForFlow':False,**paths};m['bindings']={v:digest(v) for v in paths.values()}
  with patch.object(readback,'validate',lambda req:None):
   readback.check(m)
   m['candidate']=str(self.p/'striped-checkpoint.odb')
   with self.assertRaises(ValueError):readback.check(m)
 def test_original_generation_unchanged(self):
  root=Path(__file__).parent; marker=" odb_path=out/'candidate.odb'"
  self.assertEqual((root/'pdn_landing_stage_v8.py').read_text().split(marker)[0],(root/'pdn_landing_generation_stage_v1.py').read_text().split(marker)[0])
 def test_candidate_identity(self):
  self.r['candidateOdbSha256']='bad';self.save()
  with self.assertRaises(ValueError):validate_checkpoint(self.req,'abc')
if __name__=='__main__':unittest.main()
