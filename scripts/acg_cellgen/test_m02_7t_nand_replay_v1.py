import importlib.util,json,pathlib,tempfile,unittest
P=pathlib.Path
spec=importlib.util.spec_from_file_location('replay',P(__file__).with_name('m02_7t_nand_replay_v1.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class ReplayTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=P(self.tmp.name);self.src=self.root/'capsule';self.src.mkdir()
  (self.src/'runtime/bin').mkdir(parents=True);(self.src/'pv-inputs').mkdir()
  self.java=self.root/'java';self.java.write_bytes(b'java')
  self.native=self.root/'native';self.native.write_bytes(b'unchanged native')
  self.jar=self.root/'original.jar';self.jar.write_bytes(b'original converter')
  self.net=self.root/'reference.sp';self.net.write_bytes(b'actual reference bytes')
  (self.src/'runtime/bin/java').symlink_to(self.java)
  (self.src/'runtime/bin/ascii2gdsii.jar').write_bytes(self.jar.read_bytes())
  (self.src/'pv-inputs/nand.sp').write_bytes(self.net.read_bytes())
  (self.src/'run.py').write_text('# no native execution during preparation\n')
  (self.src/'watchdog.py').write_text('start=time.monotonic(); seen=set();\ntime.sleep(.02)\n')
  self.plan=dict(schemaVersion='acg.m02.7t-repair.v1',noRetry=True,cpu=41,nativeTimeoutSeconds=240,pvTimeoutSeconds=120,totalTimeoutSeconds=390,refs={str(x):m.digest(x) for x in [self.java,self.native,self.jar,self.net]},argv=[str(self.native),'--output',str(self.src/'generation-output')],pvArgv=['podman','-v',str(self.src/'pv-output')+':/out:rw'],cwd=str(self.src/'runtime'),sourceBinarySha256=m.digest(self.native),controllerSha256=m.digest(self.src/'run.py'),supervisorSha256=m.digest(self.src/'watchdog.py'))
  self.save()
 def save(self):
  (self.src/'plan.json').write_text(json.dumps(self.plan));self.sha=m.digest(self.src/'plan.json')
 def tearDown(self):self.tmp.cleanup()
 def prepare(self):return m.prepare(self.src,self.sha,self.root/'fresh')
 def test_prepare_retains_inputs_and_relocates_only_current_output(self):
  before={str(x):x.read_bytes() for x in [self.java,self.native,self.jar,self.net]}
  out=self.prepare();fresh=self.root/'fresh'
  self.assertEqual(out['argv'][0],str(self.native));self.assertEqual(out['argv'][-1],str(fresh/'generation-output'))
  self.assertEqual(out['pvArgv'][-1],str(fresh/'pv-output')+':/out:rw')
  self.assertEqual(out['refs'],self.plan['refs']);self.assertFalse((fresh/'receipt.json').exists())
  self.assertEqual(before,{str(x):x.read_bytes() for x in [self.java,self.native,self.jar,self.net]})
 def test_monitor_derivative_is_bound_and_propagates_controller_failure(self):
  out=self.prepare();text=(self.root/'fresh/watchdog.py').read_text()
  self.assertIn('os.nice(19)',text);self.assertIn('time.sleep(.2)',text);self.assertIn('sys.exit(0 if',text)
  self.assertEqual(out['supervisorSha256'],m.digest(self.root/'fresh/watchdog.py'))
  self.assertEqual(out['sourceSupervisorSha256'],self.plan['supervisorSha256'])
 def test_wrong_plan_digest_fails_before_write(self):
  with self.assertRaisesRegex(ValueError,'plan digest'):m.prepare(self.src,'0'*64,self.root/'fresh')
  self.assertFalse((self.root/'fresh').exists())
 def test_input_drift_fails_before_write(self):
  self.native.write_bytes(b'different executable')
  with self.assertRaisesRegex(ValueError,'input drift'):self.prepare()
  self.assertFalse((self.root/'fresh').exists())
 def test_controller_drift_fails_before_write(self):
  (self.src/'run.py').write_text('changed controller')
  with self.assertRaisesRegex(ValueError,'controller digest'):self.prepare()
 def test_changed_bounds_and_retries_are_rejected(self):
  for key,value in [('nativeTimeoutSeconds',241),('cpu',40),('noRetry',False)]:
   original=self.plan[key];self.plan[key]=value;self.save()
   with self.assertRaises(ValueError):self.prepare()
   self.plan[key]=original
 def test_existing_destination_is_immutable(self):
  destination=self.root/'fresh';destination.mkdir();(destination/'keep').write_text('preserve')
  with self.assertRaisesRegex(ValueError,'already exists'):self.prepare()
  self.assertEqual((destination/'keep').read_text(),'preserve')
 def test_runtime_converter_drift_is_rejected(self):
  (self.src/'runtime/bin/ascii2gdsii.jar').write_bytes(b'wrong')
  with self.assertRaisesRegex(ValueError,'converter'):self.prepare()
if __name__=='__main__':unittest.main()
