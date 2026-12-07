import hashlib
from pathlib import Path
import tempfile
import unittest
from functional_inputs import derive, observe_trace

class FunctionalInputsTests(unittest.TestCase):
    def test_remapping_and_micron_normalization(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'candidate.sp';p.write_text('original')
            d={'name':'X1','drain':'Y','gate':'A','source':'VSS','body':'VSS','polarity':'NMOS','modelToken':'nmos','widthNm':'900','lengthNm':'150'}
            cell={'inputSha256':hashlib.sha256(p.read_bytes()).hexdigest(),'name':'inv','ports':['A','Y','VDD','VSS'],'devices':[d]}
            deck=derive(cell,p)
            self.assertIn('sky130_fd_pr__nfet_01v8 w=0.9 l=0.15',deck)
            self.assertEqual(p.read_text(),'original')
            d['modelToken']='not_a_model'
            with self.assertRaises(ValueError):derive(cell,p)
            d['modelToken']='pmos'
            with self.assertRaises(ValueError):derive(cell,p)
            p.write_text('tampered')
            with self.assertRaises(ValueError):derive(cell,p)

    def test_transient_unknown_voltage_is_not_a_logic_pass(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'trace'
            p.write_text(''.join(f'{ns*1e-9} 0 {ns*1e-9} 0.8 {ns*1e-9} -0.0001\n' for ns in (1,3.5,6.5,10.5,14.5,18.5,22.5,24.5,26.5)))
            self.assertTrue(all(x['logic']=='indeterminate' for x in observe_trace(p,1)))
            p.write_text('0 1\n')
            with self.assertRaises(ValueError):observe_trace(p,1)

if __name__=='__main__':unittest.main()
