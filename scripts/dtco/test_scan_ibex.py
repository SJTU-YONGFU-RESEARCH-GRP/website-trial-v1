"""Synthetic metrics and an actual PDNSim .ok fixture test evidence validation."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("scan_ibex", Path(__file__).with_name("scan_ibex.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class Metrics(unittest.TestCase):
    def setUp(self):
        self.metrics = {"scan__timing__setup__wns": -0.5, "scan__timing__setup__tns": -3.0,
                        "scan__power__total": 0.01, "scan__design__instance__area": 200.0}
        self.ir = Path("/home/duhaochen/OpenROAD-flow-scripts/tools/OpenROAD/src/psm/test/gcd_test_vdd.ok").read_text()

    def test_parses_metrics_with_real_pdnsim_sample(self):
        result = mod.validate_metrics(self.metrics, self.ir)
        self.assertEqual(result["irDropV"], 5.04e-4)
        self.assertEqual(result["wnsNs"], -0.5)

    def test_requires_actual_wns_and_rejects_bad_metrics(self):
        del self.metrics["scan__timing__setup__wns"]
        self.metrics["scan__timing__setup__ws"] = 1.0
        with self.assertRaisesRegex(ValueError, "timing__setup__wns"):
            mod.validate_metrics(self.metrics, self.ir)
        self.metrics["scan__timing__setup__wns"] = float("nan")
        with self.assertRaisesRegex(ValueError, "finite"):
            mod.validate_metrics(self.metrics, self.ir)

    def test_router_drc_requires_final_zero_integer(self):
        key = "detailedroute__route__drc_errors"
        self.assertEqual(mod.validate_route_drc({key: 0}), 0)
        with self.assertRaises(mod.RouterDrcViolation):
            mod.validate_route_drc({key: 3})
        for metrics in ({}, {key: None}, {key: True}, {key: -1}, {key: 0.0}, {key: "0"}):
            with self.subTest(metrics=metrics), self.assertRaises(ValueError):
                mod.validate_route_drc(metrics)

    def test_rejects_missing_ir(self):
        with self.assertRaisesRegex(ValueError, "PDNSim"):
            mod.validate_metrics(self.metrics, "no report")


class Provenance(unittest.TestCase):
    def setUp(self):
        self.point = dict(lockDigest="a" * 64, geometryLockHash="f" * 64, widthUm=0.42, lengthUm=0.84,
                          s2NetlistSha256="b" * 64)
        self.physical = dict(self.point, builderIdentity="locked-builder", builderSha256="c" * 64)
        self.s3 = dict(self.point, sourceJobId="s3-job", sourceResultId="s3-result",
                       s2AuditSha256="d" * 64, libertySha256="e" * 64)

    def test_matching_provenance_is_explicitly_not_lvs(self):
        self.assertIn("no independent LVS", mod.verify_point_provenance(self.point, self.physical, self.s3))

    def test_rejects_wrong_point_and_missing_builder(self):
        self.s3["s2NetlistSha256"] = "e" * 64
        with self.assertRaisesRegex(ValueError, "mismatch"):
            mod.verify_point_provenance(self.point, self.physical, self.s3)
        self.s3["s2NetlistSha256"] = "b" * 64
        self.physical.pop("builderSha256")
        with self.assertRaisesRegex(ValueError, "builder hash"):
            mod.verify_point_provenance(self.point, self.physical, self.s3)

    def test_fixed_official_mode_requires_reference_and_disclaims_layout_matching(self):
        self.physical = {"mode": "fixed-official-layout-recharacterization", "geometryLockHash": "f" * 64, "referenceNetlistSha256": "9" * 64}
        self.s3.update(physicalMode="fixed-official-layout-recharacterization", referenceNetlistSha256="9" * 64)
        self.assertIn("not layout-verified", mod.verify_point_provenance(self.point, self.physical, self.s3))
        self.s3["referenceNetlistSha256"] = "8" * 64
        with self.assertRaisesRegex(ValueError, "reference"):
            mod.verify_point_provenance(self.point, self.physical, self.s3)
        self.s3["referenceNetlistSha256"] = "9" * 64
        self.physical["mode"] = "unrecognized"
        with self.assertRaisesRegex(ValueError, "mode"):
            mod.verify_point_provenance(self.point, self.physical, self.s3)

    def test_requires_explicit_activity(self):
        with self.assertRaisesRegex(ValueError, "explicit"):
            mod.validate_activity({})
        self.assertEqual(mod.validate_activity({"kind": "global", "label": "workload basis",
                                                "activity": 0.2, "duty": 0.5})["activity"], 0.2)
        with self.assertRaisesRegex(ValueError, "duty"):
            mod.validate_activity({"kind": "global", "label": "x", "activity": 0.2, "duty": float("nan")})


class LockedPython(unittest.TestCase):
    def test_child_python3_uses_hashed_interpreter(self):
        import hashlib, os, subprocess, sys, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            python = Path(sys.executable).resolve()
            environment = dict(os.environ)
            mod.configure_locked_python({"path": str(python), "sha256": hashlib.sha256(python.read_bytes()).hexdigest()}, Path(tmp) / "bin", environment)
            child = subprocess.run(["python3", "-c", "import os,sys; print(os.path.realpath(sys.executable))"], env=environment, capture_output=True, text=True, check=True)
            self.assertEqual(child.stdout.strip(), str(python))
            with self.assertRaisesRegex(ValueError, "differs from lock"):
                mod.configure_locked_python({"path": str(python), "sha256": "0"*64}, Path(tmp) / "bad", dict(os.environ))


class DriverValidation(unittest.TestCase):
    def test_sdc_and_policy_tampering_rejected(self):
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            sdc = Path(tmp, "rendered.sdc")
            sdc.write_text("create_clock -period 10 [get_ports clk]\n")
            request = {"renderedSdc": {"path": str(sdc), "sha256": hashlib.sha256(sdc.read_bytes()).hexdigest(),
                                       "normalizedClockPeriodNs": 10},
                       "makeVariables": {"SDC_FILE": str(sdc)},
                       "scorePolicy": {"metric": "wnsNs", "direction": "higher-is-better"}}
            self.assertEqual(mod.validate_sdc_and_score(request)["normalizedClockPeriodNs"], 10)
            sdc.write_text("tampered")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                mod.validate_sdc_and_score(request)
            sdc.write_text("create_clock -period 10 [get_ports clk]\n")
            request["scorePolicy"] = {}
            with self.assertRaisesRegex(ValueError, "score policy"):
                mod.validate_sdc_and_score(request)

    def test_checks_make_expansion_for_overrides(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            makefile = root / "Makefile"
            makefile.write_text("all:\n\t@true\n")
            keys = ("BC_LIB_FILES", "WC_LIB_FILES", "TC_LIB_FILES", "LIB_FILES", "SC_LEF", "GDS_FILES")
            variables = {k: "/custom/" + k for k in keys}
            variables.update(SDC_FILE="/custom/clock.sdc", RCX_RULES="/custom/rcx", SKIP_DETAILED_ROUTE="0")
            expected = {k: variables[k].split() for k in keys}
            expected.update({k: [] for k in ("ADDITIONAL_LIBS", "ADDITIONAL_LEFS", "ADDITIONAL_GDS", "DFF_LIB_FILE")})
            mod.verify_resolved_make("/usr/bin/make", root, variables, {"resolvedConfig": expected}, root / "audit.mk")
            variables.update(PRE_FINAL_REPORT_TCL="/custom/pre.tcl", POST_FINAL_REPORT_TCL="/custom/post.tcl")
            mod.verify_resolved_make("/usr/bin/make", root, variables, {"resolvedConfig": expected}, root / "audit.mk")
            makefile.write_text("override PRE_FINAL_REPORT_TCL := /other.tcl\nall:\n\t@true\n")
            with self.assertRaisesRegex(ValueError, "PRE_FINAL_REPORT_TCL"):
                mod.verify_resolved_make("/usr/bin/make", root, variables, {"resolvedConfig": expected}, root / "audit.mk")
            makefile.write_text("override BC_LIB_FILES := /stock/forbidden.lib\nall:\n\t@true\n")
            with self.assertRaisesRegex(ValueError, "Resolved ORFS configuration differs"):
                mod.verify_resolved_make("/usr/bin/make", root, variables, {"resolvedConfig": expected}, root / "audit.mk")


class InstalledOpenROAD(unittest.TestCase):
    def test_real_metrics_stage_key_format(self):
        import json
        import subprocess
        import tempfile
        binary = Path("/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad")
        if not binary.is_file():
            self.skipTest("Installed OpenROAD unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "metrics.tcl")
            output = Path(tmp, "metrics.json")
            script.write_text('utl::set_metrics_stage "finish__{}"\nutl::push_metrics_stage "scan__{}"\n'
                              'utl::metric_float timing__setup__wns -0.5\nutl::pop_metrics_stage\nexit\n')
            subprocess.run([str(binary), "-no_splash", "-exit", "-metrics", str(output), str(script)],
                           check=True, capture_output=True, timeout=30)
            self.assertEqual(json.loads(output.read_text())["scan__timing__setup__wns"], -0.5)


class Preview(unittest.TestCase):
    def test_renders_real_fixture_gds_with_klayout(self):
        import json
        import os
        import shutil
        import subprocess
        import tempfile
        klayout = shutil.which("klayout")
        if not klayout:
            self.skipTest("KLayout unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, image = root / "fixture.gds", root / "preview.png"
            macro = root / "fixture.py"
            macro.write_text("import pya\nl=pya.Layout()\nc=l.create_cell('FIXTURE')\nc.shapes(l.layer(1,0)).insert(pya.Box(0,0,100,100))\nl.write(" + repr(str(source)) + ")\n")
            subprocess.run([klayout, "-b", "-r", str(macro)], check=True, capture_output=True)
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            result = subprocess.run([klayout, "-b", "-r", str(Path(__file__).with_name("scan_ibex.py")),
                                     "-rd", "scan_ibex_preview_json=" + json.dumps({"gds": str(source), "png": str(image)})],
                                    capture_output=True, text=True, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()

class MakeProcessCleanup(unittest.TestCase):
    def test_requires_dedicated_process_group(self):
        import os
        from unittest.mock import patch
        with patch.object(os, "getpgrp", return_value=os.getpid() + 1):
            with self.assertRaisesRegex(RuntimeError, "dedicated driver process group"):
                mod._run_make("/bin/true", "/tmp", {}, "synth", 1)

    def test_timeout_failure_success_and_cancel_clean_grandchild(self):
        import os, signal, subprocess, sys, tempfile, time
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = root / "make"
            fake.write_text('''#!/usr/bin/env python3
import os, signal, subprocess, sys, time
p = subprocess.Popen([sys.executable, "-c", "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
open(os.environ["PID_FILE"], "w").write(str(p.pid))
if os.environ["MODE"] == "failure": sys.exit(2)
if os.environ["MODE"] == "success": sys.exit(0)
time.sleep(60)
''')
            fake.chmod(0o755)
            driver = 'import importlib.util,sys; s=importlib.util.spec_from_file_location("d",sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); m._run_make(sys.argv[2],sys.argv[3],{},"synth",float(sys.argv[4]))'
            for mode in ("timeout", "failure", "success", "cancel", "outerkill"):
                with self.subTest(mode=mode):
                    pidfile = root / (mode + '.pid')
                    env = dict(os.environ, PID_FILE=str(pidfile), MODE=mode)
                    proc = subprocess.Popen([sys.executable, '-c', driver, str(Path(mod.__file__)), str(fake), tmp, '0.5' if mode == 'timeout' else '10'], start_new_session=True, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    try:
                        deadline = time.monotonic() + 5
                        while not pidfile.exists() and time.monotonic() < deadline:
                            time.sleep(0.02)
                        self.assertTrue(pidfile.exists(), 'make did not start')
                        child = int(pidfile.read_text())
                        if mode in ('cancel', 'outerkill'):
                            self.assertEqual(os.getpgid(child), proc.pid)
                        if mode == 'cancel':
                            os.kill(proc.pid, signal.SIGTERM)
                        if mode == 'outerkill':
                            os.killpg(proc.pid, signal.SIGKILL)
                        proc.communicate(timeout=5)
                        self.assertEqual(proc.returncode == 0, mode == 'success')
                        deadline = time.monotonic() + 3
                        while time.monotonic() < deadline:
                            try:
                                stat = Path('/proc', str(child), 'stat').read_text().split()
                            except FileNotFoundError:
                                break
                            if stat[2] == 'Z':
                                break
                            time.sleep(0.02)
                        else:
                            self.fail('grandchild survived ' + mode)
                    finally:
                        try: os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError: pass
                        proc.communicate(timeout=5)
