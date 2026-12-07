import hashlib,json,tempfile,unittest
from pathlib import Path
import research_supply_extraction_ancestry_v1 as v

class Tests(unittest.TestCase):
 def test_actual_three_sources_and_tampered_ref(self):
  p=Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-research-supply-extraction-proposal-v1/proposal.json')
  if not p.exists(): self.skipTest('optional retained evidence')
  x=json.loads(p.read_text()); b=json.loads(Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-research-selected-supply-binding-v2-docfix/binding.json').read_text())
  for c in x['cases']:
   self.assertEqual(v.validate(x['sourceReferences'][1],b['lef'],c['master'],c['gds'])['master'],c['master'])
   bad={**c['gds'],'sha256':'0'*64}
   with self.assertRaises(ValueError): v.validate(x['sourceReferences'][1],b['lef'],c['master'],bad)
 def test_synthetic_direct_and_tamper(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   def f(n,data):
    p=root/n;p.write_text(data);return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
   lef=f('a.lef','MACRO x\n PIN A\n DIRECTION INPUT ;\n END A\nEND x\n');gds=f('a.gds','gds')
   frame=f('frame',json.dumps({'schemaVersion':'acg.source-zero-boundary-union-frame.v1','top':'x','gds':gds,'lef':lef}))
   export=f('export',json.dumps({'schemaVersion':'acg.fresh-physical-export.v1','masters':{'x':{'top':'x','gds':gds,'lef':lef,'frameEvidence':frame}}}))
   self.assertEqual(v.validate(export,lef,'x',gds)['master'],'x')
   (root/'frame').write_text('{}')
   with self.assertRaises(ValueError): v.validate(export,lef,'x',gds)
if __name__=='__main__': unittest.main()
