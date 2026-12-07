import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import model_variant as m


def digest(data):
    return hashlib.sha256(data).hexdigest()


class VariantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.src = self.base / 'src'
        self.src.mkdir()
        model = ''.join(f'.model sky130_fd_pr__nfet_01v8__model.{i} nmos\n+ level=54\n+ vth0 = {{0.5+MC_MM_SWITCH*AGAUSS(0,1.0,1)*(sky130_fd_pr__nfet_01v8__vth0_slope/sqrt(l*w*mult))}} lvth0 = 1e-9\n' for i in range(180))
        self.files = {m.TARGET: model.encode(), m.ENTRY: b'.lib tt\n.include "pfet.sp"\n.endl tt\n', 'pfet.sp': b'* pmos unchanged\n'}
        self.write_source()

    def write_source(self):
        for name, data in self.files.items():
            p = self.src / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        self.inventory = self.base / 'inventory.json'
        self.inventory.write_text(json.dumps({'schemaVersion': 'dtco.model-closure.inventory.v1', 'files': [{'path': k, 'sha256': digest(v)} for k, v in self.files.items()]}))
        self.inventory_hash = digest(self.inventory.read_bytes())

    def run_variant(self, scale='.95'):
        return m.create(self.src, self.inventory, self.inventory_hash, scale, self.base / 'out')

    def test_changes_only_selected_nominal_values(self):
        result = self.run_variant()
        self.assertEqual(result['binCount'], 180)
        self.assertEqual((self.base / 'out/pfet.sp').read_bytes(), self.files['pfet.sp'])
        self.assertEqual((self.base / 'out' / m.TARGET).read_bytes().count(b'vth0 = {0.475+'), 180)
        self.assertEqual((self.src / m.TARGET).read_bytes(), self.files[m.TARGET])

    def test_control_and_scale_boundaries(self):
        result = self.run_variant('1')
        self.assertFalse(result['requiresLibertyRecharacterization'])
        self.assertEqual((self.base / 'out' / m.TARGET).read_bytes(), self.files[m.TARGET])
        for scale in ('nan', '.949', '1.051'):
            with self.assertRaises(ValueError):
                m.create(self.src, self.inventory, self.inventory_hash, scale, self.base / scale)

    def test_ambiguous_model_rejected(self):
        self.files[m.TARGET] += b'\n+ vth0 = 0.1\n'
        self.write_source()
        with self.assertRaises(ValueError): self.run_variant()

    def test_unsafe_include_and_tampered_inventory_rejected(self):
        self.files[m.ENTRY] = b'.include "../outside"\n'
        self.write_source()
        with self.assertRaises(ValueError): self.run_variant()
        self.inventory.write_text('{}')
        with self.assertRaises(ValueError): self.run_variant()

    def test_symlink_rejected(self):
        (self.src / 'pfet.sp').unlink()
        (self.src / 'pfet.sp').symlink_to(self.base / 'elsewhere')
        with self.assertRaises(ValueError): self.run_variant()


if __name__ == '__main__':
    unittest.main()
