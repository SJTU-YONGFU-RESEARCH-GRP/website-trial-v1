#!/usr/bin/env python3
"""Tests for the static (zero-input constant) characterization producer.

One real ngspice run reproduces the retained tiehi evidence on the frozen
inputs (both paths must agree within the symmetric 5 % rule). The remaining
cases are fail-closed negatives that exit before any simulation.

Run: python3 -m unittest scripts/acg_cellgen/test_static_char.py -v
     python3 -m pytest scripts/acg_cellgen/test_static_char.py -q
"""
import copy
import hashlib
import importlib.util
import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('acg_static_char', HERE / 'static_char.py')
static = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(static)

EVIDENCE = Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-selected-combinational-char-v1')
RETAINED_INPUT = EVIDENCE / 'tiehi-char-v2' / 'input.json'
RETAINED_RESULT = EVIDENCE / 'tiehi-char-v2' / 'output' / 'result.json'
RETAINED_RECEIPT = EVIDENCE / 'tie-measurement-receipt-v2.json'
NGSPICE = Path('/usr/local/bin/ngspice')
REAL_ASSETS = [RETAINED_INPUT,
               EVIDENCE / 'tiehi-pex-v1' / 'output' / 'extracted.rc.spice',
               EVIDENCE / 'tiehi-pex-v1' / 'output' / 'extraction-evidence.json']


def derived_payload():
    """Real retained tiehi request upgraded to acg.static-char.v1 with explicit constant."""
    payload = json.loads(RETAINED_INPUT.read_text())
    payload['schemaVersion'] = static.INPUT_SCHEMA
    payload['constant'] = 1
    return payload


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class StaticCharContractTests(unittest.TestCase):
    """Fast shape checks; no simulation. Mirrors the server validateBridge rules."""

    def assert_contract(self, value, accepted):
        self.assertEqual(value['schemaVersion'], 'acg.char-bridge-result.v1')
        self.assertIs(value['accepted'], accepted)
        self.assertEqual(value['code'], 'PASS' if accepted else 'TOOL_CRASH')
        self.assertIsInstance(value['artifacts'], dict)
        kpi = value['kpi_snapshot']
        diagnosis = kpi['diagnosis']
        self.assertIsInstance(diagnosis['issues'], list)
        self.assertIsInstance(diagnosis['mismatches'], list)
        self.assertIsInstance(diagnosis['metricCount'], int)
        self.assertGreaterEqual(diagnosis['metricCount'], 0)
        self.assertEqual(diagnosis['metricCount'], len(diagnosis['comparedMetrics']))
        self.assertEqual(len(set(diagnosis['comparedMetrics'])), len(diagnosis['comparedMetrics']))
        for name in diagnosis['comparedMetrics']:
            self.assertIn(name, kpi['directMetrics'])
            self.assertIn(name, kpi['libcharxMetrics'])
            self.assertTrue(math.isfinite(kpi['directMetrics'][name]))
            self.assertTrue(math.isfinite(kpi['libcharxMetrics'][name]))
        for mismatch in diagnosis['mismatches']:
            self.assertIn(mismatch['metric'], diagnosis['comparedMetrics'])
            scale = max(abs(mismatch['direct']), abs(mismatch['libcharx']))
            actual = abs(mismatch['direct'] - mismatch['libcharx']) / scale if scale else 0.0
            self.assertGreater(actual, 0.05)
            self.assertAlmostEqual(actual, mismatch['relativeDifference'], places=12)
        if accepted:
            self.assertEqual(diagnosis['issues'], [])
            self.assertEqual(diagnosis['mismatches'], [])
            self.assertGreater(diagnosis['metricCount'], 0)


class StaticCharNegativeTests(unittest.TestCase):
    """Every malformed request must fail closed before ngspice is touched."""

    def run_rejected(self, payload, message):
        with tempfile.TemporaryDirectory(prefix='static-char-neg-') as root:
            output = Path(root) / 'out'
            result = static.run(payload, str(output), timeout=60)
            self.assertFalse(result['accepted'], 'negative request was accepted')
            self.assertEqual(result['code'], 'TOOL_CRASH')
            reasons = ' | '.join(issue.get('reason', '') for issue in result['kpi_snapshot']['diagnosis']['issues'])
            self.assertRegex(reasons, message)
            self.assertTrue((output / 'result.json').is_file(), 'rejection must still emit a contract result')
            StaticCharContractTests.assert_contract(self, json.loads((output / 'result.json').read_text()), False)

    def test_constant_mismatch_rejected(self):
        payload = derived_payload()
        payload['constant'] = 0
        self.run_rejected(payload, 'function differs from explicit constant')

    def test_wrong_schema_rejected(self):
        payload = derived_payload()
        payload['schemaVersion'] = 'acg.char-bridge.v1'
        self.run_rejected(payload, 'unsupported static characterization schema')

    def test_missing_port_rejected(self):
        payload = derived_payload()
        payload['scanLibcharConfig']['cells'][0]['power'] = 'VAUX'
        self.run_rejected(payload, 'exactly output/power/ground ports required')

    def test_non_rc_extraction_rejected(self):
        payload = derived_payload()
        with tempfile.TemporaryDirectory(prefix='static-char-neg-rc-') as root:
            evidence = json.loads(Path(static.scan.frozen(payload['extractionEvidence'])).read_text())
            evidence['extractionScope'] = 'device-only'
            evidence['parasiticsIncluded'] = False
            path = Path(root) / 'extraction-evidence.json'
            path.write_text(json.dumps(evidence))
            payload['extractionEvidence'] = {'path': str(path), 'sha256': sha256(path)}
            self.run_rejected(payload, 'exact RC geometry binding required')

    def test_two_replicas_rejected(self):
        payload = derived_payload()
        payload['scanLibcharConfig']['powerReplicaBatchSize'] = 2
        self.run_rejected(payload, 'exactly one static replica required')

    def test_input_constant_literal_rejected(self):
        payload = derived_payload()
        payload['scanLibcharConfig']['cells'][0]['truthTable'] = {'0': 1}
        self.run_rejected(payload, 'truth table must be exactly')

    def test_invented_timing_arc_rejected(self):
        payload = derived_payload()
        config, cell, _, _, _ = static.validate(payload)
        text = static.constant_liberty(config, cell, 3.4e-12)
        self.assertAlmostEqual(static.parse_constant_liberty(text, cell)['leakageWatts'], 3.4e-12, delta=1e-24)
        invented = text.replace('  pin (HI) { direction : output;',
                                '  pin (HI) { direction : output;\n   timing () { related_pin : "A"; }')
        self.assertNotEqual(invented, text)
        with self.assertRaisesRegex(ValueError, 'timing/internal-power'):
            static.parse_constant_liberty(invented, cell)
        self.assertNotIn('timing ()', text)


