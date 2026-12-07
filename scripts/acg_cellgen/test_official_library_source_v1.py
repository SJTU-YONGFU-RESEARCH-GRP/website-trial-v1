import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from official_library_source_v1 import verify_official_source


class OfficialSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.text = '''library (official_tt) {
 voltage_unit : "1V";
 nom_voltage : 1.8;
 nom_temperature : 25;
 cell (official_inv) {
  area : 1;
 }
}
'''
        self.source = self.put('source.lib', self.text)
        self.selected = self.put('selected.lib', self.text)
        self.condition = dict(processCorner='TT', temperatureC=25, vddV=1.8, vssV=0)
        self.plan = dict(branches=dict(reference=dict(liberty=self.selected)))
        self.scope = dict(condition=self.condition)
        self.record = dict(id='official-hd-tt', kind='official-library-provenance.v1', branch='reference',
            selectedLiberty=self.selected, expected=dict(sourceLiberty=self.source,
            pdk=dict(provider='SkyWater SKY130 hd', version='pinned-fixture', upstreamCommit='a'*40,
                     inventory=self.put('inventory.json', '{"fixture":true}')),
            condition=self.condition))

    def put(self, name, text):
        p = self.root / name
        p.write_text(text)
        return dict(path=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest())

    def verify(self, record=None, branch='reference'):
        return verify_official_source(record or self.record, self.plan, branch, self.scope)

    def test_source_copies_and_actual_nominal_pass_without_measurement_claim(self):
        proof = self.verify()
        self.assertFalse(proof['measurementPerformed'])
        self.assertFalse(proof['eligibleForFlow'])
        self.assertEqual(proof['masters'], ['official_inv'])
        self.assertNotEqual(self.source['path'], self.selected['path'])

    def test_treatment_cannot_use_official_reference_authority(self):
        with self.assertRaisesRegex(ValueError, 'reference-only'):
            self.verify(branch='treatment')

    def test_changed_selected_source_rejected(self):
        self.plan['branches']['reference']['liberty'] = self.put('foreign.lib', self.text.replace('area : 1', 'area : 2'))
        record = copy.deepcopy(self.record)
        record['selectedLiberty'] = self.plan['branches']['reference']['liberty']
        with self.assertRaisesRegex(ValueError, 'source bytes differ'):
            self.verify(record)

    def test_actual_nominal_mismatch_rejected(self):
        for old, new in [('1.8', '1.6'), ('25', '85')]:
            text = self.text.replace(old, new)
            self.source = self.put('source.lib', text)
            self.selected = self.put('selected.lib', text)
            r = copy.deepcopy(self.record)
            r['selectedLiberty'] = self.selected
            r['expected']['sourceLiberty'] = self.source
            self.plan['branches']['reference']['liberty'] = self.selected
            with self.assertRaisesRegex(ValueError, 'actual official'):
                self.verify(r)

    def test_tampered_inventory_rejected(self):
        Path(self.record['expected']['pdk']['inventory']['path']).write_text('changed')
        with self.assertRaises(ValueError):
            self.verify()

    def test_missing_nominal_and_duplicate_nominal_rejected(self):
        for text in [self.text.replace(' nom_voltage : 1.8;\n', ''), self.text.replace(' nom_voltage : 1.8;', ' nom_voltage : 1.8;\n nom_voltage : 1.8;')]:
            r = copy.deepcopy(self.record)
            r['selectedLiberty'] = self.put('selected.lib', text)
            r['expected']['sourceLiberty'] = self.put('source.lib', text)
            self.plan['branches']['reference']['liberty'] = r['selectedLiberty']
            with self.assertRaises(ValueError):
                self.verify(r)


if __name__ == '__main__':
    unittest.main()
