import json,subprocess,tempfile,unittest
from pathlib import Path

class AccessGeometryRegressions(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.temp=tempfile.TemporaryDirectory();root=Path(cls.temp.name);script=root/'probe.py';result=root/'result.json'
  script.write_text("""import pya,json
from pathlib import Path
U=4
r=lambda x1,y1,x2,y2:pya.Region(pya.Box(*(round(n*U) for n in (x1,y1,x2,y2))))
pin=r(0,4935,800,5265);old_tail=r(300,4735,630,5065);middle=r(-100,4270,900,4570)
old_blocked=not ((pin+old_tail).sized(300*U)&middle).is_empty()
compact_clear=(pin.sized(300*U)&middle).is_empty()
tracks=[r(0,y-150,2000,y+150) for y in (3550,4150,4750,5350)]
four_legal=all(p.bbox().bottom>=3400*U and p.bbox().top<=5500*U for p in tracks) and all((tracks[i].sized(300*U)&tracks[j]).is_empty() for i in range(4) for j in range(i+1,4))
edge_via=r(0,5350-165,330,5350+165);inner_via=r(0,5330-165,330,5330+165)
via_edge_rejected=edge_via.bbox().top>5500*U and inner_via.bbox().top<=5500*U
pad=r(200,4940,580,5260);merged=(pin+pad).merged();merged_area=next(merged.each()).area()/U**2
Path(RESULT).write_text(json.dumps({'oldBlocked':old_blocked,'compactClear':compact_clear,'fourLegal':four_legal,'edgeViaRejected':via_edge_rejected,'padArea':pad.area()/U**2,'mergedArea':merged_area}))
""".replace('RESULT',repr(str(result))))
  subprocess.run(['/usr/bin/klayout','-b','-r',str(script)],capture_output=True,text=True,check=True,timeout=20);cls.e=json.loads(result.read_text())
 @classmethod
 def tearDownClass(cls):cls.temp.cleanup()
 def test_old_transition_blocks_middle_track(self):self.assertTrue(self.e['oldBlocked'])
 def test_compact_island_restores_middle_track(self):self.assertTrue(self.e['compactClear'])
 def test_four_explicit_m4_tracks_fit(self):self.assertTrue(self.e['fourLegal'])
 def test_edge_via_must_be_inset(self):self.assertTrue(self.e['edgeViaRejected'])
 def test_minarea_merges_existing_same_net_pin(self):self.assertLess(self.e['padArea'],240000);self.assertGreaterEqual(self.e['mergedArea'],240000)
if __name__=='__main__':unittest.main()
