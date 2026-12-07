import unittest
from sequential_characterization import classify, reset_pulse_settled

class TraceTests(unittest.TestCase):
    def test_settled_crossing(self):
        rows = [(2.8e-9,0.0),(2.95e-9,0.0),(3.01e-9,0.0),
                (3.11e-9,1.8),(3.7e-9,1.8),(4e-9,1.8)]
        result = classify(rows, 3e-9)
        self.assertTrue(result["pass"])
        self.assertAlmostEqual(result["clockToQSeconds"], 0.06e-9)
        self.assertFalse(classify(rows, 3e-9, 0.05e-9)["pass"])

    def test_falling_output_crossing_and_settling(self):
        rows = [(2.8e-9,1.8),(2.95e-9,1.8),(3.01e-9,1.8),
                (3.11e-9,0.0),(3.7e-9,0.0),(4e-9,0.0)]
        self.assertTrue(classify(rows, 3e-9, direction="fall")["pass"])
        self.assertFalse(classify(rows, 3e-9, direction="rise")["pass"])

    def test_reset_requires_initial_high_and_settled_low(self):
        rows = [(1.7e-9,1.8),(1.8e-9,1.8),(3.7e-9,0.0),(4e-9,0.0)]
        self.assertTrue(reset_pulse_settled(rows))
        self.assertFalse(reset_pulse_settled(rows[:-1]))
        self.assertFalse(reset_pulse_settled(rows[:-1]+[(4e-9,0.8)]))

    def test_incomplete_or_unsettled_fail(self):
        self.assertFalse(classify([(3e-9,0),(3.1e-9,1.8)],3e-9)["pass"])
        rows = [(2.8e-9,0),(2.95e-9,0),(3.01e-9,0),(3.11e-9,1.8),
                (3.7e-9,0.9),(4e-9,0.9)]
        self.assertFalse(classify(rows,3e-9)["pass"])

if __name__ == "__main__":
    unittest.main()
