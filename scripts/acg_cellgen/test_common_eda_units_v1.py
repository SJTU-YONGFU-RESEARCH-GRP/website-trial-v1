import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import common_eda_units_v1 as u

def native():
    lines=[]
    for tag in ('ACG_COMMON_BEFORE_RC','ACG_COMMON_AFTER_SOURCE','ACG_COMMON_FINAL'):
        lines += [tag+'_UNITS '+' '.join(map(str,u.SCALES)),
                  tag+'_ROUNDTRIP '+' '.join(['1']*8)]
    lines += [tag+' '+' '.join(map(str,u.WIRE_RC))
              for tag in ('ACG_COMMON_AFTER_SOURCE_RC','ACG_COMMON_FINAL_RC')]
    return '\n'.join(lines)

class Units(unittest.TestCase):
    def test_same_rc_before_after(self):
        self.assertEqual(u.verify(native())['wireRcSi'],list(u.WIRE_RC))
    def test_missing_null_nonfinite_bool_wrong_scale(self):
        for bad in (None,'null','nan',True,1205.65):
            with self.subTest(bad=bad),self.assertRaises((TypeError,ValueError)):
                u.compare([bad,*u.WIRE_RC[1:]],u.WIRE_RC)
        for line in ('ACG_COMMON_FINAL_RC 1 2 3 4','ACG_COMMON_FINAL_UNITS 1'):
            with self.assertRaises(ValueError):u.verify(native()+'\n'+line)
        with self.assertRaises(ValueError):u.verify(native().replace('ACG_COMMON_FINAL_RC','omitted'))
    def test_conversion_float_tolerance_not_physical_waiver(self):
        vals=[9.999999717180685e-10,9.999999960041972e-13,1000.,9.999999974752427e-7,
              1.,.0010000000474974513,.0010000000474974513,9.999999949504854e-13]
        u.compare(vals,u.SCALES)
        for i in range(8):
            bad=vals.copy();bad[i]*=1.001
            with self.assertRaises(ValueError):u.compare(bad,u.SCALES)
    def test_explicit_power_api_and_distance(self):
        t=u.normalize_tcl('ACG_COMMON_BEFORE_RC')
        self.assertIn('-resistance kohm -distance um -voltage V -current mA',t)
        self.assertIn('sta::set_cmd_unit_scale power 0.001',t)
        self.assertNotIn('-power',t)
        self.assertIn('sta::${unit}_ui_sta',t)
    def test_tcl_runtime_rejects_source_unit_and_rc_drift(self):
        # Real Tcl interpreter, stubbed EDA conversions only: no EDA process.
        stub='namespace eval sta {}\nnamespace eval est {}\n'
        stub+='proc set_cmd_units {args} {}\nproc sta::set_cmd_unit_scale {args} {}\n'
        for name,scale in zip(u.NAMES,u.SCALES):
            stub+=f'proc sta::{name}_ui_sta {{x}} {{return {scale}}}\n'
            stub+=f'proc sta::{name}_sta_ui {{x}} {{return [expr {{$x/{scale}}}]}}\n'
        stub+='proc sta::cmd_scene {} {return scene}\n'
        for name,value in zip(('wire_signal_resistance','wire_signal_capacitance','wire_clk_resistance','wire_clk_capacitance'),u.WIRE_RC):
            stub+=f'proc est::{name} {{scene}} {{return {value}}}\n'
        prefix=stub+u.normalize_tcl('BEFORE')
        check=u.units_tcl('AFTER')+'\n'+u.rc_tcl('AFTER')
        for change,passed in (('',True),('proc sta::resistance_ui_sta {x} {return 1}',False),
                              ('proc sta::power_ui_sta {x} {return 1e-9}',False),
                              ('proc est::wire_signal_resistance {scene} {return 1205.65}',False)):
            with self.subTest(change=change),tempfile.TemporaryDirectory() as tmp:
                deck=Path(tmp)/'test.tcl';deck.write_text(prefix+change+'\n'+check)
                proc=subprocess.run(['/usr/bin/tclsh',str(deck)],capture_output=True,text=True,timeout=2)
                self.assertEqual(proc.returncode==0,passed,proc.stderr)

    def test_probe_source_tool_library_required(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            def put(name,obj):
                p=root/name;p.write_text(json.dumps(obj));return dict(path=str(p),sha256='unused')
            r=lambda name:dict(path=name,sha256='0'*64)
            op=r('tool');rc=r('rc');libs={b:r(b) for b in ('reference','treatment')}
            probep=put('plan',dict(openroad=op,setRc=rc,branches={b:dict(library=libs[b]) for b in libs}))
            receipt=dict(status='PAIRED_NORMALIZED_UNITS_RC_EQUAL',inputsUnchanged=True,plan=probep,
                branches={b:dict(process=dict(exitCode=0,groupAbsent=True),observation=dict(
                    NORMALIZED=dict(unitsSi=list(u.SCALES),wireRcSi=list(u.WIRE_RC)))) for b in libs})
            rec=put('receipt',receipt)
            plan=dict(openroad=op,setRC=rc,branches={b:dict(library=libs[b]) for b in libs},
                commonPolicy=dict(commandUnits=dict(schemaVersion='acg.common-eda-command-units.v1',
                    units=u.DECLARATION.copy(),installedProbe=rec)))
            with patch.object(u,'checked',side_effect=lambda r:Path(r['path'])):
                u.validate_policy(plan)
                for field in ('openroad','setRC'):
                    bad=json.loads(json.dumps(plan));bad[field]=r('wrong')
                    with self.assertRaises(ValueError):u.validate_policy(bad)
                bad=json.loads(json.dumps(plan));bad['branches']['treatment']['library']=r('different')
                with self.assertRaises(ValueError):u.validate_policy(bad)
                bad=json.loads(json.dumps(plan));bad['commonPolicy']['commandUnits']['units']['resistance']='ohm'
                with self.assertRaises(ValueError):u.validate_policy(bad)
                receipt['inputsUnchanged']=False;put('receipt',receipt)
                with self.assertRaises(ValueError):u.validate_policy(plan)

if __name__=='__main__':unittest.main()
