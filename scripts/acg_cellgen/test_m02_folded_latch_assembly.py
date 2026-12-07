import json
from pathlib import Path
import tempfile
import unittest

from m02_7t_dff_catalog import ref
from m02_folded_latch_assembly import geometry


class AssemblyGeometry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        lef = root / 'cell.lef'
        lef.write_text('MACRO latch\nEND latch\n')
        self.file = root / 'lef-evidence.json'
        self.function = dict(master='latch', gds=dict(sha256='selected'))
        self.physical = dict(lef=ref(lef))
        self.evidence = dict(subckt='latch', gdsSha256='selected', lefSha256=ref(lef)['sha256'],
                             boundaryDbu=[1890, 3400, 68430, 5500], dbuUm='0.001')

    def measure(self):
        self.file.write_text(json.dumps(self.evidence))
        self.physical['lefEvidence'] = ref(self.file)
        return geometry(self.physical, self.function)

    def test_nonzero_boundary_origin(self):
        self.assertAlmostEqual(self.measure(), 139.734)

    def test_other_layout(self):
        self.evidence['gdsSha256'] = 'unrelated'
        with self.assertRaisesRegex(ValueError, 'another layout'):
            self.measure()

    def test_reversed_boundary(self):
        self.evidence['boundaryDbu'] = [20, 10, 15, 30]
        with self.assertRaisesRegex(ValueError, 'Invalid cell boundary'):
            self.measure()
