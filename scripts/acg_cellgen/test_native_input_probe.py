import unittest
from native_input_probe import compare, inv_geometry

class NativeProbeTest(unittest.TestCase):
    def test_permuted_diffusions_and_missing_body_are_explicit(self):
        m={'cells':[{'sourceCell':'inv','devices':[{'sourceInstance':'X0','generatorNodes':['Y','A','VSS','VSS'],'generatorModel':'nmos'}]}]}
        r=compare(m,'inv','NMOS : X0(1) [VSS A Y]')
        self.assertEqual(r['matchedCount'],1)
        self.assertIn('body not represented',r['deviceChecks'][0]['note'])
        self.assertEqual(compare(m,'inv','NMOS : X0(1) [VSS B Y]')['matchedCount'],0)
        with self.assertRaises(ValueError):compare(m,'inv','NMOS : X0(1) [VSS A Y]\nNMOS : X0(1) [VSS A Y]')
    def test_geometry_rejects_missing_rectangles(self):
        with self.assertRaises(ValueError):inv_geometry('USERUNITS 2.5e-4;')

if __name__=='__main__':unittest.main()
