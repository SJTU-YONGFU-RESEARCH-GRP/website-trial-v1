import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import measured_characterization_v1 as m

BASE = Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-research-buffer-2inv-v1/characterization-resume-v4')

def ref(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

class MeasurementReplay(unittest.TestCase):
    def setUp(self):
        if not (BASE/'output/result.json').exists(): self.skipTest('retained River fixture absent')
        self.result_ref = ref(BASE/'output/result.json')
        self.result = json.loads(Path(self.result_ref['path']).read_text())
        a = self.result['artifacts']
        self.lib = a['scanLibcharLiberty']
        self.expected = {'conditions': json.loads(a['characterizationConditionsCanonicalJson']),
            'gds': a['gds'], 'extractedNetlist': a['extractedNetlist'],
            'producerSources': {'bridge': ref(BASE/'bridge-resume.py'),
                'scanLibchar': ref('/home/duhaochen/website-trial-v1/scripts/dtco/scan_libchar.py')}}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
    def replay(self, result=None, selected=None, expected=None):
        rr = self.result_ref
        if result is not None:
            p = Path(self.tmp.name)/'result.json'; p.write_text(json.dumps(result)); rr = ref(p)
        return m.verify_bridge(rr, selected or self.lib, expected or self.expected)

    def test_actual_retained_buf(self):
        result = self.replay()
        self.assertEqual(result['metricCount'], 40)
        self.assertLess(result['maxRelativeDifference'], .05)
        self.assertFalse(result['eligibleForFlow'])

    def test_ignores_forged_pass_and_rechecks_numbers(self):
        d = copy.deepcopy(self.result)
        k = next(iter(d['kpi_snapshot']['directMetrics']))
        d['kpi_snapshot']['directMetrics'][k] *= 2
        with self.assertRaisesRegex(ValueError, 'differs from measurement'): self.replay(d)

    def test_two_sided_omission(self):
        d = copy.deepcopy(self.result)
        k = next(iter(d['kpi_snapshot']['directMetrics']))
        for side in ('directMetrics', 'libcharxMetrics'): del d['kpi_snapshot'][side][k]
        with self.assertRaisesRegex(ValueError, 'inventory'): self.replay(d)

    def test_changed_selected_table(self):
        p = Path(self.tmp.name)/'selected.lib'
        p.write_text(Path(self.lib['path']).read_text().replace('function : "A"', 'function : "!A"'))
        self.assertNotEqual(p.read_bytes(), Path(self.lib['path']).read_bytes())
        with self.assertRaisesRegex(ValueError, 'selected Liberty cell'): self.replay(selected=ref(p))
    def test_changed_unit_or_template(self):
        source = Path(self.lib['path']).read_text()
        for old,new in (('time_unit : "1ns"', 'time_unit : "1ps"'),
                        ('variable_1 : input_net_transition', 'variable_1 : constrained_pin_transition')):
            p = Path(self.tmp.name)/'context.lib'; p.write_text(source.replace(old,new))
            self.assertNotEqual(source,p.read_text())
            with self.assertRaises(ValueError): self.replay(selected=ref(p))

    def test_failed_original_stays_failed(self):
        d = copy.deepcopy(self.result); d['accepted'] = False
        with self.assertRaisesRegex(ValueError, 'did not complete'): self.replay(d)

    def test_geometry_mismatch(self):
        e = copy.deepcopy(self.expected); e['gds'] = e['extractedNetlist']
        with self.assertRaisesRegex(ValueError, 'geometry/PEX'): self.replay(expected=e)

    def test_wrong_conditions(self):
        e = copy.deepcopy(self.expected); e['conditions']['loadFarads'] = [1e-14]
        with self.assertRaisesRegex(ValueError, 'scientific conditions'): self.replay(expected=e)

    def test_wrong_producer_source(self):
        e = copy.deepcopy(self.expected); e['producerSources']['bridge'] = self.result_ref
        with self.assertRaisesRegex(ValueError, 'producer source'): self.replay(expected=e)

    def test_source_changed(self):
        e = copy.deepcopy(self.expected)
        p = Path(self.tmp.name)/'producer.py'; p.write_text('frozen')
        e['producerSources']['bridge'] = ref(p); p.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'file changed'): self.replay(expected=e)

class CommonPolicy(unittest.TestCase):
    def setUp(self):
        self.policy = {'schemaVersion': 'acg.diagnostic-cts-policy.v1', 'stopAfter': 'cts',
            'publishPpa': False, 'antenna': 'disabled-by-frozen-flow',
            'tieRepair': 'per-load', 'tieSeparationUm': 0,
            'externalTap': 'skipped-before-cts-diagnostic-only'}
        self.variables = {k:'1' for k in ('SKIP_ANTENNA_REPAIR',
            'SKIP_ANTENNA_REPAIR_PRE_GRT', 'SKIP_ANTENNA_REPAIR_POST_DRT')}
        self.variables.update(SKIP_REPAIR_TIE_FANOUT='0', TIE_SEPARATION='0', TAPCELL_TCL='')
    def test_policy_explicit(self):
        r = m.diagnostic_policy(self.variables, self.policy)
        self.assertFalse(r['eligibleForPpa'])

    def test_each_skip_or_repair_flag_required(self):
        for key in self.variables:
            with self.subTest(key=key):
                v = dict(self.variables); del v[key]
                with self.assertRaises(ValueError): m.diagnostic_policy(v, self.policy)

    def test_bool_is_not_integer_declaration(self):
        p = dict(self.policy); p['publishPpa'] = 0
        with self.assertRaises(ValueError): m.diagnostic_policy(self.variables,p)
        p = dict(self.policy); p['tieSeparationUm'] = False
        with self.assertRaises(ValueError): m.diagnostic_policy(self.variables,p)

    def test_no_publication_or_finish(self):
        for key, value in (('publishPpa',True), ('stopAfter','finish')):
            p = dict(self.policy); p[key] = value
            with self.assertRaises(ValueError): m.diagnostic_policy(self.variables,p)

if __name__ == '__main__': unittest.main()
