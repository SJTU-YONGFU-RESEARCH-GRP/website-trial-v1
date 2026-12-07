import math
import unittest
from timestamp_gap_ulp import interval_within_limit
class TimestampGapTests(unittest.TestCase):
    def test_actual_rounding_case(self):
        self.assertTrue(interval_within_limit(7.899583333334343e-08,7.900083333334343e-08,5e-12))
    def test_real_excess_is_rejected(self):
        self.assertFalse(interval_within_limit(70e-9,70e-9+5.005e-12,5e-12))
    def test_exact_bound_and_above_allowance(self):
        self.assertTrue(interval_within_limit(0.,5e-12,5e-12))
        a=70e-9;b=a+5e-12
        for _ in range(4):b=math.nextafter(b,math.inf)
        self.assertFalse(interval_within_limit(a,b,5e-12))
    def test_invalid_and_unresolvable(self):
        for a,b,l in [(1.,1.,1e-6),(0.,1.,0.),(-1.,1.,1.),(0.,math.inf,1.),(1e12,math.nextafter(1e12,math.inf),1e-12),(True,1.,1.)]:
            with self.subTest(a=a,b=b,l=l):
                with self.assertRaises(ValueError):interval_within_limit(a,b,l)
if __name__=='__main__':unittest.main()
