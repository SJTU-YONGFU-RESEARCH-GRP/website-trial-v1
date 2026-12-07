import unittest
from pathlib import Path
from unittest.mock import patch
import json,tempfile
import repaired_cts_recovery_runner_v1 as runner

class RecoveryLineageTests(unittest.TestCase):
 def test_identical_render_and_reservation(self):
  runner.check_rendered({'tap':'a'},{'tap':'a'},'source /tmp/new/treatment/a','source /actual/treatment/a',Path('/tmp/new/treatment'),Path('/actual/treatment'))
 def test_changed_reservation_rejected(self):
  with self.assertRaises(ValueError):runner.check_rendered({'tap':'b'},{'tap':'a'},'x','x','/tmp','/actual')
 def test_changed_script_rejected(self):
  with self.assertRaises(ValueError):runner.check_rendered({'tap':'a'},{'tap':'a'},'source /tmp/a','source /actual/b','/tmp','/actual')
 def test_changed_scoped_report_or_cap_inventory_rejected(self):
  base={'scopedReport':{'path':'/scratch/x'},'inputCapInventory':{'A':1}}
  good={'scopedReport':{'path':'/actual/x'},'inputCapInventory':{'A':1}}
  runner.check_regenerated_metadata(base,good,'/scratch','/actual')
  for bad in ({'scopedReport':{'path':'/actual/y'},'inputCapInventory':{'A':1}},
              {'scopedReport':{'path':'/actual/x'},'inputCapInventory':{'A':2}}):
   with self.assertRaises(ValueError):runner.check_regenerated_metadata(base,bad,'/scratch','/actual')
 def test_unbound_request_rejected_before_proof(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'request.json';p.write_text(json.dumps({'schemaVersion':'forged'}))
   with patch.object(runner,'checked',return_value=p),patch.object(runner.evidence,'verify') as verify:
    with self.assertRaises(ValueError):runner.check({'path':str(p),'sha256':'bad'})
    verify.assert_not_called()
 def test_invalid_wall_budget_is_rejected(self):
  for x in (True,float('inf'),float('nan'),-1,1501):self.assertFalse(runner.old.valid_elapsed(x,1500))
if __name__=='__main__':unittest.main()
