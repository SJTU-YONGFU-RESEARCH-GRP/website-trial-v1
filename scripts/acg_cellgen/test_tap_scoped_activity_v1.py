import unittest,subprocess,copy
from unittest.mock import patch
import tap_scoped_activity_v1 as activity
class TestActivity(unittest.TestCase):
 def setUp(self):
  self.report=dict(catalog={'logic':'combinational'},masters={},policyDigest='test')
  self.res=dict(actualTapMaster={'name':'tap','pg':{'P':'VDD','G':'VSS'}},plan={'insertions':[dict(name='acg_reserved_tap_0',master='tap',pg={'P':'VDD','G':'VSS'},bbox=[0,0,1,1])]})
 def discovery(self,res=None):
  with patch.object(activity.replay,'tap_guard_tcl',return_value='# exact guard tested separately\n'):
   text=activity.hook(self.report,res or self.res)
  return text[:text.index('set acg_masters {}')]
 def run_tcl(self,cells='acg_reserved_tap_0 logic',kind='CORE_WELLTAP',pin='POWER',fixed='1'):
  prefix='namespace eval ord {}\nproc ord::get_db_block {} {return block}\nproc block {method name} {return inst}\nproc get_cells {args} {return $::cells}\nproc get_property {cell prop} {\n if {$prop eq "full_name"} {return $cell}\n if {$cell eq "logic"} {return logic}\n return tap\n}\nproc inst {method args} {\n switch $method {isFixed {return $::fixed} getMaster {return master} getITerms {return pin}}\n}\nproc master {method} {return $::kind}\nproc pin {method} {return $::pin}\n'
  config='set cells {%s};set kind {%s};set pin {%s};set fixed %s\n'%(cells,kind,pin,fixed)
  result=subprocess.run(['tclsh'],input=prefix+config+'set code [catch {\n'+self.discovery()+'\n} message];puts "$code:$message"\n',text=True,capture_output=True,check=True)
  return result.stdout
 def test_exact_pg_tap_and_known_signal_master_pass(self):
  self.assertIn('ACG_RESERVED_TAP_SCOPE_EXCLUSIONS 1',self.run_tcl())
  self.assertTrue(self.run_tcl().rstrip().endswith('0:'))
 def test_unreserved_same_master_still_rejected(self):
  self.assertIn('actual master absent',self.run_tcl('acg_reserved_tap_0 impostor'))
 def test_tap_type_signal_pin_and_fixed_guards(self):
  self.assertIn('identity/type differs',self.run_tcl(kind='CORE'))
  self.assertIn('has signal pin',self.run_tcl(pin='SIGNAL'))
  self.assertIn('identity/type differs',self.run_tcl(fixed='0'))
 def test_missing_and_duplicate_actual_taps_fail(self):
  self.assertIn('discovery incomplete',self.run_tcl('logic'))
  self.assertIn('duplicate reserved',self.run_tcl('acg_reserved_tap_0 acg_reserved_tap_0'))
 def test_ledger_and_guard_integrity(self):
  bad=copy.deepcopy(self.res);bad['plan']['insertions'][0]['master']='other'
  with self.assertRaises(ValueError):self.discovery(bad)
  text=activity.hook(self.report,self.res)
  for needle in ('reserved tap geometry changed','reserved tap PG differs','reserved scope tap has signal pin'):
   self.assertIn(needle,text)
  self.assertNotIn('isPhysicalOnly',text)
 def test_builtin_unchanged_and_readback_fail_closed(self):
  self.assertEqual(activity.hook(self.report,{'plan':None}),activity.scoped.hook(self.report))
  self.assertEqual(activity.verify('ACG_RESERVED_TAP_SCOPE_EXCLUSIONS 1',self.res)['count'],1)
  for text in ('','ACG_RESERVED_TAP_SCOPE_EXCLUSIONS 2','ACG_RESERVED_TAP_SCOPE_EXCLUSIONS 1\nACG_RESERVED_TAP_SCOPE_EXCLUSIONS 1'):
   with self.assertRaises(ValueError):activity.verify(text,self.res)
if __name__=='__main__':unittest.main()
