import unittest
from pathlib import Path
from pdn_landing_stage_v1 import source_via,template
from test_pdn_landing_odb_v1 import Tech
class TestTechnologyBinding(unittest.TestCase):
 def test_request_environment_requires_exact_identity(self):
  import tempfile,hashlib
  from pdn_landing_stage_v1 import request_from_environment
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'request';p.write_text('{}');h=hashlib.sha256(p.read_bytes()).hexdigest()
   self.assertEqual(request_from_environment({'ACG_PDN_REQUEST':str(p),'ACG_PDN_REQUEST_SHA256':h}),str(p))
   with self.assertRaises(ValueError):request_from_environment({'ACG_PDN_REQUEST':str(p),'ACG_PDN_REQUEST_SHA256':'0'*64})
   with self.assertRaises(ValueError):request_from_environment({})
 def test_actual_frozen_lef_via_and_missing(self):
  text=Path('/home/duhaochen/dtco-m2-inputs/shared-gds-diagnostic/shared-tech.lef').read_text()
  shapes=source_via(text,'M1M2_PR')
  self.assertIn(('met1',(-160,-130,160,130)),shapes)
  with self.assertRaises(ValueError): source_via(text,'DOES_NOT_EXIST')
 def test_fixture_technology_is_only_site_extension(self):
  base=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/flow/platforms/sky130hd/lef/sky130_fd_sc_hd.tlef').read_text()
  fixture=Path('/home/duhaochen/dtco-m2-inputs/shared-gds-diagnostic/shared-tech.lef').read_text()
  site='SITE acg_sky130_research_w30_h2100\n  CLASS CORE ;\n  SIZE 0.03 BY 2.1 ;\n  SYMMETRY Y ;\nEND acg_sky130_research_w30_h2100\n\n'
  self.assertEqual(fixture.replace(site,''),base)
  for name in ('M1M2_PR','M2M3_PR','M3M4_PR'): self.assertEqual(source_via(base,name),source_via(fixture,name))
 def test_native_via_mismatch_fails(self):
  text=Path('/home/duhaochen/dtco-m2-inputs/shared-gds-diagnostic/shared-tech.lef').read_text()
  with self.assertRaisesRegex(ValueError,'differs from bound tech'): template(Tech(),text)
if __name__=='__main__': unittest.main()
