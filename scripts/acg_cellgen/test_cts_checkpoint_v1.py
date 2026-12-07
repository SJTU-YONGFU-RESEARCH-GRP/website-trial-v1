import json,os,signal,subprocess,sys,tempfile,time,unittest
from pathlib import Path
import cts_checkpoint_v1 as c
import paired_cts_diagnostic_v1 as d
from cts_library_merge_v1 import merge_research
class Inputs(unittest.TestCase):
 def lib(self,cap):
  return 'capacitive_load_unit (1.0000000000,"pf");\ncell (B) {\npin (A) { direction:"input"; '+cap+' }\n}'
 def test_directional_envelope_and_vendor_unit(self):
  self.assertEqual(d.input_inventory(self.lib('rise_capacitance:.002; fall_capacitance:.003;'),set()),{'B/A':3e-15})
 def test_directional_missing_invalid_and_unit(self):
  for cap in ('rise_capacitance:.002;','rise_capacitance:nan; fall_capacitance:.003;'):
   with self.assertRaises(ValueError):d.input_inventory(self.lib(cap),set())
  for unit in ('2,pf','1,ff'):
   with self.assertRaises(ValueError):d.input_inventory(self.lib('capacitance:.002;').replace('1.0000000000,"pf"',unit),set())
 def test_unavailable_cannot_hide_directional_cap(self):
  with self.assertRaises(ValueError):d.input_inventory(self.lib('rise_capacitance:.002; fall_capacitance:.003;'),{'B/A'})
 def test_exact_cell_and_template_merge(self):
  a='library (a) { capacitive_load_unit(1,pf);\nlu_table_template (t) { variable_1:input_net_transition; }\ncell (A) {\npin (I) {direction:input; capacitance:.002;}\n}\n}'
  merged=merge_research([a,a])
  self.assertEqual(merged.count('cell (A)'),1)
  with self.assertRaisesRegex(ValueError,'conflicting'):merge_research([a,a.replace('capacitance:.002','capacitance:.003')])
 def test_selected_role_functions(self):
  lib='library (L) {\n'+ '\n'.join('cell ('+n+') {\npin (A) {direction:input;}\npin (Y) {direction:output; function:"'+f+'";}\n}' for n,f in [('H','1'),('L','0'),('B','A'),('I','!A')])+'}'
  roles={k:[n,'Y'] for k,n in [('tie_high','H'),('tie_low','L'),('cts_buffer','B'),('cts_inverter','I')]}
  c.validate_roles(lib,roles)
  with self.assertRaises(ValueError):c.validate_roles(lib.replace('function:"A"','function:"!A"'),roles)
 def test_tie_unused_dual_output_and_sink_guard(self):
  text=c.tie_tcl({'tie_high':['T','HI'],'tie_low':['T','LO']},True)
  self.assertIn('UNUSED_NULL',text)
  self.assertIn('acg_tie_class $drivers $owned $sinks $btypes $other',text)
 def test_native_pin_mismatch(self):
  lib='cell (B) {\npin (A) {direction:input;}\n}'
  lef='MACRO B\n SIZE 1 BY 2;\n PIN A\n DIRECTION OUTPUT;\n END A\nEND B'
  with self.assertRaisesRegex(ValueError,'direction'):c.native_inventory(lib,[lef],['B'])
class Smoke(unittest.TestCase):
 def test_ui_slew_and_si_cap_are_not_interchangeable(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'raw'
   good='pin\tslewRise\tslewFall\ttotalCap\nA\t0.1\t0.1\t2e-15\nX\t0.2\t0.2\t2e-14\n'
   p.write_text(good);self.assertEqual(c.validate_smoke(p)['outputLoadF'],2e-14)
   for bad in (good.replace('2e-14','.02'),good.replace('0.1','1e-10')):
    p.write_text(bad)
    with self.assertRaises(ValueError):c.validate_smoke(p)
class Revalidation(unittest.TestCase):
 def test_changed_input_cannot_retain_success_status(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);plan=root/'plan';lease=root/'lease';lease.write_text('{}')
   plan.write_text(json.dumps(dict(schemaVersion='acg.checkpoint-cts-diagnostic.v1',publishPpa=False,branchTimeoutSeconds=600,openroad={'path':'unused'})))
   changed=[False]
   def checked(ref):
    if changed[0] and ref['path']==str(plan):raise ValueError('input changed')
    return Path(ref['path'])
   def run(argv,log,timeout,process):
    work=Path(log).parent;Path(log).write_text('ACG_CTS_DIAGNOSTIC_COMPLETE')
    for name in ('pins.tsv','4_cts.odb','4_cts.def','4_cts.v'):(work/name).write_text('retained')
    process['groupAbsent']=True;changed[0]=True
   with patch.object(c,'checked',side_effect=checked),patch.object(c,'render_smoke',return_value=''),patch.object(c,'render',return_value=('',{},{})),patch.object(c,'run_native',side_effect=run),patch.object(c,'validate_smoke',return_value={}),patch.object(c.scoped,'readback',return_value={}):
    c.execute({'path':str(plan),'sha256':'0'*64},{'path':str(lease),'sha256':'0'*64},root/'output')
   receipt=json.loads((root/'output/receipt.json').read_text())
   self.assertEqual(receipt['status'],'FAILED');self.assertFalse(receipt['inputsUnchanged'])
   self.assertTrue(all(b['status']=='FAILED_INPUT_REVALIDATION' for b in receipt['branches'].values()))
class Processes(unittest.TestCase):
 def test_timeout_reaps_child_group(self):
  with tempfile.TemporaryDirectory() as tmp:
   p={}
   with self.assertRaises(subprocess.TimeoutExpired):
    c.run_native([sys.executable,'-c','import time;time.sleep(30)'],Path(tmp)/'log',.05,p)
   self.assertTrue(p['groupAbsent']);self.assertEqual(p['liveMembers'],[])
 def test_signal_cancellation_reaps_group(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);report=root/'report'
   code="import json,sys;from pathlib import Path;import cts_checkpoint_v1 as c;p={}\ntry:c.run_native([sys.executable,'-c','import time;time.sleep(30)'],Path(sys.argv[1])/'log',30,p)\nexcept c.Cancelled:pass\nfinally:(Path(sys.argv[1])/'report').write_text(json.dumps(p))"
   proc=subprocess.Popen([sys.executable,'-c',code,str(root)],stdout=subprocess.PIPE,text=True,env=dict(os.environ,PYTHONPATH=str(Path(c.__file__).parent)))
   line=proc.stdout.readline();self.assertIn('pgid',line)
   proc.send_signal(signal.SIGTERM);proc.wait(timeout=5);proc.stdout.close()
   self.assertTrue(json.loads(report.read_text())['groupAbsent'])
if __name__=='__main__':unittest.main()

