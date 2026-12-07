import unittest
from small_basis_synthesis import cell_spans, subset, ALLOWED, PREFIX

class LibertyBasisTest(unittest.TestCase):
    def test_balanced_groups_preserve_selected_and_reject_missing(self):
        text='library (test) {\n' + ''.join('    cell ("'+PREFIX+x+'") { comment : "}"; pin (A) { direction : input; } }\n' for x in sorted(ALLOWED))+'    cell ("discard") { area : 42; }\n}\n'
        reduced=subset(text);self.assertEqual(len(cell_spans(reduced)),len(ALLOWED));self.assertNotIn('cell ("discard")',reduced);self.assertIn('comment : "}"',reduced)
        with self.assertRaises(ValueError):subset(text.replace(PREFIX+'inv_1','wrong'))
        with self.assertRaises(ValueError):cell_spans('    cell ("bad") {')
if __name__=='__main__':unittest.main()
