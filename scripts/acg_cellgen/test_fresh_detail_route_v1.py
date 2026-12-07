import unittest
import fresh_detail_route_v1 as m

class PolicyTests(unittest.TestCase):
 def env(self):
  e=dict(m.FIXED, SCRIPTS_DIR='/a',PLATFORM_DIR='/b',RESULTS_DIR='/c',REPORTS_DIR='/d',LIB_FILES='/e',SC_LEF='/f',GLOBAL_ROUTE_ARGS='',DETAILED_ROUTE_ARGS='')
  return e
 def test_seed_zero(self):
  self.assertEqual(m.validate_environment(self.env())['OR_SEED'],'0')
  for k in ('OR_SEED','GRT_SEED'):
   e=self.env();e[k]='1'
   with self.assertRaises(ValueError):m.validate_environment(e)
 def test_no_extra_route_args(self):
  e=self.env();e['DETAILED_ROUTE_ARGS']='-or_seed 1'
  with self.assertRaises(ValueError):m.validate_environment(e)
 def test_no_skip_or_antenna_repair(self):
  for k in ('SKIP_DETAILED_ROUTE','SKIP_ANTENNA_REPAIR_POST_DRT'):
   e=self.env();e[k]='1' if k=='SKIP_DETAILED_ROUTE' else '0'
   with self.assertRaises(ValueError):m.validate_environment(e)

if __name__=='__main__':unittest.main()

class KernelTests(unittest.TestCase):
 def test_real_kernel_seed_survives_erasure(self):
  import json
  source=(m.global_route.SCRIPTS/'detail_route.tcl').read_text()
  metadata=json.loads((m.global_route.SCRIPTS/'variables.json').read_text())
  self.assertTrue(m.validate_pinned_kernel(source,metadata))
  metadata['OR_SEED']['stages']=[]
  with self.assertRaises(ValueError):m.validate_pinned_kernel(source,metadata)
  with self.assertRaises(ValueError):m.validate_pinned_kernel(source.replace('OR_SEED -or_seed 1','OR_SEED -or_seed 2'),metadata)
 def test_forbid_hooks_and_pdn_mutation(self):
  for key in ('PRE_DETAIL_ROUTE_TCL','POST_DETAIL_ROUTE_TCL','REPAIR_PDN_VIA_LAYER'):
   env=PolicyTests().env();env[key]='/unexpected'
   with self.assertRaises(ValueError):m.validate_environment(env)

class LifecycleTests(unittest.TestCase):
 def test_failed_first_child_stops_pair_and_records_cleanup(self):
  import json, os, sys, tempfile
  from pathlib import Path
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);out=base/'native';req=base/'request.json';lease=base/'lease.json'
   req.write_text('{}');r=m.ref(req);cpu=min(os.sched_getaffinity(0));l=m.lease_shape(r,out,cpu);lease.write_text(json.dumps(l));lr=m.ref(lease)
   q=dict(nativeRoot=str(out),environment={b:dict(os.environ) for b in m.proof.BRANCHES},stageInput={},runId='test',recipe={},commonLockSha256='x',predecessor={})
   with patch.object(m,'recheck',return_value=q), patch.object(m.os,'sched_getaffinity',return_value={cpu}), patch.object(m,'native_argv',return_value=[sys.executable,'-c','raise SystemExit(3)']):
    with self.assertRaises(RuntimeError):m.execute(r,lr,str(out))
   receipt=json.loads((out/'receipt.json').read_text());self.assertEqual(receipt['status'],'FAILED');self.assertEqual(len(receipt['branches']),1)
   case=next(iter(receipt['branches'].values()));self.assertEqual(case['process']['exitCode'],3);self.assertTrue(case['process']['groupAbsent'])
   self.assertEqual(m.read(case['processRef'])['pid'],case['process']['pid'])

 def test_wrong_cpu_rejects_before_output(self):
  import json,os,tempfile
  from pathlib import Path
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);out=base/'native';req=base/'request';req.write_text('{}');r=m.ref(req);cpu=min(os.sched_getaffinity(0));lease=base/'lease';lease.write_text(json.dumps(m.lease_shape(r,out,cpu)));lr=m.ref(lease)
   with patch.object(m,'recheck',return_value={'nativeRoot':str(out)}), patch.object(m.os,'sched_getaffinity',return_value={cpu+1}):
    with self.assertRaises(ValueError):m.execute(r,lr,str(out))
   self.assertFalse(out.exists())

 def test_signal_cleans_detached_owned_child(self):
  import json, os, subprocess, sys, tempfile, time
  from pathlib import Path
  with tempfile.TemporaryDirectory() as td:
   script='''import json,os,sys\nfrom pathlib import Path\nfrom unittest.mock import patch\nimport fresh_detail_route_v1 as m\nbase=Path(sys.argv[1]);out=base/'native';req=base/'request';req.write_text('{}');r=m.ref(req);cpu=min(os.sched_getaffinity(0));lease=base/'lease';lease.write_text(json.dumps(m.lease_shape(r,out,cpu)));lr=m.ref(lease)\nq=dict(nativeRoot=str(out),environment={b:dict(os.environ) for b in m.proof.BRANCHES},stageInput={},runId='test',recipe={},commonLockSha256='x',predecessor={})\nwith patch.object(m,'recheck',return_value=q),patch.object(m.os,'sched_getaffinity',return_value={cpu}),patch.object(m,'native_argv',return_value=[sys.executable,'-c','import time;time.sleep(60)']):\n try:m.execute(r,lr,str(out))\n except BaseException:pass\n'''
   p=subprocess.Popen([sys.executable,'-c',script,td])
   try:
    limit=time.monotonic()+8;root=Path(td)/'native'
    while time.monotonic()<limit and not list(root.glob('*-process.json')):time.sleep(.02)
    self.assertTrue(list(root.glob('*-process.json')))
    p.terminate();p.wait(timeout=8)
    receipt=json.loads((root/'receipt.json').read_text());item=next(iter(receipt['branches'].values()))
    self.assertEqual(receipt['status'],'FAILED');self.assertTrue(item['process']['groupAbsent']);self.assertFalse(m.proof.live_group_members(item['process']['pgid']))
   finally:
    if p.poll() is None:p.kill();p.wait()

