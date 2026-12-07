import importlib.util,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import m02_7t_latch_assembly_v1 as assembly
import m02_7t_latch_physical_v1 as physical
import m02_7t_latch_measure_v1 as functional
import m02_7t_latch_timing_v1 as timing

class HandoffTests(unittest.TestCase):
 def test_real_boundary(self):
  b=physical.boundary({'parentBoundsNm':[4600,3400,66460,5500]})
  self.assertEqual(b['sizeDbu'],[66540,2100]);self.assertEqual(b['sourceOriginDbu'],[1890,3400]);self.assertEqual(b['sourceGdsSha256'],physical.GDS_SHA)
 def test_boundary_rejects_wrong_height_and_grid(self):
  for box in ([4600,3400,66460,6100],[4600,3400,66461,5500]):
   with self.assertRaises(ValueError):physical.boundary({'parentBoundsNm':box})
 def test_gds_hash_prerequisite_no_status_only(self):
  with tempfile.TemporaryDirectory() as tmp:
   w=Path(tmp)
   (w/'candidate.gds').write_bytes(b'not actual GDS')
   with patch.object(assembly,'checked_work'):
    with self.assertRaisesRegex(ValueError,'input drift'):physical.prerequisite(w)
 def test_true_negative_latch_timing_edges(self):
  cfg={'models':{'entry':{'path':'/model'}}}
  for arc in ('D_rise','D_fall','G_rise','G_fall'):
   d=timing.deck(cfg,Path('/raw-7t.rc'),arc,5e-12,Path('/trace'))
   self.assertIn('Xdut VSS D GATE_N Q VDD research_7t_latch_n_v1',d)
   self.assertIn('Cload Q 0 10f',d);self.assertIn('set\ntran',d)
   self.assertIn('TRIG v('+('D' if arc.startswith('D') else 'GATE_N')+') VAL=.9 '+('RISE' if arc=='D_rise' else 'FALL'),d)
 def test_waveform_header_skipped_columns_exact(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'wave';p.write_text('time Q D G I\n'+''.join(f'{i} 0 0 1.8 0\n' for i in range(101)))
   self.assertEqual(len(functional.waveform(p)),101)
   p.write_text(''.join('0 0 0\n' for _ in range(101)))
   with self.assertRaises(ValueError):functional.waveform(p)
 def test_no_long_native_solve_or_admission(self):
  for module in (physical,functional,timing):
   s=Path(module.__file__).read_text()
   self.assertNotIn('autocell --',s)
  self.assertIn("'eligibleForFlow':False",Path(timing.__file__).read_text())
 def test_pinned_real_pex_contract(self):
  self.assertEqual(physical.tools.PEX_DRIVER_SHA,'1d2870da4040179c500ad8248c577d012981262e9ba5856b7ffc72c306160c03')
  self.assertEqual(list(physical.PORTS),['D','GATE_N','Q','VDD','VSS'])
if __name__=='__main__':unittest.main()
