"""Independent KLayout polygon regressions for the same-net cleanup policy."""
import json,subprocess,tempfile,unittest
from pathlib import Path

class NotchCleanupRegressions(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.temp=tempfile.TemporaryDirectory();root=Path(cls.temp.name);result=root/'result.json';script=root/'probe.py'
  script.write_text("""import pya,json
from pathlib import Path
U=4
r=lambda x1,y1,x2,y2:pya.Region(pya.Box(*(round(n*U) for n in (x1,y1,x2,y2))))
# Union has a narrow internal 5nm notch, independently expected to become one rectangle.
original=r(0,0,1000,300)+r(0,305,1000,600)+r(0,0,300,600)
filled=original.sized(150*U).sized(-150*U).merged();expected=r(0,0,1000,600)
foreign=r(1100,0,1400,600);legal_foreign=r(1300,0,1600,600)
near_crossnet=r(0,0,1000,300);othernet=r(0,305,1000,605)
Path(RESULT).write_text(json.dumps({'noRemoval':(original-filled).is_empty(),'exactRectangle':(filled-expected).is_empty() and (expected-filled).is_empty(),'patchArea':(filled-original).area()/U**2,'foreignBlocked':not (filled.sized(300*U)&foreign).is_empty(),'legalSpacing':(filled.sized(300*U)&legal_foreign).is_empty(),'crossNetRejected':not (near_crossnet.sized(300*U)&othernet).is_empty()}))
""".replace('RESULT',repr(str(result))))
  subprocess.run(['/usr/bin/klayout','-b','-r',str(script)],capture_output=True,text=True,check=True,timeout=20);cls.e=json.loads(result.read_text())
 @classmethod
 def tearDownClass(cls):cls.temp.cleanup()
 def test_same_net_notch_fills_to_independent_rectangle(self):self.assertTrue(self.e['exactRectangle']);self.assertEqual(self.e['patchArea'],3500)
 def test_original_geometry_is_never_removed(self):self.assertTrue(self.e['noRemoval'])
 def test_foreign_300nm_keepout_blocks_fill(self):self.assertTrue(self.e['foreignBlocked']);self.assertTrue(self.e['legalSpacing'])
 def test_close_cross_net_geometry_is_rejected_not_merged(self):self.assertTrue(self.e['crossNetRejected'])
if __name__=='__main__':unittest.main()