def _real_available():
    return NGSPICE.is_file() and all(path.is_file() for path in REAL_ASSETS)


@unittest.skipUnless(_real_available(), 'retained tiehi evidence or ngspice unavailable on this host')
class StaticCharRealRunTests(unittest.TestCase):
    """One real ngspice run on the retained tiehi RC netlist."""

    @classmethod
    def setUpClass(cls):
        cls._root = tempfile.mkdtemp(prefix='static-char-real-')
        payload = derived_payload()
        cls.payload = payload
        cls.output = Path(cls._root) / 'output'
        cls.result = static.run(payload, str(cls.output), timeout=420)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._root, ignore_errors=True)

    def test_accepted_and_contract_valid(self):
        self.assertTrue(self.result['accepted'], self.result['kpi_snapshot']['diagnosis'])
        self.assertEqual(self.result['code'], 'PASS')
        StaticCharContractTests.assert_contract(self, self.result, True)
        self.assertEqual(self.result['kpi_snapshot']['diagnosis']['metricCount'], 1)

    def test_artifacts_are_bound(self):
        artifacts = self.result['artifacts']
        for key in ('gds', 'extractedNetlist', 'extractionEvidence', 'scanLibcharLiberty',
                    'directPathLiberty', 'scanLibcharManifest'):
            self.assertRegex(artifacts[key]['sha256'], r'^[a-f0-9]{64}$', key)
            self.assertEqual(sha256(artifacts[key]['path']), artifacts[key]['sha256'], key)
        self.assertEqual(artifacts['extractionScope'], 'parasitic-rc')
        self.assertIs(artifacts['parasiticsIncluded'], True)
        self.assertEqual(artifacts['bridgeScriptSha256'], sha256(HERE / 'static_char.py'))
        self.assertEqual(artifacts['scanLibcharScriptSha256'], sha256(static._SCAN_PATH))
        canonical = artifacts['characterizationConditionsCanonicalJson']
        self.assertIsInstance(canonical, str)
        self.assertEqual(hashlib.sha256(canonical.encode()).hexdigest(), artifacts['conditionsSha256'])

    def test_liberty_readback_is_a_constant_cell(self):
        artifacts = self.result['artifacts']
        config, cell, _, _, _ = static.validate(self.payload)
        for key in ('scanLibcharLiberty', 'directPathLiberty'):
            text = Path(artifacts[key]['path']).read_text()
            self.assertIn('library (research_constant_tt)', text)
            self.assertNotIn('timing ()', text)
            self.assertNotIn('internal_power', text)
            readback = static.parse_constant_liberty(text, cell)
            measured = self.result['kpi_snapshot'][
                'libcharxMetrics' if key == 'scanLibcharLiberty' else 'directMetrics']
            metric = next(iter(measured.values()))
            self.assertAlmostEqual(readback['leakageWatts'], metric, delta=max(abs(metric) * 1e-12, 1e-24))
            self.assertGreater(readback['areaUm2'], 0)

    def test_both_paths_within_five_percent(self):
        kpi = self.result['kpi_snapshot']
        metric = kpi['diagnosis']['comparedMetrics'][0]
        direct, reference = kpi['directMetrics'][metric], kpi['libcharxMetrics'][metric]
        self.assertGreater(direct, 0)
        self.assertGreater(reference, 0)
        relative = abs(direct - reference) / max(abs(direct), abs(reference))
        self.assertLessEqual(relative, 0.05)
        self.assertEqual(kpi['diagnosis']['mismatches'], [])

    def test_reproduces_retained_measurement(self):
        case = next(c for c in json.loads(RETAINED_RECEIPT.read_text())['cases'] if c['cell'] == 'tiehi')
        kpi = self.result['kpi_snapshot']
        metric = kpi['diagnosis']['comparedMetrics'][0]
        self.assertAlmostEqual(kpi['directMetrics'][metric], case['actualDirectWatts'],
                               delta=abs(case['actualDirectWatts']) * 1e-6)
        self.assertAlmostEqual(kpi['libcharxMetrics'][metric], case['actualReferenceWatts'],
                               delta=abs(case['actualReferenceWatts']) * 1e-6)
        self.assertAlmostEqual(self.result['conditions']['constant'], case['constant'])


if __name__ == '__main__':
    unittest.main()
