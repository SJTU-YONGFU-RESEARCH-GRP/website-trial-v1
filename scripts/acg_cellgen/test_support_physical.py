import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

MODULE = Path(__file__).with_name("support_physical.py")
spec = importlib.util.spec_from_file_location("support_physical", MODULE)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
BASE = Path("/home/duhaochen/dtco-m2-inputs/sky130-phase2/seam-feasibility-unit140/access-landing-v1")
TAP = Path("/home/duhaochen/AI-Core-Workshop/evidence/acg-research-transistor-free-support/tap-9t-v2")
FILLER = Path("/home/duhaochen/AI-Core-Workshop/evidence/acg-research-transistor-free-support/filler-9t-840nm-v1")
ROOT = "/home/duhaochen/.local/share/containers/storage"
RUNROOT = "/tmp/codex-podman-runtime/containers"
MUTATE = r"""
l=RBA::Layout.new;l.read('/work/input.gds');c=l.top_cell
case ENV.fetch('MUTATION')
when 'short'
 c.shapes(l.layer(68,20)).insert(RBA::Box.new(0,0,80,10800))
when 'contact'
 c.shapes(l.layer(66,44)).clear
when 'active'
 c.shapes(l.layer(65,20)).insert(RBA::Box.new(400,400,800,800))
 c.shapes(l.layer(66,20)).insert(RBA::Box.new(500,300,600,900))
else
 raise 'unknown mutation'
end
l.write('/work/output.gds')
"""

def ref(path):
    return {"path":str(path), "sha256":v.sha(path)}

def manifest(role):
    candidate, directory = ((TAP, BASE/"tap-v2-independent"/"tap") if role == "tap" else
                            (FILLER, BASE/"filler-840-independent"/"filler"))
    run = directory/"run"
    return {"role":role, "gds":ref(candidate/"candidate.gds"),
            "profile":ref(directory/"input"/"profile.json"), "summary":ref(run/"pv_summary.json"),
            "reports":{name:ref(run/"sky130_drc"/(name+".lyrdb")) for name in v.DECKS}}

class PhysicalSupportTest(unittest.TestCase):
    def test_real_filler_and_tap(self):
        for role in ("filler", "tap"):
            with self.subTest(role=role):
                result = v.validate(manifest(role), ROOT, RUNROOT)
                self.assertEqual(result["status"], "PHYSICAL_ONLY")
                self.assertEqual(result["standalone_lvs"], "NOT_PERFORMED")

    def test_evidence_binding(self):
        data=manifest("filler")
        data["gds"]["sha256"]="0"*64
        with self.assertRaises(ValueError):
            v.validate_evidence(data)
        data=manifest("tap")
        del data["reports"]["sky130A_feol"]
        with self.assertRaises(ValueError):
            v.validate_evidence(data)

    def test_actual_mutations_fail_geometry(self):
        with tempfile.TemporaryDirectory(prefix="support-mutations-") as tmp:
            work=Path(tmp)
            work.chmod(0o777)
            (work/"input.gds").write_bytes((TAP/"candidate.gds").read_bytes())
            (work/"mutate.rb").write_text(MUTATE)
            for mutation in ("short", "contact", "active"):
                with self.subTest(mutation=mutation):
                    cmd=["podman","--root",ROOT,"--runroot",RUNROOT,"run","--rm","--network=none",
                         "--cgroups=disabled","--userns=keep-id","-e","HOME=/tmp","-e","MUTATION="+mutation,
                         "-v",str(work)+":/work:rw","--entrypoint","klayout",v.IMAGE,"-b","-r","/work/mutate.rb"]
                    mutation_result=subprocess.run(cmd,capture_output=True,text=True,timeout=60)
                    self.assertEqual(mutation_result.returncode,0,mutation_result.stderr)
                    geometry=["podman","--root",ROOT,"--runroot",RUNROOT,"run","--rm","--network=none",
                              "--read-only","--cgroups=disabled","--tmpfs","/tmp:rw,mode=1777",
                              "-e","HOME=/tmp","-e","SUPPORT_ROLE=tap",
                              "-v",str(work/"output.gds")+":/input/candidate.gds:ro",
                              "-v",str(v.HELPER)+":/geometry.rb:ro","--entrypoint","klayout",v.IMAGE,"-b","-r","/geometry.rb"]
                    result=subprocess.run(geometry,capture_output=True,text=True,timeout=60)
                    self.assertNotEqual(result.returncode,0, result.stdout)
                    expected={"short":"supply short","contact":"unconnected conductive component","active":"unsupported geometry"}
                    self.assertIn(expected[mutation],result.stderr)

if __name__ == "__main__":
    unittest.main()
