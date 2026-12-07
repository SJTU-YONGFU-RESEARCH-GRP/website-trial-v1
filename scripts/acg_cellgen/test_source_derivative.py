#!/usr/bin/env python3
"""Real-run tests for the source-derivative generation producer.

The positive case executes the pinned KLayout image and must reproduce the exact retained
research-tie GDS/LEF hashes from the qualified parent inverter. Negative cases prove the
producer fails closed on a changed parent hash and on a mismatched derived netlist.

Skipped (not failed) when podman, the pinned image, or the retained evidence is unavailable.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PRODUCER = HERE / 'source_derivative.py'
RUNNER = HERE / 'run_source_derivative.py'
IMAGE = 'sha256:412b8b51f1d635cea96e970e50e5c72a5bd3047c23ff71c64de68b5cd57bdfe4'
PODMAN_ROOT = '/home/duhaochen/.local/share/containers/storage'
PODMAN_RUNROOT = '/tmp/codex-podman-runtime/containers'
EVIDENCE = Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-research-tie-readiness-v1')
PARENT = Path('/home/duhaochen/dtco-m2-inputs/hierarchical-latch-assembly-v1/seam-safe-row-plan-v1')
PARENT_GDS = PARENT / 'preflight/inv/candidate.gds'
PARENT_SOURCE = PARENT / 'preflight/inv/cell.sp'
PARENT_LEF = PARENT / 'cut-visibility-v1/inv-with-cuts.lef'
LAYER_MAP = PARENT / 'preflight/inv/layer-map.json'
TIEHI_SP = EVIDENCE / 'research_tiehi_inv_v1.sp'
TIELO_SP = EVIDENCE / 'research_tielo_inv_v1.sp'
RETAINED = {
    'research_tiehi_inv_v1': {
        # GDSII BGNLIB/BGNSTR timestamps make raw GDS bytes differ between runs, so the qualified
        # retained layout is pinned by its canonical shape-record digest; LEF export is deterministic.
        'record': 'e6b9550ccb6d41ebe89ce71b0ef26189e2ec00ecc86377f0571630d0b8c37934',
        'lef': 'bbd87b87eb10ed7ff378df61653ab93b1020e81cfbe2a52b76a2c6c7903d0d79',
    },
    'research_tielo_inv_v1': {
        'record': '1f89c4d7c41261e45cc85035c8b76621dd56842a9be61cc5b0cf25d7c336d32f',
        'lef': 'c0abe880629924eec74120e55d39b005f2148e5810ffdec3cbe87c6f0056caf6',
    },
}
GENERATION_EVIDENCE_KEYS = {
    'schemaVersion', 'master', 'function', 'gds', 'gdsRecordSha256', 'lef', 'lefEvidence',
    'producer', 'request', 'parent', 'derivedLayerMap', 'audits',
    'nativeGeneration', 'nativePvRun', 'nativeSimulationRun',
}
GENERATION_VERIFICATION_KEYS = {
    'schemaVersion', 'hard_gate_pass', 'mode', 'master', 'gdsRecordSha256', 'producer', 'request',
    'audits', 'nativeGeneration', 'nativePvRun', 'nativeSimulationRun', 'scope',
}


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def podman_available():
    if shutil.which('podman') is None:
        return False, 'podman not installed'
    for path in (PARENT_GDS, PARENT_SOURCE, PARENT_LEF, LAYER_MAP, TIEHI_SP, TIELO_SP, PRODUCER, RUNNER):
        if not path.is_file():
            return False, 'missing required real input: ' + str(path)
    probe = subprocess.run(['podman', '--root', PODMAN_ROOT, '--runroot', PODMAN_RUNROOT,
                            'image', 'exists', IMAGE], capture_output=True, text=True)
    if probe.returncode != 0:
        return False, 'pinned research image not present'
    return True, ''


AVAILABLE, REASON = podman_available()


def base_request():
    return {
        'schemaVersion': 'acg.source-derivative.v1',
        'mode': 'parent-gate-bridge',
        'parent': {
            'gds': {'path': str(PARENT_GDS), 'sha256': sha(PARENT_GDS)},
            'source': {'path': str(PARENT_SOURCE), 'sha256': sha(PARENT_SOURCE)},
            'lef': {'path': str(PARENT_LEF), 'sha256': sha(PARENT_LEF)},
        },
        'layerMapSource': {'path': str(LAYER_MAP), 'sha256': sha(LAYER_MAP)},
        'derivedLayerMap': {'schemaVersion': 'acg.lef.layer-map.v3',
                            'name': 'source-bound-tie-cut-aware',
                            'scope': 'Derived research ties: exact connected conductor and cut ownership, '
                                     'no native legal-placement qualification'},
        'frame': {'dbuUm': 0.00025, 'nominalSizeNm': [9390, 2700], 'siteWidthNm': 30,
                  'siteHeightNm': 2700, 'rowCount': 1},
        'bridgeLayer': [68, 20],
        'lefWriter': {'path': str(REPO / 'scripts/acg_cellgen/lef_writer.py'),
                      'sha256': sha(REPO / 'scripts/acg_cellgen/lef_writer.py')},
        'cells': [
            {'name': 'research_tiehi_inv_v1', 'output': 'HI', 'function': '1', 'gateSupply': 'VSS',
             'netlist': {'path': str(TIEHI_SP), 'sha256': sha(TIEHI_SP)},
             'bridgeBoxNm': [425, 660, 605, 810]},
            {'name': 'research_tielo_inv_v1', 'output': 'LO', 'function': '0', 'gateSupply': 'VDD',
             'netlist': {'path': str(TIELO_SP), 'sha256': sha(TIELO_SP)},
             'bridgeBoxNm': [425, 1590, 605, 2040]},
        ],
    }


class SourceDerivativeTests(unittest.TestCase):
    maxDiff = 4000

    @unittest.skipUnless(AVAILABLE, 'real container inputs unavailable: ' + REASON)
    def test_reproduces_retained_tie_geometry(self):
        work = Path(tempfile.mkdtemp(prefix='acg-source-derivative-'))
        try:
            request = base_request()
            request_path = work / 'request.json'
            request_path.write_text(json.dumps(request, indent=2) + '\n')
            output = work / 'output'
            probe = subprocess.run([
                'python3', str(RUNNER), '--request', str(request_path), '--output', str(output),
                '--image', IMAGE, '--podman-root', PODMAN_ROOT, '--podman-runroot', PODMAN_RUNROOT,
            ], capture_output=True, text=True, timeout=300)
            self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
            result = json.loads((output / 'geometry-result.json').read_text())
            self.assertEqual(result['status'], 'GEOMETRY_PASS')
            self.assertFalse(result['nativeGeneration'])
            self.assertFalse(result['nativePvRun'])
            self.assertEqual(len(result['cells']), 2)
            for cell in result['cells']:
                name = cell['name']
                self.assertEqual(cell['gdsRecordSha256'], RETAINED[name]['record'],
                                 'derived geometry differs from the retained qualified derivative for ' + name)
                self.assertEqual(len(cell['gdsRecordSha256']), 64)
                self.assertEqual(cell['lef']['sha256'], RETAINED[name]['lef'],
                                 'derived LEF differs from the retained qualified derivative for ' + name)
                lef = Path(cell['lef']['path']).read_text()
                self.assertNotIn('\n  PIN A\n', lef)
                self.assertNotIn('SYMMETRY X', lef)
                self.assertIn('SIZE 9.39 BY 2.7', lef)
                self.assertIn('\n  PIN ' + cell['output'] + '\n', lef)
                self.assertIn('\n  PIN ' + cell['gateSupply'] + '\n', lef)
                self.assertTrue(cell['exactParentPlusBridge'])
                self.assertTrue(cell['outputAndOppositeSupplyDisjoint'])
                self.assertTrue(cell['serializedRecordParity'])
                self.assertEqual({row['old'] for row in cell['textReplacements']}, {'A', 'Y'})
                # Platform-facing source binding for this derived cell.
                evidence_ref = cell['generationEvidence']
                evidence_file = Path(evidence_ref['path'])
                self.assertTrue(evidence_file.is_file(), 'missing generation evidence: ' + str(evidence_file))
                self.assertEqual(sha(evidence_file), evidence_ref['sha256'],
                                 'generationEvidence reference hash differs for ' + name)
                evidence = json.loads(evidence_file.read_text())
                self.assertEqual(set(evidence), GENERATION_EVIDENCE_KEYS)
                self.assertEqual(evidence['schemaVersion'], 'acg.source-derivative-generation.v1')
                self.assertEqual(evidence['master'], name)
                self.assertEqual(evidence['function'], cell['function'])
                self.assertEqual(evidence['gds'], cell['gds'])
                self.assertEqual(evidence['gdsRecordSha256'], cell['gdsRecordSha256'])
                self.assertEqual(evidence['lef'], cell['lef'])
                self.assertEqual(evidence['lefEvidence'], cell['lefEvidence'])
                self.assertEqual(evidence['producer'],
                                 {'path': str(PRODUCER), 'sha256': sha(PRODUCER)})
                self.assertEqual(evidence['request'],
                                 {'path': str(request_path.resolve()), 'sha256': sha(request_path)})
                self.assertEqual(evidence['parent'],
                                 {'gdsSha256': request['parent']['gds']['sha256'],
                                  'sourceSha256': request['parent']['source']['sha256'],
                                  'lefSha256': request['parent']['lef']['sha256']})
                self.assertEqual(evidence['derivedLayerMap'], result['derivedLayerMap'])
                self.assertEqual(evidence['audits'],
                                 {'exactParentPlusBridge': True, 'intendedAAndSupplyM1Joined': True,
                                  'outputAndOppositeSupplyDisjoint': True, 'serializedRecordParity': True})
                self.assertFalse(evidence['nativeGeneration'])
                self.assertFalse(evidence['nativePvRun'])
                self.assertFalse(evidence['nativeSimulationRun'])
                # Platform generation-verification artifact (routed-generation hard gate).
                verification_ref = cell['generationVerification']
                verification_file = Path(verification_ref['path'])
                self.assertTrue(verification_file.is_file(), 'missing generation verification: ' + str(verification_file))
                self.assertEqual(sha(verification_file), verification_ref['sha256'],
                                 'generationVerification reference hash differs for ' + name)
                verification = json.loads(verification_file.read_text())
                self.assertEqual(set(verification), GENERATION_VERIFICATION_KEYS)
                self.assertEqual(verification['schemaVersion'], 'acg.source-derivative-verification.v1')
                self.assertIs(verification['hard_gate_pass'], True)
                self.assertEqual(verification['mode'], 'source-derivative')
                self.assertEqual(verification['master'], name)
                self.assertEqual(verification['gdsRecordSha256'], cell['gdsRecordSha256'])
                self.assertEqual(verification['producer'], {'sha256': sha(PRODUCER)})
                self.assertEqual(verification['request'], {'sha256': sha(request_path)})
                self.assertEqual(verification['audits'],
                                 {'exactParentPlusBridge': True, 'intendedAAndSupplyM1Joined': True,
                                  'outputAndOppositeSupplyDisjoint': True, 'serializedRecordParity': True})
                self.assertFalse(verification['nativeGeneration'])
                self.assertFalse(verification['nativePvRun'])
                self.assertFalse(verification['nativeSimulationRun'])
                self.assertIn('no MR synthesis', verification['scope'])
            derived_map = json.loads(Path(result['derivedLayerMap']['path']).read_text())
            self.assertEqual(derived_map['schemaVersion'], 'acg.lef.layer-map.v3')
            self.assertEqual(derived_map['name'], 'source-bound-tie-cut-aware')
            self.assertTrue(any(rule['cut'] == [68, 44] and rule['lef'] == 'via'
                                for rule in derived_map['connectivity']))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    @unittest.skipUnless(AVAILABLE, 'real container inputs unavailable: ' + REASON)
    def test_changed_parent_hash_is_rejected(self):
        work = Path(tempfile.mkdtemp(prefix='acg-source-derivative-neg-'))
        try:
            request = base_request()
            request['parent']['gds']['sha256'] = '0' * 64
            request_path = work / 'request.json'
            request_path.write_text(json.dumps(request, indent=2) + '\n')
            probe = subprocess.run([
                'python3', str(RUNNER), '--request', str(request_path), '--output', str(work / 'out'),
                '--image', IMAGE, '--podman-root', PODMAN_ROOT, '--podman-runroot', PODMAN_RUNROOT,
            ], capture_output=True, text=True, timeout=300)
            self.assertNotEqual(probe.returncode, 0)
            detail = (work / 'out' / 'producer-run.log').read_text()
            self.assertIn('parent GDS hash differs', detail)
            self.assertEqual(list((work / 'out').glob('*/generation-evidence.json')), [],
                             'failed run must not write generation evidence')
            self.assertEqual(list((work / 'out').glob('*/generation-verification.json')), [],
                             'failed run must not write generation verification')
        finally:
            shutil.rmtree(work, ignore_errors=True)

    @unittest.skipUnless(AVAILABLE, 'real container inputs unavailable: ' + REASON)
    def test_mismatched_netlist_and_invented_output_are_rejected(self):
        work = Path(tempfile.mkdtemp(prefix='acg-source-derivative-neg2-'))
        try:
            request = base_request()
            request['cells'][0]['netlist'] = {'path': str(TIELO_SP), 'sha256': sha(TIELO_SP)}
            request_path = work / 'request.json'
            request_path.write_text(json.dumps(request, indent=2) + '\n')
            probe = subprocess.run([
                'python3', str(RUNNER), '--request', str(request_path), '--output', str(work / 'out'),
                '--image', IMAGE, '--podman-root', PODMAN_ROOT, '--podman-runroot', PODMAN_RUNROOT,
            ], capture_output=True, text=True, timeout=300)
            self.assertNotEqual(probe.returncode, 0)
            detail = (work / 'out' / 'producer-run.log').read_text()
            self.assertIn('derived netlist subckt differs', detail)
            self.assertEqual(list((work / 'out').glob('*/generation-evidence.json')), [],
                             'failed run must not write generation evidence')
            self.assertEqual(list((work / 'out').glob('*/generation-verification.json')), [],
                             'failed run must not write generation verification')
        finally:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
