"""Test-only mutations and synthetic AP records; never native integration evidence."""
import copy,json,tempfile,unittest
from pathlib import Path
import router_access_policy_v2 as v
FIXTURE = Path(__file__).resolve().parents[2] / "test/fixtures/acg-native-window-policy/recorded.json"

class Tests(unittest.TestCase):
 def setUp(self):
  fixture = json.loads(FIXTURE.read_text())
  self.native = fixture['nativeSelection']
  self.geom = fixture['masterGeometry']
  self.proof = {'records': fixture['recordedPins']}
  self.config = fixture['testOnlyConfig']
  # Synthetic hash bindings exercise the DTO; no external GDS/runtime is read.
  self.policy = {'schemaVersion': v.SCHEMA, 'count': 1, 'phase': 0,
      'globalGridNm': dict(v.GRID), 'gdsSha256': 'a'*64, 'profileSha256': 'b'*64,
      'vectorSha256': 'c'*64, 'masterGeometrySha256': v.canonical_hash(self.geom),
      'signalPins': ['A','Y'], 'unannotatedLefSha256': 'd'*64,
      'nativeAccessSha256': v.canonical_hash(self.native),
      'selectionMode': 'exact-native-centers', 'geometryProfile': v.GEOMETRY_PROFILE}
  self.vector = {'schemaVersion': 'acg.router-access-vector.v2', 'count': 1, 'phase': 0,
      'globalGridNm': dict(v.GRID), 'nativeAccessSha256': self.policy['nativeAccessSha256'],
      'instances': {'inv': {'orientation': 'R0', 'bboxLocationNm': [4600,3400]}}}
  self.profile = {'files': [{'source': 'config.json', 'snapshot': 'test-only-config'}]}
  self.inputs = type('Inputs', (), {'json': lambda _, path: self.config})()
 def valid(self):return v.validate_native_selection(self.native,self.policy,self.vector,self.geom,self.profile,self.inputs)
 def test_recorded_fixture_binding_and_exact_center(self):
  ws=self.valid();a=next(r for r in self.proof['records'] if r['pin']=='A');chosen,eligible,matches=v.choose_native(a['actual'],self.policy,ws['A'],self.geom,[4600,3400],'R0');self.assertEqual(chosen[0]['globalNm'],[10350,4930]);self.assertIn([9890,4930],[r['globalNm'] for r in eligible]);self.assertEqual(matches[0]['nativeGlobalM1WindowNm'],[10190,4800,10510,5060])
 def test_old_full_pin_fallback_rejected(self):
  a=next(r for r in self.proof['records'] if r['pin']=='A');old=[r for r in a['actual'] if r['globalNm']==[9890,4930]]
  with self.assertRaisesRegex(v.PolicyError,'selected native center missing'):v.choose_native(old,self.policy,self.valid()['A'],self.geom,[4600,3400],'R0')
 def test_wrong_pin_metal_is_not_coverage(self):
  a,y=self.native['windows'];self.native['windows']=[dict(y,net='A'),dict(a,net='Y')]
  with self.assertRaisesRegex(v.PolicyError,'same-pin M1'):self.valid()
 def test_bbox_cannot_cover_hole(self):self.assertFalse(v.rectangle_covered([0,0,10,10],[[0,0,4,10],[6,0,10,10]]));self.assertTrue(v.rectangle_covered([0,0,10,10],[[0,0,5,10],[5,0,10,10]]))
 def test_duplicate_missing_unknown_pins_and_centers(self):
  original=copy.deepcopy(self.native)
  for mutation in ['duplicate','missing','unknown','perpin']:
   self.native=copy.deepcopy(original)
   if mutation=='duplicate':self.native['windows'][1]=copy.deepcopy(self.native['windows'][0])
   elif mutation=='missing':self.native['windows'].pop()
   elif mutation=='unknown':self.native['windows'][0]['net']='Z'
   else:self.native['windows'][1]['net']='A'
   with self.subTest(mutation=mutation),self.assertRaises(v.PolicyError):self.valid()
 def test_geometry_and_source_profile_fail_closed(self):
  base=copy.deepcopy((self.native,self.geom,self.config))
  for mutation in ['origin','height','orientation','nmtype','bounds','top','track','configcount','phase','index','geometry']:
   self.native,self.geom,self.config=copy.deepcopy(base)
   if mutation=='origin':self.geom['origin']=[5,0]
   elif mutation=='height':self.geom['height']=2100
   elif mutation=='orientation':self.native['orientation']='MX'
   elif mutation=='nmtype':self.native['windows'][0]['centerNm'][0]=5750.0
   elif mutation=='bounds':self.geom['width']=5500
   elif mutation=='top':self.native['top']='other'
   elif mutation=='track':self.config['track_num']=7
   elif mutation=='configcount':self.config['experimental_sky130_access']['count']=True
   elif mutation=='phase':self.native['phase']=1
   elif mutation=='index':self.native['windows'][0]['globalYIndex']=6
   else:self.native['windows'][0]['m1LandingNm'][0]+=5
   with self.subTest(mutation=mutation),self.assertRaises(v.PolicyError):self.valid()
 def test_sidecar_hash_vector_schema_and_transform(self):
  p=copy.deepcopy(self.policy)
  for field,value in [('nativeAccessSha256','0'*64),('schemaVersion','acg.router-access-vector.v1')]:
   vector=copy.deepcopy(self.vector);vector[field]=value
   with self.subTest(field=field),self.assertRaises(v.PolicyError):v.validate_vector(vector,p,'inv','R0',[4600,3400])
  with self.assertRaises(v.PolicyError):v.validate_vector(self.vector,p,'inv','MX',[4600,3400])
  with self.assertRaises(v.PolicyError):v.validate_vector(self.vector,p,'inv','R0',[4600,3401])
  with self.assertRaises(v.PolicyError):v.validate_vector(dict(self.vector,nativeAccessPath='/arbitrary'),p,'inv','R0',[4600,3400])
 def test_decode_requires_v2_and_binding(self):
  self.assertEqual(v.decode_policy(v.encode_policy(self.policy)),self.policy)
  for field,value in [('nativeAccessSha256','bad'),('selectionMode','full-pin'),('geometryProfile','universal'),('schemaVersion','acg.router-access-policy.v1')]:
   bad=dict(self.policy);bad[field]=value
   with self.subTest(field=field),self.assertRaises(v.PolicyError):v.decode_policy(v.encode_policy(bad))
 def test_stale_immutable_input_revalidation(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'sidecar.json';path.write_text('{}');inputs=v.VerifiedInputs();before=inputs.hash(path);path.write_text('{"changed":true}')
   with self.assertRaises(v.PolicyError):inputs.revalidate()
   self.assertNotEqual(before,v.digest(path))
 def test_wrong_ap_layer_direction_and_grid(self):
  a=next(r for r in self.proof['records'] if r['pin']=='A');original=next(r for r in a['actual'] if r['globalNm']==[10350,4930])
  for field,value in [('layer','met2'),('directions',['EAST']),('lowType','OffGrid'),('globalNm',[10351,4930])]:
   record=dict(original);record[field]=value
   with self.subTest(field=field),self.assertRaises(v.PolicyError):v.choose_native([record],self.policy,self.valid()['A'],self.geom,[4600,3400],'R0')
 def test_mx_windows_transform_and_no_double_transform(self):
  self.assertEqual(v.native_point([5750,1530],self.geom,[4600,3400],'MX'),[10350,4570]);self.assertEqual(v.native_box([5590,1400,5910,1660],self.geom,[4600,3400],'MX'),[10190,4440,10510,4700]);self.assertEqual(v.global_point([5750,1170],[4600,3400],'MX'),[10350,4570])
  a=next(r for r in self.proof['records'] if r['pin']=='A')
  with self.assertRaisesRegex(v.PolicyError,'transformed native center grid/phase'):v.choose_native(a['actual'],self.policy,self.valid()['A'],self.geom,[4600,3400],'MX')
 def test_class_conflict_and_inactive_preservation(self):
  a={'mpin':'same','activeIndex':0,'actual':[{'id':1},{'id':2}],'selected':[{'id':1}]};b=dict(a,selected=[{'id':2}])
  with self.assertRaises(v.PolicyError):v.validate_access_classes([a,b])
  v.validate_native_retention({1:'active',2:'removed',3:'inactive'},{1:'active',3:'inactive'},[2])
  with self.assertRaises(v.PolicyError):v.validate_native_retention({1:'active',2:'removed',3:'inactive'},{1:'active'},[2])
 def test_two_native_windows_need_two_actual_centers(self):
  # Synthetic test-only second window/AP at another real fixed-grid center.
  ws=copy.deepcopy(self.valid()['A']);w=copy.deepcopy(ws[0]);dx=460
  w['centerNm'][0]+=dx
  for key in ['m1LandingNm','futureVia1Nm','futureM2LandingNm']:w[key][0]+=dx;w[key][2]+=dx
  ws.append(w);policy=dict(self.policy,count=2);a=next(r for r in self.proof['records'] if r['pin']=='A');first=next(r for r in a['actual'] if r['globalNm']==[10350,4930]);second=dict(first,id=999999,globalNm=[10810,4930]);chosen,_,_=v.choose_native([first,second],policy,ws,self.geom,[4600,3400],'R0');self.assertEqual(len(chosen),2)
  outside=dict(second,globalNm=[9890,4930])
  with self.assertRaisesRegex(v.PolicyError,'selected native center missing'):v.choose_native([first,outside],policy,ws,self.geom,[4600,3400],'R0')

 def test_phase_one_exact_centers_synthetic_only(self):
  self.policy['phase']=1;self.vector['phase']=1;self.native['phase']=1;self.config['experimental_sky130_access']['phase']=1
  for w in self.native['windows']:
   w['centerNm'][1]+=340;w['globalYIndex']+=1
   for key in ['m1LandingNm','futureVia1Nm','futureM2LandingNm']:w[key][1]+=340;w[key][3]+=340
  ws=self.valid();record={'id':999999,'globalNm':[10350,5270],'layer':'met1','directions':['UP'],'lowType':'OnGrid','highType':'OnGrid'}
  chosen,_,_=v.choose_native([record],self.policy,ws['A'],self.geom,[4600,3400],'R0');self.assertEqual(chosen[0]['globalNm'],[10350,5270])
  with self.assertRaises(v.PolicyError):v.choose_native([dict(record,globalNm=[10350,4930])],self.policy,ws['A'],self.geom,[4600,3400],'R0')


 def test_explicit_request_requires_v2_and_sidecar(self):
  v.validate_explicit_request(False,False,None)
  v.validate_explicit_request(True,False,'trusted-sidecar.json')
  for v2,v1,sidecar in [(False,False,'requested'),(False,True,'requested'),(True,True,'requested'),(True,False,None),(False,True,None)]:
   with self.subTest(v2=v2,v1=v1,sidecar=sidecar),self.assertRaises(v.PolicyError):v.validate_explicit_request(v2,v1,sidecar)

class SelectedSiteTests(unittest.TestCase):
    def setUp(self):
        fixture = json.loads((FIXTURE.parent / "selected-site-7t.json").read_text())
        self.native = fixture["nativeSelection"]
        self.config = fixture["config"]
        # Deliberately synthetic master/APs: only emitted sidecar/config are recorded.
        old = json.loads(FIXTURE.read_text())
        self.geom = old["masterGeometry"]
        self.geom.update(height=2100, width=4000)
        for pin in ("A", "Y"):
            boxes = [entry["rectNm"] for field in ("nativeM1Envelopes", "nativeM1Connectors")
                     for entry in self.native[field] if entry["net"] == pin]
            self.geom["pins"][pin]["ports"] = [[["met1", box] for box in boxes]]
        self.policy = {"schemaVersion": v.SCHEMA, "count": 1, "phase": 0,
                       "globalGridNm": dict(v.GRID), "signalPins": ["A", "Y"],
                       "selectionMode": "exact-native-centers", "geometryProfile": v.SELECTED_SITE_PROFILE}
        for key in ("gdsSha256", "profileSha256", "vectorSha256", "unannotatedLefSha256"):
            self.policy[key] = "a" * 64
        self.policy.update(nativeAccessSha256=v.canonical_hash(self.native),
                           masterGeometrySha256=v.canonical_hash(self.geom))
        self.vector = {"schemaVersion": "acg.router-access-vector.v2",
                       "nativeAccessSha256": self.policy["nativeAccessSha256"]}
        self.profile = {"files": [{"source": "config.json", "snapshot": "test-only-config"}]}
        self.inputs = type("Inputs", (), {"json": lambda _, path: self.config})()

    def valid(self):
        return v.validate_native_selection(self.native, self.policy, self.vector,
                                           self.geom, self.profile, self.inputs)

    def test_recorded_selection_synthetic_actual_ap_transmission(self):
        self.assertEqual(v.decode_policy(v.encode_policy(self.policy)), self.policy)
        windows = self.valid()
        for pin, expected in [("A", [7130, 4250]), ("Y", [6670, 4930])]:
            record = {"id": 1, "globalNm": expected, "layer": "met1", "directions": ["UP"],
                      "lowType": "OnGrid", "highType": "OnGrid"}
            chosen, _, _ = v.choose_native([record], self.policy, windows[pin], self.geom, [4600, 3400], "R0")
            self.assertEqual(chosen, [record])
            with self.assertRaises(v.PolicyError):
                v.choose_native([dict(record, globalNm=[expected[0]-460, expected[1]])],
                                self.policy, windows[pin], self.geom, [4600, 3400], "R0")

    def test_profile_config_and_generation_negatives(self):
        baseline = copy.deepcopy((self.native, self.config, self.geom, self.policy))
        for mutation in ("profile", "height", "boolwidth", "negativewidth", "tech", "track", "mode", "configmode",
                         "localfixed", "contact", "count", "phase", "orientation", "origin", "configorigin"):
            self.native, self.config, self.geom, self.policy = copy.deepcopy(baseline)
            if mutation == "profile": self.policy["geometryProfile"] = v.GEOMETRY_PROFILE
            elif mutation == "height": self.geom["height"] = 2700
            elif mutation == "boolwidth": self.geom["width"] = True
            elif mutation == "negativewidth": self.geom["width"] = -1
            elif mutation == "tech": self.config["tech"] = "gf180"
            elif mutation == "track": self.config["track_num"] = 9
            elif mutation == "mode": self.native["shapeMode"] = "envelope-v1"
            elif mutation == "configmode": self.config["experimental_sky130_access"].pop("shapeMode")
            elif mutation == "localfixed": self.config["experimental_sky130_local_fixed_plan"] = 1
            elif mutation == "contact": self.config["experimental_sky130_contact_plan"] = False
            elif mutation == "count": self.policy["count"] = 2
            elif mutation == "phase": self.policy["phase"] = 1
            elif mutation == "orientation": self.native["orientation"] = "MX"
            elif mutation == "origin": self.native["rowOriginNm"] = [460, 0]
            else: self.config["experimental_sky130_access"]["rowYNm"] = 680
            with self.subTest(mutation=mutation), self.assertRaises(v.PolicyError): self.valid()

    def test_emitted_envelopes_and_connectors_are_not_ignored(self):
        baseline = copy.deepcopy(self.native)
        for mutation in ("missing", "extra", "duplicate", "wrongnet", "partial", "float", "zero", "outside",
                         "connectorpin", "connectorbounds", "connectorcoverage", "missingconnectors"):
            self.native = copy.deepcopy(baseline)
            entries = self.native["nativeM1Envelopes"]
            if mutation == "missing": self.native.pop("nativeM1Envelopes")
            elif mutation == "extra": entries.append(copy.deepcopy(entries[0]))
            elif mutation == "duplicate": entries[1] = copy.deepcopy(entries[0])
            elif mutation == "wrongnet": entries[0]["net"] = "Y"
            elif mutation == "partial": entries[0]["rectNm"][0] += 5
            elif mutation == "float": entries[0]["rectNm"][0] = 2370.0
            elif mutation == "zero": entries[0]["rectNm"][2] = entries[0]["rectNm"][0]
            elif mutation == "outside": entries[0]["rectNm"][3] = 2105
            elif mutation == "connectorpin": self.native["nativeM1Connectors"][0]["net"] = "Z"
            elif mutation == "connectorbounds": self.native["nativeM1Connectors"][0]["rectNm"][0] = -5
            elif mutation == "connectorcoverage": self.native["nativeM1Connectors"][0]["rectNm"] = [0, 0, 180, 180]
            else: self.native.pop("nativeM1Connectors")
            with self.subTest(mutation=mutation), self.assertRaises(v.PolicyError): self.valid()

    def test_selected_site_rejects_count_phase_at_decode(self):
        for key, value in [("count", 2), ("phase", 1), ("count", True), ("phase", False)]:
            with self.subTest(key=key, value=value), self.assertRaises(v.PolicyError):
                v.decode_policy(v.encode_policy(dict(self.policy, **{key: value})))

    def test_r0_placement_grid_phase_and_mx_fail_closed(self):
        ws = self.valid()["A"]
        record = {"id": 1, "globalNm": [7130, 4250], "layer": "met1", "directions": ["UP"],
                  "lowType": "OnGrid", "highType": "OnGrid"}
        for location, orientation in [([4601, 3400], "R0"), ([4600, 3740], "R0"),
                                      ([4600, 3400], "MX"), ([4600, 3400], "R180")]:
            with self.subTest(location=location, orientation=orientation), self.assertRaises(v.PolicyError):
                v.choose_native([record], self.policy, ws, self.geom, location, orientation)
        # A phase-preserving translated placement can use its actual AP if present.
        chosen, _, _ = v.choose_native([dict(record, globalNm=[7590, 4930])], self.policy,
                                      ws, self.geom, [5060, 4080], "R0")
        self.assertEqual(chosen[0]["globalNm"], [7590, 4930])


if __name__ == "__main__":
    unittest.main(verbosity=2)

