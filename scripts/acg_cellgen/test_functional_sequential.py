import tempfile
from pathlib import Path
import unittest
from functional_sequential import extract, output_samples, pwl

class DirectedTests(unittest.TestCase):
    def test_positive_control_extraction_and_ambiguity(self):
        stock='.subckt sky A Y\nX1 Y A 0 0 nmos w=1u l=1u\n.ends\n'
        self.assertIn('X1 Y',extract(stock,'sky'))
        with self.assertRaises(ValueError):extract(stock+stock,'sky')
        with self.assertRaises(ValueError):extract(stock,'other')

    def test_samples_check_logic_and_supply(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'trace';p.write_text('1e-9 1.8 1e-9 -0.0001\n2e-9 0.8 2e-9 -0.0002\n')
            s=output_samples(p,[(1,1,'positive'),(2,0,'hold')]);self.assertTrue(s[0]['pass']);self.assertFalse(s[1]['pass']);self.assertEqual(s[1]['supplyCurrentA'],-0.0002)
            with self.assertRaises(ValueError):output_samples(p,[(3,1,'missing')])

    def test_dff_glitches_between_directed_samples_and_after_last_sample(self):
        from m02_7t_fold_inverter_measure import check_dff_hold_intervals
        observations = [dict(timeNs=t, expectedQ=q) for t,q in [(4,0),(13,1),(18,1)]]
        for glitch in (None, 7, 15, 19):
            with self.subTest(glitch=glitch):
                rows = [(t*1e-9, 1.8*int((t>=11) != (t==glitch))) for t in range(21)]
                if glitch is None:
                    check_dff_hold_intervals(rows,observations)
                else:
                    with self.assertRaisesRegex(ValueError,'DFF output transitions'):
                        check_dff_hold_intervals(rows,observations)

    def test_waveform_transitions_are_explicit(self):
        self.assertEqual(pwl(0,[(5,1),(10,0)]),'PWL(0n 0.0 5n 0.0 5.02n 1.8 10n 1.8 10.02n 0.0)')

if __name__=='__main__':unittest.main()
