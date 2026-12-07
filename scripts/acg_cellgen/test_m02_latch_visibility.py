import unittest

from m02_latch_observed_output import visibility


class VisibilityTest(unittest.TestCase):
    def measured(self, volts):
        rows = [[t,0,0,q] for t,q in enumerate(volts)]
        return visibility(rows,0,len(rows)-1,.25,.75,1)

    def test_transient_and_recovery(self):
        self.assertIsNone(self.measured([0,1,0])['stableHighBeforeReopeningSeconds'])
        result = self.measured([0,1,0,1,1])
        self.assertEqual(result['timeToLowThresholdSeconds'],.25)
        self.assertEqual(result['stableHighBeforeReopeningSeconds'],1.25)

    def test_constant_levels(self):
        self.assertEqual(self.measured([1,1])['stableHighBeforeReopeningSeconds'],1)
        self.assertIsNone(self.measured([0,0])['timeToLowThresholdSeconds'])

    def test_raw_gap_across_boundary(self):
        with self.assertRaisesRegex(ValueError,'gap'):
            visibility([[0,0,0,0],[2,0,0,1]],.5,1.5,.25,.75,1)
