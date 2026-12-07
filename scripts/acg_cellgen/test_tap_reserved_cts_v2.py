import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import tap_reserved_cts_v2 as r
class TestReplay(unittest.TestCase):
 def setUp(self):
  self.d=tempfile.TemporaryDirectory();self.addCleanup(self.d.cleanup)
  self.p=Path(self.d.name)/'lib';self.p.write_text('actual bytes')
  self.spec={'logic':{'sizeUm':[1,2],'pins':['A','Y']}}
  self.plan={'branches':{'reference':{'library':{},'lefs':[],'allowedMasters':['logic'],'manifest':{}}}}
  self.load='actual load order\n';self.old=r.cts.inventory_tcl(self.spec)
  self.text=self.load+'units\n'+self.old+'CTS\n'+self.old+'exit\n'
  self.res={'dbu':1000,'actualTapMaster':{'name':'tap','width':460,'height':2720,'pg':{'P':'VDD','G':'VSS'}},'plan':{'insertions':[{'name':'reserved','master':'tap','bbox':[0,0,460,2720],'pg':{'P':'VDD','G':'VSS'}}]}}
 def render(self,text,res):
  with patch.object(r.snapshot,'execution_manifest',return_value=({},{})),patch.object(r.cts,'render',return_value=(text,{},{})),patch.object(r.cts,'load_inputs_tcl',return_value=self.load),patch.object(r.cts,'native_inventory',return_value={k:dict(v) for k,v in self.spec.items()}),patch.object(r,'checked',return_value=self.p):
   return r.replay_cts_text(self.plan,'reference',Path(self.d.name),res)[0]
 def test_adds_only_physical_tap_guard_and_no_exit(self):
  text=self.render(self.text,self.res)
  self.assertNotIn(self.load,text);self.assertFalse(text.endswith('exit\n'))
  self.assertEqual(text.count('reserved tap geometry changed'),2)
  self.assertEqual(text.count('dict set acg_allowed {tap} [list 0.46 2.72]'),2)
  self.assertIn('CTS\n',text);self.assertEqual(text.count('dict set acg_allowed {logic}'),2)
 def test_builtin_has_no_fake_external_master(self):
  text=self.render(self.text,{'plan':None})
  self.assertEqual(text,'units\n'+self.old+'CTS\n'+self.old)
 def test_source_preimages_fail_closed(self):
  for text in (self.text.replace(self.load,'wrong read\n'),self.text.replace(self.old,'',1),self.text[:-5]):
   with self.assertRaises(ValueError):self.render(text,self.res)
 def test_exact_tap_not_master_only_allowlist(self):
  text=r.tap_guard_tcl(self.res['plan'])
  for needle in ('reserved','[0 0 460 2720]','isFixed','VDD','VSS'):
   if needle.startswith('['):needle='{0 0 460 2720}'
   self.assertIn(needle,text)
if __name__=='__main__':unittest.main()
