import sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts/acg_cellgen'))
import repaired_cts_lineage_v1 as m
import repaired_cts_prepare_v1 as prep
import repaired_cts_runner_v1 as runner
import repaired_cts_domain_v1 as domain

class Tests(unittest.TestCase):
 def test_request_without_successful_receipt_is_rejected(self):
  with patch.object(m,'read',side_effect=[{}, {'status':'FAILED'}]), patch.object(m.repair,'recheck',return_value={}):
   with self.assertRaisesRegex(ValueError,'completed paired'): m.verify({'path':'request'}, {'path':'receipt'})
 def test_missing_branch_is_rejected(self):
  receipt={'status':'PAIRED_SCOPED_STRUCTURAL_REPAIR','request':{'path':'r'},'inputsUnchanged':True,'eligibleForFlow':False,'eligibleForPpa':False,'branches':{'reference':{}}}
  with patch.object(m,'read',side_effect=[{},receipt]),patch.object(m.repair,'recheck',return_value={}):
   with self.assertRaisesRegex(ValueError,'completed paired'): m.verify({'path':'r'}, {'path':'receipt'})
 def test_branch_must_be_explicit(self):
  with self.assertRaisesRegex(ValueError,'invalid branch'): prep.prepare({}, {}, 'other', '/unused')
 def test_canonical_comparison_preserves_changed_values(self):
  self.assertEqual(m.canonical({'a':(1,2)}),{'a':[1,2]})
  self.assertNotEqual(m.canonical({'a':(1,3)}),{'a':[1,2]})
 def test_fixed_tap_geometry_change_is_rejected(self):
  old={'instances':{'tap':{'master':'TAP','fixed':True,'pg':{'VDD':'VDD'},'bbox':[0,0,1,1]}},'terminals':{}}
  changed={'instances':{'tap':{'master':'TAP','fixed':True,'pg':{'VDD':'VDD'},'bbox':[0,0,2,1]}},'terminals':{}}
  with self.assertRaisesRegex(ValueError,'fixed'): m.repair.placement_identity(old,changed)
 def test_post_repair_signal_net_change_is_rejected(self):
  before={'instances':{},'terminals':{'x':'old'}}
  after={'instances':{},'terminals':{'x':'new'}}
  with self.assertRaisesRegex(ValueError,'signal'): m.repair.placement_identity(before,after)
 def test_cts_receipt_failed_cannot_feed_domain(self):
  from tempfile import TemporaryDirectory
  import json
  with TemporaryDirectory() as d:
   p=Path(d)/'receipt.json';p.write_text(json.dumps({'status':'FAILED'}))
   with patch.object(runner,'check',return_value=({},{})),patch.object(runner,'checked',return_value=p):
    with self.assertRaisesRegex(ValueError,'completed paired fresh CTS'): runner.verify({}, {})
 def test_wrong_lease_cannot_execute(self):
  from tempfile import TemporaryDirectory
  import json
  with TemporaryDirectory() as d:
   p=Path(d)/'lease.json';p.write_text(json.dumps({'cpu':7}))
   with patch.object(runner,'checked',return_value=p):
    with self.assertRaisesRegex(ValueError,'lease'): runner.verify_lease({'sha256':'test'}, {}, d)
 def test_cts_reset_replaces_only_exact_command(self):
  original='prefix\n'+prep.reset.OLD+'suffix\n'
  optimized=prep.reset.optimize_hook(original)
  self.assertEqual(optimized,'prefix\n'+prep.reset.NEW+'suffix\n')
  with self.assertRaises(ValueError): prep.reset.optimize_hook('prefix\n')
  with self.assertRaises(ValueError): prep.reset.optimize_hook(original+prep.reset.OLD)
 def test_domain_rejects_failed_cts_before_output(self):
  from tempfile import TemporaryDirectory
  with TemporaryDirectory() as d:
   target=Path(d)/'domain'
   with patch.object(domain.runner,'verify',side_effect=ValueError('failed CTS')):
    with self.assertRaisesRegex(ValueError,'failed CTS'): domain.run({}, {}, target)
   self.assertFalse(target.exists())
 def test_failed_repair_does_not_create_preparation(self):
  with patch.object(prep.lineage,'verify',side_effect=ValueError('not complete')):
   with self.assertRaisesRegex(ValueError,'not complete'): prep.prepare({}, {}, 'reference', '/unused')

if __name__=='__main__': unittest.main()

class RecoveredTests(unittest.TestCase):
 def test_recovery_alone_never_becomes_paired_repair(self):
  import repaired_cts_recovered_lineage_v1 as recovered
  req={'recoveryPlan':{},'recoveryReceipt':{},'recoveredResult':{}}
  with patch.object(recovered,'read',side_effect=[req,{}, {'status':'STRUCTURAL_INSERTION_RECOVERED'}]), patch.object(recovered.repair,'recheck',return_value={}), patch.object(recovered.recovery,'verify',return_value={}):
   with self.assertRaisesRegex(ValueError,'completed paired'): recovered.verify({'path':'req'},{'path':'receipt'})
 def test_failed_or_wrong_activity_pair_rejected(self):
  import repaired_cts_recovered_lineage_v1 as recovered
  req={'recoveryPlan':{},'recoveryReceipt':{},'recoveredResult':{}}
  for receipt in ({'status':'FAILED'}, {'schemaVersion':recovered.repair.SCHEMA,'status':'PAIRED_SCOPED_STRUCTURAL_REPAIR_RECOVERED','activity':'PASS'}):
   with self.subTest(receipt=receipt),patch.object(recovered,'read',side_effect=[req,{},receipt]),patch.object(recovered.repair,'recheck',return_value={}),patch.object(recovered.recovery,'verify',return_value={}):
    with self.assertRaisesRegex(ValueError,'completed paired'): recovered.verify({'path':'req'},{'path':'receipt'})
 def test_all_new_cts_consumers_use_recovered_verifier(self):
  import repaired_cts_recovered_lineage_v1 as recovered
  import repaired_cts_native_v1 as native
  self.assertIs(prep.lineage,recovered)
  self.assertIs(native.lineage,recovered)
  self.assertIs(runner.lineage,recovered)
