"""No-native regressions for common command-unit CTS integration."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import common_eda_units_v1 as u
import cts_checkpoint_v2 as c
from test_common_eda_units_v1 import native

class Ordering(unittest.TestCase):
    def test_actual_retained_inputs_normalize_before_scientific_commands(self):
        # Render real retained input closure, no native design load.
        root=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/revision-6')
        plan=json.loads((root/'plan.json').read_text())
        for branch in ('reference','treatment'):
            with self.subTest(branch=branch),patch.object(u,'validate_policy'):
                t,_,_=c.render(plan,branch,'/unused/output')
                self.assertLess(t.index('read_liberty '),t.index('set_cmd_units '))
                for command in ('configure_cts_characterization','read_sdc ','source '+c.quote(plan['setRC']['path'])):
                    self.assertLess(t.index('ACG_COMMON_BEFORE_RC_UNITS'),t.index(command))
                self.assertLess(t.index('ACG_COMMON_AFTER_SOURCE_UNITS'),t.index('clock_tree_synthesis '))
                self.assertLess(t.index('ACG_COMMON_AFTER_SOURCE_RC'),t.index('clock_tree_synthesis '))
                self.assertLess(t.index('ACG_COMMON_FINAL_RC'),t.index('write_db '))
                self.assertEqual([x for x in t.splitlines() if x.startswith('set_cmd_units ')], [
                    'set_cmd_units -time ns -capacitance pF -resistance kohm -distance um -voltage V -current mA',
                    'set_cmd_units -time ns -capacitance pF'])
                self.assertIn('acg_common_assert_close',t)

class Revalidation(unittest.TestCase):
    def execute(self,mode):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);plan=root/'plan';lease=root/'lease';lease.write_text('{}')
            plan.write_text(json.dumps(dict(schemaVersion='acg.checkpoint-cts-diagnostic.v1',publishPpa=False,
                                           branchTimeoutSeconds=600,openroad={'path':'unused'},
                                           commonPolicy={'commandUnits':{'units':u.DECLARATION}})))
            changed=[False]
            def check(ref):
                if changed[0] and ref['path']==str(plan):raise ValueError('input changed')
                return Path(ref['path'])
            def run(argv,log,timeout,process):
                work=Path(log).parent
                text=('ACG_COMMON_SMOKE_UNITS '+' '.join(map(str,u.SCALES))+'\n'+
                      'ACG_COMMON_SMOKE_ROUNDTRIP '+' '.join(['1']*8)) if work.name=='smoke' else native()
                if mode=='bad-units' and work.name!='smoke':text=text.replace('1205650.0','1205.65')
                Path(log).write_text(text+'\nACG_CTS_DIAGNOSTIC_COMPLETE')
                for name in ('pins.tsv','4_cts.odb','4_cts.def','4_cts.v'):(work/name).write_text('retained')
                process.update(groupAbsent=True,exitCode=0)
                if mode=='changed-input' and work.name!='smoke':changed[0]=True
            with patch.object(c,'checked',side_effect=check),patch.object(u,'validate_policy'),\
                 patch.object(c,'render_smoke',return_value=''),patch.object(c,'render',return_value=('',{},{})),\
                 patch.object(c,'run_native',side_effect=run),patch.object(c,'validate_smoke',return_value={}),\
                 patch.object(c.scoped,'readback',return_value={}):
                if mode=='bad-units':
                    with self.assertRaisesRegex(ValueError,'physical RC'):c.execute({'path':str(plan)}, {'path':str(lease)},root/'out')
                else:c.execute({'path':str(plan)}, {'path':str(lease)},root/'out')
            return json.loads((root/'out/receipt.json').read_text())
    def test_consistent_readback_retains_physical_units_not_qualification(self):
        result=self.execute('good')
        self.assertEqual(result['status'],'STRUCTURAL_CTS_ONLY')
        self.assertTrue(result['inputsUnchanged'])
        self.assertFalse(result['eligibleForFlow']);self.assertFalse(result['eligibleForPpa'])
        for entry in result['branches'].values():self.assertEqual(entry['commandUnitsReadback']['wireRcSi'],list(u.WIRE_RC))
    def test_bad_units_fail_before_success(self):
        result=self.execute('bad-units')
        self.assertEqual(result['status'],'FAILED')
        self.assertEqual(set(result['branches']),{'reference'})
    def test_final_hash_failure_overrides_success(self):
        result=self.execute('changed-input')
        self.assertEqual(result['status'],'FAILED');self.assertFalse(result['inputsUnchanged'])
        self.assertTrue(all(b['status']=='FAILED_INPUT_REVALIDATION' for b in result['branches'].values()))

if __name__=='__main__':unittest.main()
