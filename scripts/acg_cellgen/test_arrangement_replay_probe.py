import copy, importlib.util, json, os, unittest
from pathlib import Path
here=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('arrangement_probe',here/'arrangement_replay_probe.py');mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
fixture=Path(os.environ.get('ACG_ARRANGEMENT_BASE','/home/duhaochen/AI-Core-Workshop/evidence/acg-tx-arrangement-groundwork/base-placement.json'))
class ArrangementProbeTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  if not fixture.is_file():raise unittest.SkipTest('actual parser export unavailable')
  cls.base=json.loads(fixture.read_text())
 def test_distinct_order_and_same_source_devices(self):
  a=mod.build(self.base,'AABB');b=mod.build(self.base,'ABAB')
  self.assertNotEqual(a['placement_hash'],b['placement_hash']);self.assertEqual(a['source_identity_v2'],b['source_identity_v2'])
  for v,seq in ((a,'AAAABBBB'),(b,'AABBAABB')):
   row=v['grid']['rows'][0];self.assertEqual(''.join(x['gate'] for x in row['pmos']),seq)
   self.assertEqual(len(row['nmos']),8);self.assertEqual(sum(x['name']=='dummy' for x in row['nmos']),4)
   self.assertTrue(all(a['right']==b['left'] for a,b in zip(row['pmos'],row['pmos'][1:])))
 def test_mutated_base_and_source_models_fail(self):
  b=copy.deepcopy(self.base);b['grid']['rows'][0]['pmos'][0]['width']+=1
  with self.assertRaisesRegex(ValueError,'hash mismatch'):mod.build(b,'AABB')
  b=copy.deepcopy(self.base);i=json.loads(b['source_identity_v2']);d=json.loads(i['devices'][0]);d['model_token']='unknown';i['devices'][0]=json.dumps(d);b['source_identity_v2']=json.dumps(i)
  with self.assertRaisesRegex(ValueError,'model/body/geometry'):mod.build(b,'AABB')
 def test_changed_width_or_device_gate_rejected_even_with_rehashed_grid(self):
  b=copy.deepcopy(self.base);f=next(x for x in b['grid']['rows'][0]['pmos'] if x['name']!='dummy');f['width']+=1;b['placement_hash']=mod.grid_hash(b['grid'])
  with self.assertRaisesRegex(ValueError,'width mismatch'):mod.build(b,'AABB')
  b=copy.deepcopy(self.base);f=next(x for x in b['grid']['rows'][0]['nmos'] if x['name']!='dummy');f['gate']='B' if f['gate']=='A' else 'A';b['placement_hash']=mod.grid_hash(b['grid'])
  with self.assertRaisesRegex(ValueError,'finger differs'):mod.build(b,'AABB')
if __name__=='__main__':unittest.main()
