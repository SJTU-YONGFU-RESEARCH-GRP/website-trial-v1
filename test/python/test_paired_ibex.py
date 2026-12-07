import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / 'scripts/acg_cellgen/paired_ibex.py'
spec = importlib.util.spec_from_file_location('paired_ibex', MODULE)
paired = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)

class PairedRunnerFenceTests(unittest.TestCase):
    def test_rejects_invalid_pair_identity_before_native_work(self):
        for branch, sha in [('treatment', 'x' * 64), ('other', 'a' * 64)]:
            with self.assertRaisesRegex(ValueError, 'immutable plan identity'):
                paired.execute_native({'schemaVersion':'acg.paired-ibex-native.v1', 'branch':branch, 'planSha256':sha}, '/tmp/unused-pair-run')

    def test_rejects_invalid_or_unbounded_timeout_before_native_work(self):
        for timeout in [True, 0, 7201, 1.5, '7200', None]:
            with self.assertRaisesRegex(ValueError, 'bounded paired flow timeout'):
                paired.execute_native({'schemaVersion':'acg.paired-ibex-native.v1', 'branch':'reference', 'planSha256':'a'*64, 'timeoutSeconds':timeout}, '/tmp/unused-pair-run')

if __name__ == '__main__':
    unittest.main()
