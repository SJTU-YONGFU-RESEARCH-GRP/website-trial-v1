import hashlib
from pathlib import Path
import tempfile
import unittest
from experimental_detail_route_patch import make_template, write_template, SOURCE_SHA256

SOURCE = Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/flow/scripts/detail_route.tcl')

class DetailRoutePatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_bytes()
        assert hashlib.sha256(cls.source).hexdigest() == SOURCE_SHA256

    def test_absent_policy_preserves_stock_bytes(self):
        self.assertEqual(make_template(self.source, False), self.source)

    def test_same_arguments_used_for_all_antenna_reroutes(self):
        script = make_template(self.source, True).decode()
        self.assertIn('load_design 5_1_grt.acg-filtered.odb 5_1_grt.sdc', script)
        self.assertEqual(script.count('lappend all_args -no_pin_access'), 1)
        self.assertEqual(script.count('detailed_route {*}$all_args'), 3)
        self.assertLess(script.index('lappend all_args -no_pin_access'), script.index('log_cmd detailed_route {*}$all_args'))
        self.assertIn('concat $additional_args {-drc_report_iter_step 5}', script)

    def test_source_tamper_and_overwrite_rejected(self):
        with self.assertRaises(ValueError):
            make_template(self.source + b'\n', True)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'detail_route.tcl'
            write_template(SOURCE, destination, True)
            with self.assertRaises(FileExistsError):
                write_template(SOURCE, destination, True)

if __name__ == '__main__':
    unittest.main()
