"""Offline source/clock protocol tests; no EDA tool is started."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import physical_continuation_sdc_v1 as sdc


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.write('base.sdc', 'create_clock -name core_clk -period 100 [get_ports clk_i]\n')
        self.write('rc.tcl', 'set_wire_rc -signal -layer met2\n')
        self.write('cts.odb', 'TEST_BYTES_NOT_NATIVE')
        self.script = ('read_sdc {' + str(self.root/'base.sdc') + '}\nsource {' + str(self.root/'rc.tcl') +
                       '}\nset_input_transition 0.1 [all_inputs]\nset_clock_transition 0.1 [all_clocks]\n')
        self.write('cts.tcl', self.script)
        self.plan = dict(branches={'reference': dict(manifest={'renderedSdc': sdc.ref(self.root/'base.sdc')})},
                         setRC=sdc.ref(self.root/'rc.tcl'),
                         commonPolicy=dict(inputTransitionNs=.1, clockInputTransitionNs=.1))
        self.save_plan()
        self.receipt = dict(plan=sdc.ref(self.root/'plan.json'), status='STRUCTURAL_CTS_ONLY', inputsUnchanged=True,
            branches={'reference': dict(status='STRUCTURAL_CTS_ONLY', script=sdc.ref(self.root/'cts.tcl'),
                checkpoint=sdc.ref(self.root/'cts.odb'), process=dict(exitCode=0, groupAbsent=True))})
        self.save_receipt()
        for name, value in [('validate', {}), ('recheck', None), ('hook', '# ACTIVITY_HOOK'),
                            ('readback', {'scope': 'TEST_ONLY'})]:
            ctx = patch.object(sdc.scoped, name, return_value=value)
            ctx.start(); self.addCleanup(ctx.stop)
        self.clocks = {'core_clk': dict(periodNs=100, sources=['clk_i'])}

    def write(self, name, content): (self.root/name).write_text(content)
    def save_plan(self): self.write('plan.json', json.dumps(self.plan))
    def save_receipt(self): self.write('receipt.json', json.dumps(self.receipt))
    def prepare(self):
        return sdc.prepare(sdc.ref(self.root/'plan.json'), sdc.ref(self.root/'receipt.json'),
                           'reference', self.clocks, self.root/'out')
    def log(self, period='100', propagated='1', name='core_clk', sources='clk_i'):
        return ('ACG_CLOCK_RESTORE_BEGIN\nACG_CLOCK\t' + name.encode().hex() + '\t' + period + '\t' +
                propagated + '\t' + sources.encode().hex() + '\nACG_CLOCK_RESTORE_END\n')

    def test_prepare_preserves_exact_sdc_rc_and_source_recipe(self):
        report = self.prepare()
        self.assertEqual((self.root/'out/renderedSdc.tcl').read_bytes(), (self.root/'base.sdc').read_bytes())
        self.assertEqual((self.root/'out/setRC.tcl').read_bytes(), (self.root/'rc.tcl').read_bytes())
        script = sdc.checked(report['script']).read_text()
        self.assertIn('set_cmd_units -time ns -capacitance pF', script)
        self.assertLess(script.index('set_clock_transition'), script.index('set_propagated_clock'))
        self.assertIn('get_property $clk is_propagated', script)
        self.assertIn('get_property $clk sources', script)
        self.assertFalse(report['nativeRestoreVerified'])
        self.assertFalse(report['eligibleForFlow'])
        self.assertEqual(sdc.verify(self.log(), report)['clocks']['core_clk']['sources'], ['clk_i'])

    def test_hash_changed_after_preparation_rejected(self):
        report = self.prepare(); self.write('base.sdc', 'changed')
        with self.assertRaises(ValueError): sdc.verify(self.log(), report)

    def test_copy_changed_rejected(self):
        report = self.prepare(); self.write('out/renderedSdc.tcl', 'changed')
        with self.assertRaises(ValueError): sdc.recheck(report)

    def test_wrong_cts_plan_receipt_rejected(self):
        self.receipt['plan']['sha256'] = '0'*64; self.save_receipt()
        with self.assertRaises(ValueError): self.prepare()

    def test_failed_cts_receipt_rejected(self):
        self.receipt['branches']['reference']['process']['exitCode'] = 1; self.save_receipt()
        with self.assertRaises(ValueError): self.prepare()

    def test_changed_recipe_even_when_rehashed_rejected(self):
        self.write('cts.tcl', self.script.replace('0.1 [all_inputs]', '0.2 [all_inputs]'))
        self.receipt['branches']['reference']['script'] = sdc.ref(self.root/'cts.tcl'); self.save_receipt()
        with self.assertRaises(ValueError): self.prepare()

    def test_duplicate_or_missing_recipe_rejected(self):
        for text in [self.script + 'set_clock_transition 0.1 [all_clocks]\n', self.script.replace('source ', '# source ')]:
            self.write('cts.tcl', text)
            self.receipt['branches']['reference']['script'] = sdc.ref(self.root/'cts.tcl'); self.save_receipt()
            with self.assertRaises(ValueError): self.prepare()

    def test_missing_duplicate_ideal_and_unexpected_clocks_rejected(self):
        report = self.prepare()
        logs = [self.log(propagated='0'), self.log(name='other'),
                'ACG_CLOCK_RESTORE_BEGIN\nACG_CLOCK_RESTORE_END\n', self.log()+self.log()]
        for log in logs:
            with self.subTest(log=log), self.assertRaises(ValueError): sdc.verify(log, report)

    def test_wrong_period_source_nonfinite_and_malformed_rejected(self):
        report = self.prepare()
        for log in [self.log(period='99'), self.log(period='nan'), self.log(sources='other'),
                    self.log().replace('ACG_CLOCK\t', 'ACG_CLOCK\t0\t')]:
            with self.subTest(log=log), self.assertRaises(ValueError): sdc.verify(log, report)

    def test_scope_failure_cannot_be_hidden_by_valid_clocks(self):
        report = self.prepare()
        with patch.object(sdc.scoped, 'readback', side_effect=ValueError('inactive proof failed')):
            with self.assertRaises(ValueError): sdc.verify(self.log(), report)

    def test_invalid_expected_clock_and_bool_transition_rejected(self):
        self.clocks['core_clk']['periodNs'] = True
        with self.assertRaises(ValueError): self.prepare()
        self.clocks['core_clk']['periodNs'] = 100
        self.plan['commonPolicy']['inputTransitionNs'] = True; self.save_plan()
        self.receipt['plan'] = sdc.ref(self.root/'plan.json'); self.save_receipt()
        with self.assertRaises(ValueError): self.prepare()

    def test_tcl_path_substitutions_escaped(self):
        self.assertEqual(sdc.quote('/tmp/a$[x]"'), '"/tmp/a\\$\\[x\\]\\""')


if __name__ == '__main__': unittest.main()
