#!/usr/bin/env python3
"""Contract tests for the LATCH_N producer (validation paths only; no real measurement is fabricated)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PRODUCER = REPO / 'scripts/acg_cellgen/latch_producer.py'


def run(request: dict, output: Path) -> subprocess.CompletedProcess:
    tmp = Path(tempfile.mkdtemp(prefix='acg-latch-producer-'))
    request_path = tmp / 'request.json'
    request_path.write_text(json.dumps(request))
    return subprocess.run([sys.executable, '-B', str(PRODUCER), '--input', str(request_path), '--output', str(output)],
                          capture_output=True, text=True, cwd=REPO)


class LatchProducerContractTest(unittest.TestCase):
    def test_rejects_unknown_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run({'schemaVersion': 'unknown'}, Path(directory) / 'out')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('invalid request schema', result.stderr)

    def test_rejects_changed_input_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.json'
            source.write_text('{"real": true}\n')
            request = {
                'schemaVersion': 'acg.latch-producer-request.v1',
                'cellName': 'research_hierarchical_latch',
                'contract': {}, 'capacitanceRequest': {}, 'capacitanceResult': {},
                'timing': {}, 'constraints': {}, 'testedHighPulse': {}, 'leakage': {},
                'areaUm2': 1.0, 'areaEvidence': {'path': str(source), 'sha256': '0' * 64},
                'extractedNetlist': {'path': str(source), 'sha256': '0' * 64},
                'extractionEvidence': {}, 'netlist': {}, 'gds': {}, 'lef': {},
            }
            result = run(request, Path(directory) / 'out')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('input differs', result.stderr)

    def test_rejects_existing_output_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'out'
            output.mkdir()
            request = {'schemaVersion': 'acg.latch-producer-request.v1'}
            result = run(request, output)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('must not exist', result.stderr)


if __name__ == '__main__':
    unittest.main()
