"""Host regressions; no native cell generation, routing or PV."""
import importlib.util,json,struct,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
P=Path(__file__).resolve().with_name("m02_7t_latch_assembly_v1.py")
spec=importlib.util.spec_from_file_location("latch7",P);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Latch7Test(unittest.TestCase):
 def test_real_source_exact_hashes_and_native_units(self):
  m.check_refs(m.PINNED);s=m.flat_spice();mos=[x.split() for x in s.splitlines() if x.startswith("X")]
  self.assertEqual(len(mos),18);self.assertTrue(all("w=1u" in x or "w=0.65u" in x for x in mos))
  self.assertTrue(all("l=0.15u" in x for x in mos));self.assertEqual(s.splitlines()[0],".subckt "+m.CELL+" D GATE_N Q VDD VSS")
 def test_negative_gate_latch_truth_and_hold(self):
  def stable(d,g):
   result=[]
   for q in (0,1):
    for qb in (0,1):
     e=1-g;sb=1-(d&e);rb=1-(sb&e)
     if q==1-(sb&qb) and qb==1-(rb&q):result.append((q,qb))
   return result
  for d in (0,1):
   self.assertEqual(stable(d,0),[(d,1-d)])
   self.assertEqual(sorted(stable(d,1)),[(0,1),(1,0)])
 def test_all_native_coordinate_records_exact_integer_nm(self):
  self.assertGreater(m.integer_nm_grid(m.NAND),100)
  self.assertGreater(m.integer_nm_grid(m.INV),100)
 def test_fractional_nm_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/"tiny.gds";p.write_bytes(struct.pack(">HBBii",12,16,3,4,5))
   with self.assertRaisesRegex(ValueError,"fractional"):m.integer_nm_grid(p)
 def test_drift_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/"source";p.write_text("old");refs={str(p):m.sha(p)};p.write_text("new")
   with self.assertRaisesRegex(ValueError,"input drift"):m.check_refs(refs)
 def test_separate_lef_libraries_and_no_9t_parent(self):
  self.assertIn("d/(kind+'.lef')",m.CARDS)
  self.assertEqual(m.PINNED[str(m.NAND)],"eb18b7f06f482e17656fa661c405e442a1077d6e5c296e8e5dbcdd5da80752a2")
  self.assertNotIn("b248",str(m.PINNED))
 def test_merge_adapter_exact_scope(self):
  spec=importlib.util.spec_from_file_location("dff",P.with_name("dff_official_assembly.py"));d=importlib.util.module_from_spec(spec);spec.loader.exec_module(d)
  old=d.MERGE_TEMPLATE;new=m.merge_template(old)
  self.assertIn("PINS 3 ;",new);self.assertIn("'mosCount': 18",new);self.assertNotIn("6100",new)
  self.assertIn("'mosCount': 70",old);self.assertIn("PINS 4 ;",old)
  with self.assertRaisesRegex(ValueError,"upstream"):m.merge_template("unknown")
 def test_prepare_exact_ports_power_bridges_and_bounded_route(self):
  with tempfile.TemporaryDirectory() as d:
   w=Path(d);m.put(w/"inputs.json",{"refs":{}})
   cs={"inv":{"master":"INV","widthNm":6780,"railStartNm":0},"nand":{"master":"NAND","widthNm":12420,"railStartNm":660}}
   m.put(w/"cards.json",cs);m.prepare(w)
   plan=json.loads((w/"plan.json").read_text());self.assertEqual(len(plan["instances"]),5)
   self.assertEqual(plan["mosCount"],18);self.assertEqual(plan["rowHeightNm"],2100)
   de=(w/"cell.def").read_text();self.assertIn("PINS 3 ;",de);self.assertNotIn("CLK",de)
   self.assertIn("( 11380 5500 ) ( 13390 * )",de)
   self.assertIn("set_thread_count 1",(w/"route.tcl").read_text())
   self.assertIn("-droute_end_iter 30",(w/"route.tcl").read_text())
   self.assertEqual(json.loads((w/"prepared.json").read_text())["independentPV"],"NOT_CHECKED")
 def test_timeout_leaves_other_concurrent_run_alive(self):
  from concurrent.futures import ThreadPoolExecutor
  with tempfile.TemporaryDirectory() as d,patch.object(m,"mem",return_value=128*1024**3),ThreadPoolExecutor(2) as workers:
   root=Path(d)
   short=workers.submit(m.run,root,"timeout",["/bin/sleep","20"],.1)
   valid=workers.submit(m.run,root,"valid",["/bin/sleep","1"],5)
   with self.assertRaisesRegex(RuntimeError,"failed"):short.result()
   self.assertEqual(valid.result()["exitCode"],0)
   self.assertTrue(json.loads((root/"timeout.status.json").read_text())["timedOutOrMemoryGuard"])
 def test_timeout_kills_controlled_process(self):
  with tempfile.TemporaryDirectory() as d,patch.object(m,"mem",return_value=128*1024**3):
   with self.assertRaisesRegex(RuntimeError,"failed"):m.run(Path(d),"fake",["/usr/bin/python3","-c","import time;time.sleep(30)"],.1)
   s=json.loads((Path(d)/"fake.status.json").read_text())
   self.assertTrue(s["timedOutOrMemoryGuard"]);self.assertTrue(s["processGroupAbsent"]);self.assertLess(s["elapsedSeconds"],3)
if __name__=="__main__":unittest.main()