class ReadbackTests(unittest.TestCase):
 def test_requires_actual_detail_seed_and_selected_buffer(self):
  from unittest.mock import patch
  with patch.object(m.units,'verify',return_value={'ok':True}):
   text='ACG_ROUTE_BUFFER_READY 1 0\ndetailed_route -output_drc f -or_seed 0 -no_pin_access\n'
   self.assertEqual(m.verify_log(text),{'ok':True})
   for bad in (text.replace('-or_seed 0','-or_seed 1'),text.replace('ACG_ROUTE_BUFFER_READY 1 0','ACG_ROUTE_BUFFER_READY 0 0'),text.replace('detailed_route','other')):
    with self.assertRaises(ValueError):m.verify_log(bad)

class RegistrationFailureTests(unittest.TestCase):
 def test_real_child_reaped_even_if_registration_fails(self):
  import json, os, sys, tempfile
  from pathlib import Path
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);out=base/'native';req=base/'request';req.write_text('{}');r=m.ref(req);cpu=min(os.sched_getaffinity(0));lease=base/'lease';lease.write_text(json.dumps(m.lease_shape(r,out,cpu)));lr=m.ref(lease)
   q=dict(nativeRoot=str(out),environment={b:dict(os.environ) for b in m.proof.BRANCHES},stageInput={},runId='test',recipe={},commonLockSha256='x',predecessor={})
   write=m.flow.write_new
   def inject(path,value):
    if str(path).endswith('-process.json'):raise OSError('registration failure')
    return write(path,value)
   with patch.object(m,'recheck',return_value=q),patch.object(m.os,'sched_getaffinity',return_value={cpu}),patch.object(m,'native_argv',return_value=[sys.executable,'-c','import time;time.sleep(60)']),patch.object(m.flow,'write_new',side_effect=inject):
    with self.assertRaisesRegex(OSError,'registration failure'):m.execute(r,lr,str(out))
   receipt=json.loads((out/'receipt.json').read_text());item=next(iter(receipt['branches'].values()))
   self.assertEqual(receipt['status'],'FAILED');self.assertTrue(item['process']['groupAbsent']);self.assertNotIn('processRef',item)

class DrtCompletionTests(unittest.TestCase):
 def test_retained_actual_zero_and_three_marker_runs(self):
  from pathlib import Path
  zero=Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-router-final-odb-guide-replay-20261117/case')
  bad=Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-drt-metrics-tiny-explicit-v1/actual')
  log=(zero/'route.log').read_text();report=(zero/'5_route_drc.rpt').read_bytes()
  self.assertEqual(m.validate_drc(report,log),0)
  three=(bad/'native.log').read_text();self.assertIn('Number of violations = 3.',three)
  self.assertTrue((bad/'route-drc.rpt').read_bytes())
  with self.assertRaises(ValueError):m.validate_drc((bad/'route-drc.rpt').read_bytes(),three)
  with self.assertRaises(ValueError):m.validate_drc(b'',three)
  # Also exercise a zero followed by a later nonzero final iteration.
  earlier_zero_later_three=log.replace('Number of violations = 0.','Number of violations = 3.').replace('Number of violations = 2.','Number of violations = 0.')
  for data,txt in ((b'unrecognized',log),(b'',log.split('[INFO DRT-0180]')[0]),(b'',log+'\n'+log), (b'',earlier_zero_later_three), (b'',log.replace('[INFO DRT-0501] Runtime:','[INFO DRT-0501] Incomplete:'))):
   with self.subTest(data=data,tail=txt[-100:]):
    with self.assertRaises(ValueError):m.validate_drc(data,txt)
