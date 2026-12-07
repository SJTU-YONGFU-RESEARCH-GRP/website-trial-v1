import math
import unittest
from timestamp_bounds_ulp_v2 import interval_within_limit, interval_at_least_minimum
from timestamp_gap_ulp import interval_within_limit as original_max

class BoundsTests(unittest.TestCase):
    def test_quiet_window_rounding(self):
        a,b=70.08333333333334e-9,71.08333333333333e-9
        self.assertLess(b-a,1e-9)
        self.assertTrue(interval_at_least_minimum(a,b,1e-9))
    def test_minimum_material_short_and_ulp_short(self):
        a=70e-9
        self.assertFalse(interval_at_least_minimum(a,a+0.999e-9,1e-9))
        b=a+1e-9
        for _ in range(4): b=math.nextafter(b,-math.inf)
        self.assertFalse(interval_at_least_minimum(a,b,1e-9))
    def test_exact_minimum_and_maximum(self):
        self.assertTrue(interval_at_least_minimum(0.,1e-9,1e-9))
        self.assertTrue(interval_within_limit(0.,5e-12,5e-12))
        self.assertFalse(interval_within_limit(70e-9,70e-9+5.005e-12,5e-12))
    def test_maximum_compatibility(self):
        for a,b,l in [(7.899583333334343e-8,7.900083333334343e-8,5e-12),(0.,5e-12,5e-12),(70e-9,70e-9+5.005e-12,5e-12)]:
            self.assertEqual(interval_within_limit(a,b,l),original_max(a,b,l))
    def test_invalid_or_underresolved_both_directions(self):
        cases=[(1.,1.,1e-6),(0.,1.,0.),(-1.,1.,1.),(0.,math.inf,1.),(1e12,math.nextafter(1e12,math.inf),1e-12),(True,1.,1.)]
        for fn in (interval_at_least_minimum,interval_within_limit):
            for args in cases:
                with self.subTest(fn=fn.__name__,args=args):
                    with self.assertRaises(ValueError): fn(*args)
if __name__=='__main__':unittest.main()
