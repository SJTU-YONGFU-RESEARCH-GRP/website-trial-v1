import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location("pv_sky130", HERE / "pv_sky130.py")
pv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pv)


class ReferenceTests(unittest.TestCase):
    def test_explicit_scale_converts_only_selected_cell(self):
        raw = ".subckt other A B\n.ends\n.subckt inv A S B D\nX0 S A D B sky130_fd_pr__nfet_01v8 w=650000u l=150000u\n.ends\n"
        result = pv.reference(raw, "inv", 1e-6)
        self.assertIn("M0 S A D B sky130_fd_pr__nfet_01v8 w=6.5e-07 l=1.5e-07", result)
        self.assertNotIn("other", result)
        mos = pv.reference(raw.replace("X0 ", "M0 "), "inv", 1e-6)
        self.assertEqual(result, mos)

    def test_reject_unsupported_reference_and_invalid_scale(self):
        for raw, scale in [
            (".subckt inv a b\nR1 a b 1k\n.ends", 1),
            (".subckt inv a b\nX1 a a a a mystery w=1 l=1\n.ends", 1),
            (".subckt inv a b\nX1 a a a a sky130_fd_pr__nfet_01v8 w=1 l=1\n.ends", float("nan")),
            (".subckt inv a b\nX1 a a a a sky130_fd_pr__nfet_01v8 w=1 l=1", 1),
        ]:
            with self.subTest(raw=raw, scale=scale), self.assertRaises(ValueError):
                pv.reference(raw, "inv", scale)

    def test_extracted_device_conversion_preserves_geometry_and_ports(self):
        raw = ".SUBCKT inv VDD A Y VSS\nM1 VDD A Y VDD sky130_fd_pr__pfet_01v8_hvt L=0.15 W=1 AS=0.26 AD=0.20\n+ PS=2.52 PD=2.40\n.ENDS inv\n"
        result = pv.normalize_extracted(raw)
        self.assertIn("X1 Y A VDD VDD sky130_fd_pr__pfet_01v8_hvt l=0.15 w=1 as=0.26 ad=0.20 ps=2.52 pd=2.40", result)
        with self.assertRaises(ValueError):
            pv.normalize_extracted(raw.replace("AS=0.26", "AS=nan"))

    def test_named_ports_require_connected_correct_terminal_roles(self):
        reference = ".subckt inv A Y VDD VSS\nM1 VDD A Y VDD sky130_fd_pr__pfet_01v8_hvt w=1 l=1\nM2 VSS A Y VSS sky130_fd_pr__nfet_01v8 w=1 l=1\n.ends\n"
        valid = reference.replace(".subckt inv A Y VDD VSS", ".subckt inv VSS VDD y a")
        self.assertTrue(pv.check_named_ports(reference, valid, "inv")["pass"])
        absent = valid.replace("VSS VDD y a", "VSS VDD y").replace(" A ", " internal ")
        self.assertEqual(pv.check_named_ports(reference, absent, "inv")["missing"], ["A"])
        disconnected = valid.replace(" A ", " internal ")
        self.assertEqual(pv.check_named_ports(reference, disconnected, "inv")["disconnected"], ["A"])
        swapped = valid.replace("VDD A Y VDD", "A VDD Y VDD")
        self.assertIn("A", pv.check_named_ports(reference, swapped.replace("VSS A Y VSS", "VSS internal Y VSS"), "inv")["disconnected"])
        self.assertEqual(pv.check_named_ports(reference, valid.replace("VSS VDD y a", "VSS VDD y a EXTRA"), "inv")["extra"], ["EXTRA"])
        with self.assertRaises(ValueError):
            pv.check_named_ports(reference, valid.replace("VSS VDD y a", "VSS VDD y a A"), "inv")
        with self.assertRaises(ValueError):
            pv.check_named_ports(reference, valid.replace(".ends", ""), "inv")

    def test_nonempty_output_dir_is_never_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "pv_summary.json").write_text("old")
            result = subprocess.run([sys.executable, str(HERE / "pv_sky130.py"),
                "--gds", "x", "--netlist", "x", "--topcell", "x", "--run-dir", tmp,
                "--drc-deck", "x", "--feol-deck", "x", "--lvs-deck", "x", "--klayout", "x",
                "--reference-scale", "1", "--substrate", "VNB"], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((p / "pv_summary.json").read_text(), "old")

    def test_missing_inputs_produce_tool_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "out"
            result = subprocess.run([sys.executable, str(HERE / "pv_sky130.py"),
                "--gds", "x", "--netlist", "x", "--topcell", "x", "--run-dir", str(p),
                "--drc-deck", "x", "--feol-deck", "x", "--lvs-deck", "x", "--klayout", "x",
                "--reference-scale", "1", "--substrate", "VNB"], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            import json
            summary = json.loads((p / "pv_summary.json").read_text())
            self.assertEqual(summary["overall_status"], "TOOL_ERROR")
            self.assertFalse(summary["pass"])


class PinBindingTests(unittest.TestCase):
    def test_exact_identity_and_swapped_gate_pairs(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import json
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "lvs.lvsdb"
            report.write_text("frozen")
            for pairs, passes in [([["A1", "A1", "Match"], ["B1", "B1", "Match"]], True),
                                  ([["A1", "B1", "Match"], ["B1", "A1", "Match"]], False)]:
                result = SimpleNamespace(returncode=0, stdout="ACG_PIN_BINDINGS=" + json.dumps(pairs) + "\n")
                with patch.object(pv.subprocess, "run", return_value=result):
                    self.assertEqual(pv.check_pin_bindings(Path("/klayout"), report, "top", ["A1", "B1"], 2)["pass"], passes)

    def test_missing_ambiguous_or_malformed_correspondence_fails_closed(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "lvs.lvsdb"
            report.write_text("frozen")
            for output in ["", "ACG_PIN_BINDINGS=not-json",
                           'ACG_PIN_BINDINGS=[["A", "A", "Match"], ["A", "B", "Match"]]',
                           'ACG_PIN_BINDINGS=[["A", "A", "Match"]]']:
                with patch.object(pv.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=output)):
                    with self.assertRaises(RuntimeError):
                        pv.check_pin_bindings(Path("/klayout"), report, "top", ["A", "B"], 2)


if __name__ == "__main__":
    unittest.main()
