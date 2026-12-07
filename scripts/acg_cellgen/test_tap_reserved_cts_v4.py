import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import tap_reserved_cts_v4 as r
class TestReplay(unittest.TestCase):
 def setUp(self):
  self.d=tempfile.TemporaryDirectory();self.addCleanup(self.d.cleanup)
  self.p=Path(self.d.name)/'lib';self.p.write_text('actual bytes')
  self.spec={'logic':{'sizeUm':[1,2],'pins':['A','Y']}}
  self.plan={'branches':{'reference':{'library':{},'lefs':[],'allowedMasters':['logic'],'manifest':{}}}}
  self.load='actual load order\n';self.old=r.cts.inventory_tcl(self.spec)
  self.text=self.load+'units\nORIGINAL_HOOK\n'+self.old+'CTS\n'+self.old+'exit\n'
  self.res={'dbu':1000,'actualTapMaster':{'name':'tap','width':460,'height':2720,'pg':{'P':'VDD','G':'VSS'}},'plan':{'insertions':[{'name':'acg_reserved_tap_0','master':'tap','bbox':[0,0,460,2720],'pg':{'P':'VDD','G':'VSS'}}]}}
 def render(self,text,res):
  with patch.object(r.cts.scoped,'hook',return_value='ORIGINAL_HOOK\n'),patch.object(r.activity,'hook',return_value='GUARDED_ACTIVITY\n'),patch.object(r,'reference',return_value={'path':'/unused','sha256':'a'*64}),patch.object(r.snapshot,'execution_manifest',return_value=({},{})),patch.object(r.cts,'render',return_value=(text,{},{})),patch.object(r.cts,'load_inputs_tcl',return_value=self.load),patch.object(r.cts,'native_inventory',return_value={k:dict(v) for k,v in self.spec.items()}),patch.object(r,'checked',return_value=self.p):
   return r.replay_cts_text(self.plan,'reference',Path(self.d.name),res)[0]
 def test_adds_only_physical_tap_guard_and_no_exit(self):
  text=self.render(self.text,self.res)
  self.assertNotIn(self.load,text);self.assertFalse(text.endswith('exit\n'))
  self.assertEqual(text.count('reserved tap geometry changed'),2)
  self.assertEqual(text.count('dict set acg_allowed {tap} [list 0.46 2.72]'),2)
  self.assertIn('CTS\n',text);self.assertEqual(text.count('dict set acg_allowed {logic}'),2)
 def test_builtin_has_no_fake_external_master(self):
  text=self.render(self.text,{'plan':None})
  self.assertEqual(text,'units\nGUARDED_ACTIVITY\n'+self.old+'CTS\n'+self.old)
 def test_source_preimages_fail_closed(self):
  for text in (self.text.replace('ORIGINAL_HOOK\n',''),self.text.replace(self.load,'wrong read\n'),self.text.replace(self.old,'',1),self.text[:-5]):
   with self.assertRaises(ValueError):self.render(text,self.res)
 def test_exact_tap_not_master_only_allowlist(self):
  text=r.tap_guard_tcl(self.res['plan'])
  for needle in ('acg_reserved_tap_0','[0 0 460 2720]','isFixed','VDD','VSS'):
   if needle.startswith('['):needle='{0 0 460 2720}'
   self.assertIn(needle,text)
 def test_all_native_eval_calls_checked_before_reopen(self):
  import inspect,ast
  text=inspect.getsource(r.native)
  self.assertNotIn('evalTclString',text)
  tree=ast.parse(text)
  calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name) and n.func.value.id=='tcl' and n.func.attr=='evaluate']
  self.assertEqual(len(calls),5)
  self.assertLess(text.index("missing completed CTS output"),text.index('odb.read_db'))
class WarmStartTests(unittest.TestCase):
 def test_full_gpl_same_controls_without_forced_center_or_skip(self):
  commands=r.placement_commands(.767000017166)
  self.assertEqual(commands[0],'global_placement -density 0.767000017166 -pad_left 0 -pad_right 0 -random_seed 0')
  self.assertFalse(any(x in commands[0] for x in ('force_center','skip_','incremental')))
  self.assertIn('516 272',commands[2]);self.assertEqual(commands[3],'check_placement -verbose')
 def test_invalid_density_rejected(self):
  for x in (True,0,1,float('nan'),float('inf'),None):
   with self.assertRaises(ValueError):r.placement_commands(x)
 def test_seed_keeps_actual_coordinates_and_status(self):
  from unittest.mock import Mock
  movable=Mock();movable.isFixed.return_value=False;movable.isPlaced.return_value=True
  movable.getName.return_value='signal';movable.getMaster.return_value.getName.return_value='INV'
  movable.getLocation.return_value=(123,456);movable.getOrient.return_value='R0';movable.getPlacementStatus.return_value='PLACED'
  tap=Mock();tap.isFixed.return_value=True
  block=Mock();block.getInsts.return_value=[tap,movable]
  result=r.warmstart_inventory(block)
  self.assertEqual(result['count'],1);self.assertTrue(result['coordinatesAndStatusPreserved'])
  self.assertEqual(result['originalPlacedSeedDigest'],r.taps.digest([dict(name='signal',master='INV',location=[123,456],orientation='R0',status='PLACED')]))
  movable.setPlacementStatus.assert_not_called();movable.setLocation.assert_not_called();tap.isPlaced.assert_not_called()
  movable.isPlaced.return_value=False
  with self.assertRaises(ValueError):r.warmstart_inventory(block)
 def test_native_source_preserves_seeds_and_uses_full_gpl(self):
  import inspect
  text=inspect.getsource(r.native)
  self.assertNotIn('setPlacementStatus',text)
  self.assertIn('seed_inventory=warmstart_inventory(block)',text)
  self.assertIn('commands=placement_commands(density)',text)
  self.assertLess(text.index('warmstart_inventory'),text.index('for command in commands'))

if __name__=='__main__':unittest.main()
