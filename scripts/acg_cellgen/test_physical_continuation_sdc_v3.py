"""Offline normalized restoration and explicit power-unit tests; no native tools."""
import json
import unittest
from unittest.mock import patch
import test_physical_continuation_sdc_v1 as fixture
import physical_continuation_sdc_v3 as sdc
import common_eda_units_v1 as units


class NormalizedTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RestoreTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root = self.f.root
        self.f.plan['commonPolicy']['commandUnits'] = {'fixture': 'TEST_ONLY'}
        self.f.save_plan()
        self.f.receipt['plan'] = sdc.ref(self.root/'plan.json')
        self.f.receipt['commonPhysicalReadback'] = {'status': 'NORMALIZED_UNITS_RC_MATCH'}
        observed = {'wireRcSi': list(units.WIRE_RC), 'finalWireRcSi': list(units.WIRE_RC)}
        for tag in ('ACG_COMMON_BEFORE_RC', 'ACG_COMMON_AFTER_SOURCE', 'ACG_COMMON_FINAL'):
            observed[tag] = {'unitsSi': list(units.SCALES), 'roundTrip': [1.]*8}
        self.f.receipt['branches']['reference']['commandUnitsReadback'] = observed
        self.f.save_receipt()
        ctx = patch.object(units, 'validate_policy')
        ctx.start(); self.addCleanup(ctx.stop)

    def prepare(self):
        return sdc.prepare(sdc.ref(self.root/'plan.json'), sdc.ref(self.root/'receipt.json'),
                           'reference', self.f.clocks, self.root/'normalized')

    def log(self):
        text = self.f.log()
        for tag in ('ACG_COMMON_BEFORE_RC', 'ACG_COMMON_AFTER_SOURCE', 'ACG_COMMON_FINAL'):
            text += line(tag+'_UNITS', units.SCALES) + line(tag+'_ROUNDTRIP', [1.]*8)
        return text + line('ACG_COMMON_AFTER_SOURCE_RC', units.WIRE_RC) + line('ACG_COMMON_FINAL_RC', units.WIRE_RC)

    def test_units_precede_sdc_and_rc_and_are_rechecked(self):
        report = self.prepare()
        script = sdc.checked(report['script']).read_text()
        self.assertLess(script.index('set_cmd_units'), script.index('read_sdc'))
        self.assertLess(script.index('read_sdc'), script.index('source '))
        self.assertIn('ACG_COMMON_AFTER_SOURCE_RC', script)
        self.assertIn('ACG_COMMON_FINAL_RC', script)
        self.assertEqual(sdc.checked(report['copies']['setRC']).read_bytes(), (self.root/'rc.tcl').read_bytes())
        result = sdc.verify(self.log(), report)
        self.assertFalse(result['eligibleForPpa'])
        self.assertEqual(result['commandUnitsReadback']['finalWireRcSi'], list(units.WIRE_RC))

    def test_historical_units_receipt_rejected(self):
        self.f.receipt['commonPhysicalReadback']['status'] = 'DECLARED'
        self.f.save_receipt()
        with self.assertRaises(ValueError): self.prepare()

    def test_wrong_realized_rc_and_units_rejected(self):
        for key, value in [('wireRcSi', [1.,2.,3.,4.]), ('finalWireRcSi', [1.,2.,3.,4.])]:
            observed = self.f.receipt['branches']['reference']['commandUnitsReadback']
            old = observed[key]; observed[key] = value; self.f.save_receipt()
            with self.subTest(key=key), self.assertRaises(ValueError): self.prepare()
            observed[key] = old
        self.f.receipt['branches']['reference']['commandUnitsReadback']['ACG_COMMON_FINAL']['unitsSi'][2] = 1.
        self.f.save_receipt()
        with self.assertRaises(ValueError): self.prepare()

    def test_action_unit_reset_and_mutation_rejected(self):
        report = self.prepare()
        self.f.write('action.tcl', '# TEST_ONLY_ACTION')
        stage = sdc.stage_script(report, sdc.ref(self.root/'action.tcl'), self.root/'stage.tcl')
        extra = line('ACG_STAGE_FINAL_UNITS', units.SCALES) + line('ACG_STAGE_FINAL_ROUNDTRIP', [1.]*8)
        extra += line('ACG_STAGE_FINAL_RC', units.WIRE_RC)
        self.assertIn('stageFinal', sdc.verify_stage(self.log()+extra, stage))
        wrong = extra.replace('1205650.0', '1205.65')
        with self.assertRaises(ValueError): sdc.verify_stage(self.log()+wrong, stage)
        self.f.write('action.tcl', 'changed')
        with self.assertRaises(ValueError): sdc.verify_stage(self.log()+extra, stage)

    def test_original_sdc_mutation_rejected(self):
        report = self.prepare(); self.f.write('base.sdc', 'changed')
        with self.assertRaises(ValueError): sdc.verify(self.log(), report)


def line(tag, values):
    return tag+' '+' '.join(str(x) for x in values)+'\n'


class PowerTests(unittest.TestCase):
    def log(self, raw=(2.,3.,4.,9.), native=(.002,.003,.004,.009)):
        return (line('ACG_POWER_UNITS', units.SCALES)+line('ACG_POWER_ROUNDTRIP', [1.]*8)
                +line('ACG_POWER_SCALE', [.001])+line('ACG_POWER_UI', raw)+line('ACG_POWER_NATIVE_SI', native))

    def test_observed_milliwatts_to_watts_not_metric_scaling(self):
        result = sdc.power_watts(self.log())
        for key, value in {'internal':.002,'switching':.003,'leakage':.004,'total':.009}.items():
            self.assertAlmostEqual(result['valuesW'][key], value, places=16)
        self.assertEqual(result['rawValues'], [2.,3.,4.,9.])
        self.assertFalse(result['installedExportProof'])
        self.assertFalse(result['eligibleForPpa'])
        self.assertIn('sta::power_sta_ui', sdc.power_export_tcl())

    def test_native_design_power_namespace_is_explicit(self):
        self.assertIn('[sta::design_power ', sdc.power_export_tcl())
        self.assertNotIn('[design_power ', sdc.power_export_tcl())

    def test_zero_exact_and_no_hidden_floor(self):
        self.assertEqual(sdc.power_watts(self.log((0,0,0,0),(0,0,0,0)))['valuesW']['total'], 0)
        with self.assertRaises(ValueError): sdc.power_watts(self.log((0,0,0,0),(0,0,0,1e-300)))

    def test_missing_duplicate_nonfinite_negative_and_wrong_scale(self):
        valid = self.log()
        bad = [valid.replace('ACG_POWER_UI ', 'MISSING '), valid+line('ACG_POWER_UI',[2,3,4,9]),
               valid.replace('0.001\n','1.0\n'), self.log((2,3,4,float('nan'))),
               self.log((-2,3,4,9)), self.log(native=(2,3,4,9))]
        for text in bad:
            with self.subTest(text=text), self.assertRaises(ValueError): sdc.power_watts(text)


if __name__ == '__main__': unittest.main()
