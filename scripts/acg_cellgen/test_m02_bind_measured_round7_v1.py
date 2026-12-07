"""Source-authenticated regression checks for the isolated M02 rebinding."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
import m02_bind_measured_round7_v1 as binding

ROOT = Path(__file__).resolve().parents[2]
BASE = Path("/home/duhaochen/dtco-m2-inputs/paired-m02-research-branch-v1/work_min9t/merged_ibex_real.lib")
SOURCE = ROOT / "evidence/acg-m02-round7-char-v1"


class MeasuredBindingTest(unittest.TestCase):
    def test_authenticated_cells_and_unchanged_inventory(self):
        with tempfile.TemporaryDirectory(prefix="m02-binding-") as directory:
            manifest = binding.bind(BASE, SOURCE, Path(directory) / "out")
            self.assertEqual(len(manifest["unchangedCells"]), 6)
            self.assertEqual([c["tableCount"] for c in manifest["cells"]], [6, 12])
            self.assertEqual([c["measuredDomainLoadCeilingPf"] for c in manifest["cells"]], [.04, .04])
            self.assertFalse(manifest["eligibleForPpa"])
            text = Path(manifest["output"]).read_text()
            self.assertIn("m02_r7_buf_nldm", text)
            self.assertIn("m02_r7_nand2_nldm", text)
            self.assertEqual(manifest["outputSha256"], "677905e53c24ead7474a47893cf608b04367fa8ed92953a9e71a4176ad15f7f4")

    def test_decimal_grid_from_observed_buffer_loads(self):
        with tempfile.TemporaryDirectory(prefix="m02-binding-grid-") as directory:
            root = Path(directory)
            raw = root / "raw"
            raw.mkdir()
            observed = ROOT / "evidence/acg-m02-ibex-observed-load-char-v1/raw/buf"
            (raw / "buf").symlink_to(observed, target_is_directory=True)
            (raw / "nand2").symlink_to(SOURCE / "raw/nand2", target_is_directory=True)
            record = binding.bind(BASE, root, root / "out")["cells"][0]
            self.assertEqual(record["loadPf"], [0.0019, 0.01, 0.02, 0.04, 0.047])

    def test_native_parser_accepts_all_template_references(self):
        with tempfile.TemporaryDirectory(prefix="m02-binding-native-") as directory:
            root = Path(directory)
            manifest = binding.bind(BASE, SOURCE, root / "out")
            script = root / "read.tcl"
            script.write_text("read_liberty " + manifest["output"] + "\nputs M02_NATIVE_LIBRARY_PARSED\n")
            process = subprocess.run([
                "/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/tools/openroad/bin/openroad",
                "-exit", "-no_init", "-no_splash", str(script)],
                capture_output=True, text=True, timeout=20)
            output = process.stdout + process.stderr
            self.assertEqual(process.returncode, 0, output)
            self.assertIn("M02_NATIVE_LIBRARY_PARSED", output)
            self.assertNotIn("[WARNING", output)
            self.assertNotIn("[ERROR", output)

    def test_conditions_tamper_rejected_before_output(self):
        with tempfile.TemporaryDirectory(prefix="m02-binding-") as directory:
            source = Path(directory) / "source"
            path = source / "raw/buf/result.json"
            path.parent.mkdir(parents=True)
            result = json.loads((SOURCE / "raw/buf/result.json").read_text())
            result["artifacts"]["characterizationConditionsCanonicalJson"] += " "
            path.write_text(json.dumps(result))
            with self.assertRaisesRegex(ValueError, "conditions hash mismatch"):
                binding.bind(BASE, source, Path(directory) / "out")
            self.assertFalse((Path(directory) / "out").exists())

    def test_unaccepted_characterization_rejected(self):
        with tempfile.TemporaryDirectory(prefix="m02-binding-") as directory:
            source = Path(directory) / "source"
            path = source / "raw/buf/result.json"
            path.parent.mkdir(parents=True)
            result = json.loads((SOURCE / "raw/buf/result.json").read_text())
            result["accepted"] = False
            path.write_text(json.dumps(result))
            with self.assertRaisesRegex(ValueError, "not accepted"):
                binding.bind(BASE, source, Path(directory) / "out")

    def test_rebinding_rejected(self):
        with tempfile.TemporaryDirectory(prefix="m02-binding-") as directory:
            out = Path(directory) / "out"
            manifest = binding.bind(BASE, SOURCE, out)
            with self.assertRaisesRegex(ValueError, "prefix already present"):
                binding.bind(Path(manifest["output"]), SOURCE, Path(directory) / "other")


if __name__ == "__main__":
    unittest.main()
