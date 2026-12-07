"""Focused tests; synthetic inputs are not physical qualification evidence."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
HEADERS = Path(os.environ.get('ACG_FROZEN_HEADERS', '/home/duhaochen/dtco-m2-inputs/sky130-phase2/seam-feasibility-unit140/access-landing-v1/snapshot/include'))

class ResearchSupportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (HEADERS / 'Sky130BodyTapPlan.h').is_file():
            raise unittest.SkipTest('frozen native header set unavailable')
        cls.temp = tempfile.TemporaryDirectory()
        cls.binary = Path(cls.temp.name) / 'tap'
        subprocess.run(['c++', '-std=c++17', '-O2', '-I', str(HEADERS), str(HERE / 'research_support_taps.cpp'), '-o', str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_native_shapes_are_grid_aligned_and_separated_by_net(self):
        result = subprocess.run([str(self.binary), '510', '2700'], text=True, capture_output=True, check=True)
        rows = [line.split() for line in result.stdout.splitlines()]
        self.assertEqual(len(rows), 12)
        for net in ('VDD', 'VSS'):
            group = [row for row in rows if row[6] == net]
            self.assertEqual(len(group), 6)
            self.assertEqual({tuple(row[:2]) for row in group}, {('65','44'), ('66','44'), ('67','20'), ('67','44'), ('68','20'), ('94','20') if net == 'VSS' else ('93','44')})
            for row in group:
                x1,y1,x2,y2 = map(int,row[2:6])
                self.assertTrue(0 <= x1 < x2 <= 1020 and y1 < y2)
                self.assertTrue(all(v % 5 == 0 for v in (x1,y1,x2,y2)))

    def test_native_rejects_unavailable_height_and_offgrid_center(self):
        for args in (('510','2100'), ('511','2700'), ('325','2700')):
            self.assertNotEqual(subprocess.run([str(self.binary), *args], capture_output=True).returncode, 0)

    def test_profile_and_hash_fail_before_geometry(self):
        with patch.dict(sys.modules, {'pya': types.ModuleType('pya')}):
            spec = importlib.util.spec_from_file_location('research_support_geometry_test', HERE / 'research_support_geometry.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / 'profile.json'
                p.write_text(json.dumps({'schemaVersion':'acg.research-tap-profile.v1','role':'tap','top':'tap','lockedInputs':{}}))
                with self.assertRaisesRegex(ValueError, 'incomplete source bindings'):
                    module.run(str(p))
                fake = Path(tmp) / 'fake'; fake.write_text('synthetic')
                names = ('referenceGds','tapPlan','nativeHeader','nativeGeometry','nativeContact','config','rules','planner','plannerBinary')
                obj = {'schemaVersion':'acg.research-tap-profile.v1','role':'tap','top':'tap','lockedInputs':{n:{'path':str(fake),'sha256':'0'*64} for n in names}}
                p.write_text(json.dumps(obj))
                with self.assertRaisesRegex(ValueError, 'source hash mismatch'):
                    module.run(str(p))


class SupportLefRoleTests(unittest.TestCase):
    def test_role_changes_only_the_macro_class_and_rejects_reuse(self):
        spec = importlib.util.spec_from_file_location('support_role', HERE / 'research_support_lef_role.py')
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        original = 'SITE x\n  CLASS CORE ;\nEND x\nMACRO tap\n  CLASS CORE ;\n  PIN VSS\n    PORT\n      RECT 0 0 1 1 ;\n    END\n  END VSS\nEND tap\nEND LIBRARY\n'
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'in.lef';source.write_text(original)
            for role,kind in (('tap','WELLTAP'),('filler','SPACER')):
                out=Path(tmp)/(role+'.lef');receipt=Path(tmp)/(role+'.json')
                mod.apply_role(source,out,receipt,'tap',role)
                actual=out.read_text()
                self.assertEqual(actual, original.replace('MACRO tap\n  CLASS CORE ;','MACRO tap\n  CLASS CORE '+kind+' ;'))
                self.assertEqual(json.loads(receipt.read_text())['role'],role)
                with self.assertRaisesRegex(ValueError,'already exists'):mod.apply_role(source,out,receipt,'tap',role)
            source.write_text(original.replace('  CLASS CORE ;\n  PIN','  CLASS BLOCK ;\n  PIN'))
            with self.assertRaisesRegex(ValueError,'unmodified CORE'):mod.apply_role(source,Path(tmp)/'bad',Path(tmp)/'bad.json','tap','tap')

if __name__ == '__main__': unittest.main()
