import inspect
import unittest
import repaired_cts_runner_v3 as runner

class TestBounds(unittest.TestCase):
    def test_elapsed_bounds(self):
        for value in (None, True, -1, float('nan'), float('inf'), 904.01):
            self.assertFalse(runner.valid_elapsed(value, 904))
        for value in (0, 900, 904):
            self.assertTrue(runner.valid_elapsed(value, 904))
        self.assertTrue(runner.valid_elapsed(2100, 2100))
        self.assertFalse(runner.valid_elapsed(2100.01, 2100))

    def test_recalculate_after_check(self):
        source = inspect.getsource(runner.execute)
        loop = source[source.index("for branch in"):]
        self.assertLess(loop.index('check(request_ref)'), loop.index('remaining='))

if __name__ == '__main__': unittest.main()
