"""Host-only checks; no native EDA process is launched by this suite."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from scripts.acg_cellgen import ci_lef_golden as ci

class GoldenCiTest(unittest.TestCase):
    def test_repository_inputs_present_and_exact(self):
        ci.verify_inputs(ci.ROOT)

    def test_missing_fixture_fails_instead_of_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                ci.verify_inputs(Path(tmp))

    def test_tampered_fixture_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ci.EXPECTED:
                target=root/name;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes((ci.ROOT/name).read_bytes())
            (root/next(iter(ci.EXPECTED))).write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError,'hash mismatch'):
                ci.verify_inputs(root)

    def test_macro_size_not_site_size(self):
        lef='SITE s\n SIZE 0.03 BY 2.7 ;\nEND s\nMACRO sky130_inverter_w1_0\n SIZE 2.4 BY 2.7 ;\n'
        ci.check_size(lef,Decimal('2.4'),Decimal('2.7'))
        for bad in [lef.replace('SIZE 2.4','SIZE 2.3'),lef.replace('sky130_inverter_w1_0','other'),lef+' SIZE 2.4 BY 2.7 ;\n']:
            with self.assertRaises(ValueError):ci.check_size(bad,Decimal('2.4'),Decimal('2.7'))

if __name__=='__main__':unittest.main()
