import copy,json,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts/acg_cellgen'))
import repaired_area_placement_v2 as p
BASE=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tap-reservation-preparation-v1/actual-plan-v5/common-prects-data-repair-preparation-v1/actual-drive-model-v5/timing-model-v4/prospective-500ps-insertion-v4/repaired-area-floorplan-executable-v1/actual-preparation-v4/actual')
class TapInventoryTest(unittest.TestCase):
 def setUp(self):
  result=json.loads((BASE/'reference/result.json').read_text());self.res=json.loads(Path(result['reservation']['path']).read_text())
  i=self.res['plan']['insertions'][0];self.name=i['master'];self.master={'name':self.name,'width':460,'height':2720,'pg':i['pg']}
 def test_actual_external_reservation(self):
  self.assertEqual(p.tap_inventory_spec(self.res,self.master,1000,self.name),{'sizeUm':[0.46,2.72],'pins':['VGND','VPWR']})
 def test_bad_master_or_pin_or_size_rejected(self):
  for change in ({'name':'wrong'},{'width':461},{'pg':{'VPWR':'VDD'}}):
   m=dict(self.master,**change)
   with self.assertRaises(ValueError):p.tap_inventory_spec(self.res,m,1000,self.name)
 def test_changed_insertion_rejected(self):
  r=copy.deepcopy(self.res);r['plan']['insertions'][-1]['master']='wrong'
  with self.assertRaises(ValueError):p.tap_inventory_spec(r,self.master,1000,self.name)
 def test_actual_builtin_plan_null(self):
  result=json.loads((BASE/'treatment/result.json').read_text());r=json.loads(Path(result['reservation']['path']).read_text());self.assertIsNone(r['plan'])
  with self.assertRaises(ValueError):p.tap_inventory_spec(r,self.master,1000,self.name)
if __name__=='__main__':unittest.main()
