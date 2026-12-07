"""Offline adapter contract tests. Mocked authority is TEST_ONLY; no native proof."""
import copy,json,unittest
from unittest.mock import patch
import test_physical_continuation_sdc_v1 as fixture
import test_physical_continuation_sdc_v3 as normalized
import physical_continuation_replay_sdc_v3 as sdc

class ReplayRestoreTests(unittest.TestCase):
 def setUp(self):
  self.f=fixture.RestoreTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.root=self.f.root
  self.f.write('policy.json','{}');self.f.write('execution-policy.json','{}')
  self.f.plan['branches']['reference']['manifest']['activity']={'policy':sdc.ref(self.root/'policy.json')}
  self.f.plan['commonPolicy']['commandUnits']={'TEST_ONLY':'declaration'};self.f.save_plan()
  self.f.write('reservation.json',json.dumps({'plan':None}))
  self.f.write('lineage.json',json.dumps({'script':sdc.ref(self.root/'cts.tcl'),'reservation':sdc.ref(self.root/'reservation.json')}))
  self.proof={'branch':'reference','plan':sdc.ref(self.root/'plan.json'),'receipt':sdc.ref(self.root/'receipt.json'),
   'checkpoint':sdc.ref(self.root/'cts.odb'),'lineage':sdc.ref(self.root/'lineage.json')}
  self.original=self.f.plan['branches']['reference']['manifest']
  self.execution=copy.deepcopy(self.original);self.execution['activity']['policy']=sdc.ref(self.root/'execution-policy.json')
  self.rebind={'executionPolicy':self.execution['activity']['policy']}
  for obj,name,kwargs in [(sdc.provenance,'verify',{'return_value':self.proof}),
    (sdc.provenance,'validate_rebind',{}),(sdc.units,'validate_policy',{}),
    (sdc.snapshot,'execution_manifest',{'return_value':(self.execution,self.rebind)}),
    (sdc.activity,'hook',{'return_value':'# TEST_ONLY_ACTIVITY_HOOK'}),
    (sdc.tap_activity,'verify',{'return_value':{'count':0}})]:
   ctx=patch.object(obj,name,**kwargs);ctx.start();self.addCleanup(ctx.stop)
 def prepare(self):
  return sdc.prepare(self.proof['plan'],self.proof['receipt'],'reference',self.f.clocks,self.root/'out')
 def log(self):
  text=self.f.log()
  for tag in ('ACG_COMMON_BEFORE_RC','ACG_COMMON_AFTER_SOURCE','ACG_COMMON_FINAL'):
   text+=normalized.line(tag+'_UNITS',sdc.units.SCALES)+normalized.line(tag+'_ROUNDTRIP',[1.]*8)
  return text+normalized.line('ACG_COMMON_AFTER_SOURCE_RC',sdc.units.WIRE_RC)+normalized.line('ACG_COMMON_FINAL_RC',sdc.units.WIRE_RC)
 def test_positive_exact_inputs_units_and_delegated_readback(self):
  report=self.prepare();text=sdc.checked(report['script']).read_text()
  self.assertLess(text.index('set_cmd_units'),text.index('read_sdc'))
  self.assertEqual(sdc.checked(report['copies']['renderedSdc']).read_bytes(),(self.root/'base.sdc').read_bytes())
  out=sdc.verify(self.log(),report)
  self.assertEqual(out['clocks']['core_clk']['periodNs'],100)
  self.assertEqual(out['reservedTapScopeReadback'],{'count':0})
  self.assertFalse(out['eligibleForPpa'])
 def test_warmstart_verifier_version_is_explicit(self):
  self.assertEqual(sdc.provenance.__name__,'tap_replay_provenance_v5')
  self.assertEqual(sdc.SCHEMA,'acg.physical-continuation-replay-sdc.v3')
 def test_failed_authoritative_replay_cannot_be_prepared(self):
  with patch.object(sdc.provenance,'verify',side_effect=ValueError('failed replay')):
   with self.assertRaises(ValueError):self.prepare()
 def test_lineage_ref_substitution_even_with_valid_hash_rejected(self):
  report=self.prepare()
  for name in ('reservation','ctsScript','renderedSdc','setRC'):
   altered=copy.deepcopy(report);self.f.write('substitute','TEST_ONLY')
   altered['inputs'][name]=sdc.ref(self.root/'substitute')
   with self.subTest(name=name),self.assertRaisesRegex(ValueError,'authenticated replay lineage'):
    sdc.recheck(altered)
 def test_source_copy_and_helper_changes_fail_closed(self):
  report=self.prepare()
  changed=copy.deepcopy(report);changed['helperSources']=changed['helperSources'][:-1]
  with self.assertRaises(ValueError):sdc.recheck(changed)
  self.f.write('out/setRC.tcl','changed')
  with self.assertRaises(ValueError):sdc.recheck(report)
 def test_wrong_rc_clock_and_reserved_scope_rejected(self):
  report=self.prepare()
  for text in (self.log().replace('1205650.0','1205.65'),self.log().replace('\t100\t','\t99\t')):
   with self.assertRaises(ValueError):sdc.verify(text,report)
  with patch.object(sdc.tap_activity,'verify',side_effect=ValueError('reserved tap absent')):
   with self.assertRaises(ValueError):sdc.verify(self.log(),report)
 def test_original_recipe_and_policy_must_remain_exact(self):
  self.f.write('cts.tcl',self.f.script.replace('0.1 [all_inputs]','0.2 [all_inputs]'))
  lineage={'script':sdc.ref(self.root/'cts.tcl'),'reservation':sdc.ref(self.root/'reservation.json')}
  self.f.write('lineage.json',json.dumps(lineage));self.proof['lineage']=sdc.ref(self.root/'lineage.json')
  with self.assertRaisesRegex(ValueError,'recipe differs'):self.prepare()
 def test_fresh_stage_rechecks_unit_and_rc_state(self):
  report=self.prepare();self.f.write('action.tcl','# TEST_ONLY')
  stage=sdc.stage_script(report,sdc.ref(self.root/'action.tcl'),self.root/'stage.tcl')
  final=normalized.line('ACG_STAGE_FINAL_UNITS',sdc.units.SCALES)+normalized.line('ACG_STAGE_FINAL_ROUNDTRIP',[1.]*8)+normalized.line('ACG_STAGE_FINAL_RC',sdc.units.WIRE_RC)
  self.assertIn('stageFinal',sdc.verify_stage(self.log()+final,stage))
  with self.assertRaises(ValueError):sdc.verify_stage(self.log()+final.replace('1205650.0','1205.65'),stage)

if __name__=='__main__':unittest.main()
