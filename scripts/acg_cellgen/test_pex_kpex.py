import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('pex',Path(__file__).with_name('pex_kpex.py'))
pex=importlib.util.module_from_spec(spec);spec.loader.exec_module(pex)

class ExtractedRCValidation(unittest.TestCase):
    # Actual KPEX writer conventions: micron-valued subcircuit devices,
    # continued parameters, and SPICE attofarad capacitance suffixes.
    netlist='''* KPEX distributed RC
.SUBCKT inv VPB VPWR VGND A Y VNB
X$1 Y.P0 A.P0 VPWR.P0 VPB sky130_fd_pr__pfet_01v8_hvt l=0.15 w=1
+ as=0.26 ad=0.26 ps=2.52 pd=2.52
R1 A A.P0 13.5
R2 Y Y.P0 585
Cext_1 A.P0 Y.P0 3.33191a
Cext_2 Y.P0 VNB 2f
.ENDS inv
'''
    ports=['A','Y','VPWR','VGND','VPB','VNB']
    def inspect(self,text=None,ports=None):
        return pex.inspect_netlist(text or self.netlist,'inv',ports or self.ports)
    def test_real_writer_units_and_rc(self):
        result=self.inspect()
        self.assertEqual((result['devices'],result['resistors'],result['capacitors']),(1,2,2))
        self.assertAlmostEqual(result['summedCapacitanceFarads']/1e-15,2.00333191)
        self.assertEqual(result['summedResistanceOhms'],598.5)
    def test_no_device_only_scope_promotion(self):
        with self.assertRaises(ValueError):self.inspect('\n'.join(x for x in self.netlist.splitlines() if not x.startswith('R')))
    def test_floating_body_port_rejected(self):
        with self.assertRaises(ValueError):self.inspect(self.netlist.replace(' A Y VNB',' A Y'))
    def test_unsupported_model_or_directives_rejected(self):
        for text in (self.netlist.replace('pfet_01v8_hvt','other_model'),self.netlist.replace('R1 A A.P0 13.5','.include secret.sp')):
            with self.assertRaises(ValueError):self.inspect(text)
    def test_invalid_values_rejected(self):
        for value in ('nan','inf','-1','0','1e999','2garbage'):
            with self.assertRaises((ValueError,KeyError)):self.inspect(self.netlist.replace('13.5',value))
    def test_duplicate_element_rejected(self):
        with self.assertRaises(ValueError):self.inspect(self.netlist.replace('R2 Y','R1 Y'))
    def test_hash_change_rejected(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'asset';p.write_text('original');ref=pex.frozen(p);p.write_text('changed')
            with self.assertRaises(ValueError):pex.check_ref(ref)

    def test_explicit_substrate_must_match_declared_port(self):
        import sys, types
        from unittest.mock import patch
        klayout=types.ModuleType('klayout');klayout.__path__=[]
        db=types.ModuleType('klayout.db');db.__version__='0.30.5';klayout.db=db
        package=types.ModuleType('klayout_pex')
        for value in (None,'VNB','vss','VSS;bad',True):
            payload={'gds':{},'cell':'inv','ports':['A','Y','VDD','VSS']}
            if value is not None:payload['substrateNet']=value
            with self.subTest(value=value), patch.dict(sys.modules,{'klayout':klayout,'klayout.db':db,'klayout_pex':package}), patch.object(pex.importlib.metadata,'version',return_value='0.6.5'), patch.object(pex,'check_ref',return_value=Path('/gds')), patch.object(pex,'_run_native') as native:
                with self.assertRaisesRegex(ValueError,'exact declared port'):
                    pex.run(payload,Path('/unused'),1)
                native.assert_not_called()
    def test_shared_driver_group_rejected_before_launch(self):
        from unittest.mock import patch
        with patch.object(pex.os,'getpgrp',return_value=10), patch.object(pex.os,'getpid',return_value=11), patch.object(pex.subprocess,'Popen') as native:
            with self.assertRaisesRegex(RuntimeError,'dedicated driver process group'):
                pex._run_native([],None,{},1)
            native.assert_not_called()

if __name__=='__main__':unittest.main()
