"""Synthetic fixture only: these are not official M0 cells."""
import json
from pathlib import Path
import tempfile
import unittest
from scan_substitute import run

AST='/home/duhaochen/SPICE-Model-AST'
FIXTURE='''* synthetic fixture, not an official standard cell
.model nmod nmos level=1
.model pmod pmos level=1
.subckt test_inv A Y VDD VSS
MNI Y A VSS VSS nmod w=1u
+ l=0.2u ad=4p
MPI Y A VDD VDD pmod w=2u l=0.2u
.ends test_inv
.subckt test_nand A B Y VDD VSS
MNN Y A VSS VSS nmod w=1u l=0.2u
MPN Y A VDD VDD pmod w=2u l=0.2u
.ends test_nand
.subckt test_xor A B Y VDD VSS
MNX Y A VSS VSS nmod w=1u l=0.2u
MPX Y A VDD VDD pmod w=2u l=0.2u
.ends test_xor
'''
class TestSubstitute(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        self.source=self.root/'cells.sp'; self.source.write_text(FIXTURE)
        self.cfg={'sourceNetlists':[str(self.source)],'entry':str(self.source),'cells':{'INV':'test_inv','NAND2':'test_nand','XOR3':'test_xor'}, 'nmos':[{'name':'nmod','kind':'primitive'}], 'pmos':[{'name':'pmod','kind':'primitive'}], 'wUm':3.0,'lUm':0.1}
    def tearDown(self): self.temp.cleanup()
    def test_native_ast_preserves_everything_else(self):
        result=run(self.cfg,self.root/'out',AST)
        actual=(self.root/'out/cells.sp').read_text()
        expected=FIXTURE.replace('w=1u','w=3.0000000000000001e-06').replace('l=0.2u ad=4p','l=9.9999999999999995e-08 ad=4p').replace('nmod w=3.0000000000000001e-06 l=0.2u','nmod w=3.0000000000000001e-06 l=9.9999999999999995e-08')
        self.assertEqual(actual,expected)
        self.assertEqual(self.source.read_text(),FIXTURE)
        self.assertEqual(len(result['changes']),3)
        self.assertEqual(json.loads((self.root/'out/audit.json').read_text()),result)
    def test_subcircuit_micrometre_units(self):
        self.source.write_text(FIXTURE.replace('MNI','XNI').replace('MNN','XNN').replace('MNX','XNX'))
        cfg=dict(self.cfg, nmos=[{'name':'nmod','kind':'subckt'}], dimensionUnit='micrometres')
        result=run(cfg,self.root/'out',AST)
        self.assertEqual(len(result['changes']),3)
        self.assertIn('XNI Y A VSS VSS nmod w=3', (self.root/'out/cells.sp').read_text())

    def test_rejects_ambiguous_and_missing(self):
        config=dict(self.cfg, pmos=self.cfg['nmos'])
        with self.assertRaises(ValueError): run(config,self.root/'out',AST)
        config=dict(self.cfg, nmos=[{'name':'other','kind':'primitive'}])
        with self.assertRaises(ValueError): run(config,self.root/'out',AST)
    def test_rejects_includes_and_bad_syntax(self):
        other=self.root/'other.sp'; other.write_text('* synthetic child\n')
        self.source.write_text('.include "other.sp"\n'+FIXTURE)
        with self.assertRaises(ValueError): run(self.cfg,self.root/'out',AST)
        self.source.write_text(FIXTURE.replace('.ends test_inv','.ends wrong'))
        with self.assertRaises(ValueError): run(self.cfg,self.root/'out',AST)
    def test_rejects_hierarchical_unknown(self):
        self.source.write_text(FIXTURE.replace('MNI Y A VSS VSS nmod', 'XNI Y A VSS VSS nested'))
        with self.assertRaises(ValueError): run(self.cfg,self.root/'out',AST)
if __name__=='__main__': unittest.main()
