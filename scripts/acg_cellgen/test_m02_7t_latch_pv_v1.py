import json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
import m02_7t_latch_pv_v1 as pv
class AffinityBootstrapTest(unittest.TestCase):
 def test_exact_native_argv_retained_with_container_affinity(self):
  cpu=min(os.sched_getaffinity(0));native='/src/proj/autocellgen-MR/scripts/pv/run_pv.py'
  cmd=pv.affinity_argv([sys.executable,native,'--gds','/work/input.gds'],cpu)
  self.assertEqual(cmd[3:],[native,'--gds','/work/input.gds'])
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'probe.py';p.write_text('import json,os,sys;print(json.dumps([sorted(os.sched_getaffinity(0)),sys.argv[1:]]))')
   cmd[3]=str(p);r=subprocess.run(cmd,capture_output=True,text=True,timeout=5,check=True)
   self.assertEqual(json.loads(r.stdout),[[cpu],['--gds','/work/input.gds']])
 def test_refuse_unknown_native_entrypoint(self):
  with self.assertRaises(ValueError):pv.affinity_argv(['python3','arbitrary.py'],41)
if __name__=='__main__':unittest.main()
