import json,tempfile,unittest
from pathlib import Path
from pdn_landing_stage_prepare_v1 import prepare,sha
from pdn_landing_stage_v1 import validate
class Tests(unittest.TestCase):
 def test_bound_and_mutated_source_rejected(self):
  with tempfile.TemporaryDirectory() as t:
   d=Path(t); odb=d/'in.odb'; tech=Path('/home/duhaochen/dtco-m2-inputs/shared-gds-diagnostic/shared-tech.lef'); binary=d/'openroad'
   for x in (odb,binary): x.write_text(x.name)
   manifest=d/'source.json'; manifest.write_text(json.dumps({'bindings':{str(odb):sha(odb),str(tech):sha(tech)}}))
   req=d/'request.json'; out=d/'new-output'
   h=prepare(str(odb),str(tech),str(manifest),str(binary),str(out),str(req),500)
   self.assertEqual(h,sha(req)); validate(json.loads(req.read_text()))
   odb.write_text('modified')
   with self.assertRaisesRegex(ValueError,'binding changed'): validate(json.loads(req.read_text()))
   with self.assertRaises(ValueError): prepare(str(odb),str(tech),str(manifest),str(binary),str(out),str(d/'other.json'),500)
 def test_missing_input_binding_and_nonfresh_rejected(self):
  with tempfile.TemporaryDirectory() as t:
   d=Path(t); x=d/'x';x.write_text('x');m=d/'m';m.write_text(json.dumps({'bindings':{str(x):sha(x)}}))
   with self.assertRaises(ValueError):prepare(str(x),str(d/'not-bound'),str(m),str(x),str(d/'out'),str(d/'req'),1)
   with self.assertRaises(FileExistsError):prepare(str(x),str(x),str(m),str(x),str(x),str(d/'req'),1)
if __name__=='__main__':unittest.main()
