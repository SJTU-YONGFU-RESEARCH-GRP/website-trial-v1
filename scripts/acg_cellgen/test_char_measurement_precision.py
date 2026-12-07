import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import char_bridge as bridge


class MeasurementPrecisionTests(unittest.TestCase):
    def test_export_rejects_interleaved_commands_and_binds_policy(self):
        for deck in (['title'], ['title', 'meas tran cb_a when v(a)=.5 rise=1', 'print cb_a']):
            with self.assertRaises(ValueError):
                bridge.precision_measurement_commands(deck)
        cfg = {'cells': [], 'models': [], 'modelEntry': {'sha256': 'a'*64}}
        old = bridge.conditions_digest(cfg)
        with patch.dict(bridge.DIRECT_MEASUREMENT_EXPORT, {'precision': 8}):
            self.assertNotEqual(old, bridge.conditions_digest(cfg))
        conditions = json.loads(bridge.conditions_canonical_json(cfg))
        self.assertEqual(conditions['directMeasurementExport']['precision'], 17)
        with patch.object(bridge.scan, 'ngspice_environment', return_value={'NGSPICE_MEAS_PRECISION': '2'}):
            self.assertEqual(bridge.direct_measurement_environment({})['NGSPICE_MEAS_PRECISION'], '17')

    def test_actual_native_measurement_preserves_small_delay_at_large_time(self):
        native = shutil.which('ngspice')
        if not native:
            self.skipTest('ngspice required for numerical regression')
        expected = 33.123456e-12
        ramp = 20e-12
        for start in (2e-6, 100e-6):
            for rising in (True, False):
                with self.subTest(start=start, rising=rising), tempfile.TemporaryDirectory() as tmp:
                    lo, hi = (0, 1) if rising else (1, 0)
                    direction = 'rise' if rising else 'fall'
                    def source(name, offset):
                        return f'V{name} {name} 0 PWL(0 {lo} {start+offset:.17g} {lo} {start+offset+ramp:.17g} {hi})'
                    deck = ['precision regression', source('a', 0), source('b', expected), 'Ra a 0 1k', 'Rb b 0 1k', '.control', 'set numdgt=15', f'tran 1n {start+2e-9:.17g}']
                    for name, node, level in [('input', 'a', .5), ('output', 'b', .5), ('lo', 'b', .2 if rising else .8), ('hi', 'b', .8 if rising else .2)]:
                        deck.append(f'meas tran cb_{name} when v({node})={level} {direction}=1')
                    deck.append(f'meas tran cb_delay trig v(a) val=.5 {direction}=1 targ v(b) val=.5 {direction}=1')
                    deck = bridge.precision_measurement_commands(deck) + ['quit', '.endc', '.end']
                    path = Path(tmp)/'input.cir'
                    path.write_text('\n'.join(deck)+'\n')
                    result = subprocess.run([native, '-b', str(path)], cwd=tmp, env=bridge.direct_measurement_environment({}), capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    values = bridge.measurement_values(result.stdout, full_precision=True)
                    self.assertEqual(set(values), {'cb_input', 'cb_output', 'cb_lo', 'cb_hi', 'cb_delay'})
                    self.assertAlmostEqual(values['cb_output']-values['cb_input'], expected, delta=2e-19)
                    self.assertAlmostEqual(values['cb_hi']-values['cb_lo'], ramp*.6, delta=2e-19)
                    self.assertAlmostEqual(values['cb_delay'], expected, delta=2e-19)


if __name__ == '__main__':
    unittest.main()
