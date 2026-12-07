"""Tests use a synthetic level-1 MOS fixture; it is not a production M0 model."""
import json
import math
from pathlib import Path
import shutil
import tempfile
import unittest

from scan_iv import run, materialize_models

class ScanIVTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.model = self.root/'synthetic.sp'
        self.model.write_text('.model synthetic NMOS level=1 vto=0.4 kp=100u cgso=1n cgdo=1n cbd=1f cbs=1f\n')
        self.config = {'modelFiles':[str(self.model)], 'entry':str(self.model), 'section':None, 'modelName':'synthetic', 'modelKind':'primitive', 'polarity':'n', 'wUm':1, 'lUm':0.5, 'vddV':1.2, 'vssV':0, 'temperatureC':25, 'frequencyHz':1e6}
    def tearDown(self): self.tmp.cleanup()
    def test_model_closure_requires_all_relative_files(self):
        child=self.root/'child.sp'; child.write_text('.model synthetic NMOS level=1\n')
        self.model.write_text('.include "child.sp"\n')
        (self.root/'missing').mkdir()
        with self.assertRaises(ValueError):
            materialize_models([self.model],self.model,self.root/'missing')
        (self.root/'good').mkdir()
        staged=materialize_models([self.model,child],self.model,self.root/'good')
        self.assertIn(str((self.root/'good/model-closure/1.spice')),staged.read_text())

    def test_invalid_identifier_and_missing_file(self):
        bad = dict(self.config, modelName='synthetic\n.end')
        with self.assertRaises(ValueError): run(bad,self.root/'bad','ngspice',10)
        bad = dict(self.config, entry=str(self.root/'missing.sp'))
        with self.assertRaises(FileNotFoundError): run(bad,self.root/'bad','ngspice',10)
    @unittest.skipUnless(shutil.which('ngspice'), 'ngspice unavailable')
    def test_native_subcircuit(self):
        self.model.write_text('.model synthetic NMOS level=1 vto=0.4 kp=100u cgso=1n cgdo=1n\n.subckt wrapper D G S B params: w=1u l=0.5u\nM1 D G S B synthetic w={w} l={l}\n.ends wrapper\n')
        config = dict(self.config, modelName='wrapper', modelKind='subckt')
        result = run(config,self.root/'subckt',shutil.which('ngspice'),30)
        self.assertGreater(result['metrics']['IdriveA'],result['metrics']['IoffA'])
        self.assertGreater(result['metrics']['CggF'],0)

    @unittest.skipUnless(shutil.which('ngspice'), 'ngspice unavailable')
    def test_native_synthetic(self):
        result = run(self.config,self.root/'result',shutil.which('ngspice'),30)
        m = result['metrics']
        self.assertTrue(all(math.isfinite(v) for v in m.values()))
        self.assertGreater(m['IdriveA'], m['IoffA'])
        self.assertGreater(m['IoffA'], -1e-12)
        self.assertGreater(m['CggF'],0)
        self.assertTrue((self.root/'result'/'iv.png').is_file())
        self.assertEqual(json.loads((self.root/'result'/'metrics.json').read_text()),result)
        print('Synthetic native metrics:',m)

if __name__=='__main__': unittest.main()
