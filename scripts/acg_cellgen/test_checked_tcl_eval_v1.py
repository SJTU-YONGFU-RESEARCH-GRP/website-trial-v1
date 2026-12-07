import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
import checked_tcl_eval_v1 as checked

class Tcl:
    def evalTclString(self, script):
        result = subprocess.run(['tclsh'], input='puts [' + script + ']\n', text=True, capture_output=True, check=True)
        return result.stdout.strip()

class TestCheckedTcl(unittest.TestCase):
    @unittest.skipUnless(shutil.which('tclsh'), 'Tcl interpreter required')
    def test_actual_tcl_success_preserves_utf8_and_empty(self):
        self.assertEqual(checked.evaluate(Tcl(), 'set x {a \u03bc [error no]};set x'), 'a \u03bc [error no]')
        self.assertEqual(checked.evaluate(Tcl(), 'set x {}'), '')
    @unittest.skipUnless(shutil.which('tclsh'), 'Tcl interpreter required')
    def test_actual_tcl_error_retains_stack_and_stops_tail(self):
        with tempfile.TemporaryDirectory() as d:
            evidence=Path(d)/'error.json'
            with self.assertRaisesRegex(RuntimeError, 'specific failure'):
                checked.evaluate(Tcl(), 'error {specific failure};error {unreachable}', evidence)
            result=json.loads(evidence.read_text())
            self.assertEqual(result['returnCode'], 1)
            self.assertIn('-errorinfo', result['options'])
            self.assertNotIn('unreachable', result['result'])
    def test_missing_completion_rejected(self):
        class Bad:
            def evalTclString(self, script):return 'unhandled Tcl error'
        with self.assertRaises(ValueError):checked.evaluate(Bad(), 'set x 1')
    def test_nonzero_return_codes_and_malformed_hex_rejected(self):
        class Fake:
            def __init__(self, raw):self.raw=raw
            def evalTclString(self, script):return self.raw
        for code in (1,2,3,4):
            with self.assertRaises(RuntimeError):checked.evaluate(Fake('ACG_CHECKED_TCL_V1 %d r: o:'%code), '')
        with self.assertRaises(ValueError):checked.evaluate(Fake('ACG_CHECKED_TCL_V1 0 r:zz o:'), '')
if __name__=='__main__':unittest.main()
