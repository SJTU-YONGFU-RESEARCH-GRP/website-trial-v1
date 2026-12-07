import json,tempfile,unittest
from pathlib import Path
import m02_7t_sequential_assembly_v1 as s
class SequentialAssemblyTest(unittest.TestCase):
 def test_frozen_topology_three_variants(self):
  for kind,n,mos,control in [('latch',5,18,'GATE_N'),('dff-reset',21,70,'RN'),('dff-set',21,70,'SN')]:
   cell,ports,gates,refs=s.definition(kind)
   self.assertEqual(len(gates),n);self.assertIn(control,ports)
   text=s.flat(cell,ports,gates)
   self.assertEqual(sum(l.startswith('X') for l in text.splitlines()),mos)
   self.assertIn('w=1u l=0.15u',text);self.assertNotIn('w=1e-06u',text)
 def test_real_7t_dff_preparations_and_no_qualification(self):
  with tempfile.TemporaryDirectory() as tmp:
   for kind in ('dff-reset','dff-set'):
    w=Path(tmp)/kind;s.prepare(w,kind)
    p=json.loads((w/'plan.json').read_text());r=json.loads((w/'prepared.json').read_text())
    self.assertEqual(p['rowHeightNm'],2100);self.assertEqual(len(p['instances']),21);self.assertEqual(p['mosCount'],70)
    self.assertEqual(p['status'],'PREPARED_NOT_QUALIFIED');self.assertEqual(r['physicalPV'],'NOT_CHECKED')
    self.assertEqual({i['widthNm'] for i in p['instances']},{6780,12420})
    self.assertIn('PINS 4 ;',(w/'cell.def').read_text());self.assertIn('-droute_end_iter 30',(w/'route.tcl').read_text())
    self.assertIn('SN' if kind=='dff-set' else 'RN',(w/'cell.def').read_text())
    s.checked(w)
    (w/'reference.sp').write_text('drift')
    with self.assertRaises(ValueError):s.checked(w)
 def test_reject_existing_destination(self):
  with tempfile.TemporaryDirectory() as tmp:
   with self.assertRaises(ValueError):s.prepare(Path(tmp),'dff-reset')
if __name__=='__main__':unittest.main()
