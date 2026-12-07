import json
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAP = ROOT / 'layer_maps/sky130_research_v1.json'
WRITER = ROOT / 'lef_writer.py'


class LefWriterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        generator = self.root / 'fixture.py'
        generator.write_text('''import pya\nl=pya.Layout(); l.dbu=0.001; c=l.create_cell("inv")\ndef box(n,d,a,b,c1,d1): c.shapes(l.layer(n,d)).insert(pya.Box(a,b,c1,d1))\ndef label(n,d,name,x,y): c.shapes(l.layer(n,d)).insert(pya.Text(name,pya.Trans(x,y)))\nbox(81,12,0,0,1000,900)\nbox(68,20,100,100,200,200); label(68,251,"A",150,150)\nbox(68,20,500,100,600,200); label(68,251,"Y",550,150)\nbox(69,20,0,0,1000,50); label(69,10,"VSS",500,10)\nbox(70,20,0,850,1000,900); label(70,10,"VDD",500,870)\nl.write(out)\n''')
        self.gds = self.root/'inv.gds'
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        self.manifest = self.root/'manifest.json'
        self.manifest.write_text(json.dumps({'technology':'sky130','schema_version':1,'mode':'routed','topcell':'inv','terminals':[{'expected_net':n} for n in ('A','Y','VDD','VSS')]}))
        (self.root/'netlist.sp').write_text('.subckt inv A Y VDD VSS\n*.PININFO A:I Y:O VDD:B VSS:B\n.ends inv\n')
        self.request = {'netlist':str(self.root/'netlist.sp'),'subckt':'inv','gds':str(self.gds),'manifest':str(self.manifest),'layerMap':str(MAP),'lef':str(self.root/'inv.lef'),'evidence':str(self.root/'evidence.json'),'siteWidthNm':100,'siteHeightNm':900,'rowCount':1,'pins':{'A':'INPUT','Y':'OUTPUT','VDD':'POWER','VSS':'GROUND'}}

    def invoke(self):
        p=self.root/'request.json'; p.write_text(json.dumps(self.request))
        return subprocess.run(['klayout','-b','-r',str(WRITER),'-rd','request='+str(p)],capture_output=True,text=True)

    def cross_layer_fixture(self, extra):
        generator = self.root/'fixture.py'
        generator.write_text(generator.read_text().replace('l.write(out)', extra+'\nl.write(out)'))
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        self.request['layerMap']=str(ROOT/'layer_maps/sky130_research_v4_cut_visibility.json')

    def test_cross_layer_via_propagates_port_ownership(self):
        self.cross_layer_fixture('box(69,20,110,110,190,190); box(68,44,130,130,150,150)')
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); a=lef.split('  PIN A\n',1)[1].split('  END A',1)[0]
        self.assertIn('LAYER met1',a); self.assertIn('LAYER met2',a)
        self.assertEqual(json.loads((self.root/'evidence.json').read_text())['crossLayerOwnership']['schemaVersion'],'acg.lef.cross-layer-ownership.v1')

    def test_connectivity_only_map_rejects_physical_via(self):
        self.cross_layer_fixture('box(69,20,110,110,190,190); box(68,44,130,130,150,150)')
        self.request['layerMap'] = str(ROOT/'layer_maps/sky130_research_v3_cross_layer.json')
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unmapped SKY130 routing or cut geometry 68/44', result.stderr)

    def test_cross_layer_conflicting_net_fails(self):
        self.cross_layer_fixture('box(69,20,110,110,190,190); box(68,44,130,130,150,150); label(69,10,"Y",140,140)')
        result=self.invoke(); self.assertNotEqual(result.returncode,0); self.assertIn('different nets share a cross-layer conductor',result.stderr)
        self.assertFalse((self.root/'inv.lef').exists())

    def test_cross_layer_dangling_or_ambiguous_cut_fails(self):
        self.cross_layer_fixture('box(69,20,110,110,190,190); box(68,44,130,130,550,150)')
        result=self.invoke(); self.assertNotEqual(result.returncode,0); self.assertIn('via cut must connect exactly one component',result.stderr)
        self.assertFalse((self.root/'inv.lef').exists())

    def test_cross_layer_disconnected_cut_fails(self):
        self.cross_layer_fixture('box(68,44,130,130,150,150)')
        result=self.invoke(); self.assertNotEqual(result.returncode,0); self.assertIn('via cut must connect exactly one component',result.stderr)
        self.assertFalse((self.root/'inv.lef').exists())

    def cut_fixture(self, extra):
        self.cross_layer_fixture(extra)
        self.request['layerMap'] = str(ROOT/'layer_maps/sky130_research_v4_cut_visibility.json')

    def test_cut_owned_by_exactly_enclosing_conductors(self):
        self.cut_fixture('box(69,20,110,110,190,190); box(68,44,130,130,150,150)')
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); a=lef.split('  PIN A\n',1)[1].split('  END A',1)[0]
        self.assertIn('LAYER via ;',a); self.assertIn('0.13',a); self.assertIn('0.15',a)
        self.assertEqual(json.loads((self.root/'evidence.json').read_text())['cutVisibility']['cutShapes'],1)

    def test_cut_unknown_component_is_obstruction(self):
        self.cut_fixture('box(68,20,300,300,400,400); box(69,20,300,300,400,400); box(68,44,320,320,340,340)')
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); self.assertIn('LAYER via ;',lef.split('  OBS',1)[1])

    def test_cut_with_multiple_conductor_components_rejected(self):
        self.cut_fixture('box(69,20,110,110,190,190); box(68,44,130,130,550,150)')
        result=self.invoke(); self.assertNotEqual(result.returncode,0); self.assertIn('via cut must connect exactly one component',result.stderr)
        self.assertFalse((self.root/'inv.lef').exists())

    def test_via2_uses_sky130_m2_m3_cut_mapping(self):
        self.cut_fixture('box(69,20,110,110,190,190); box(70,20,110,110,190,190); box(68,44,130,130,150,150); box(69,44,135,135,145,145)')
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); a=lef.split('  PIN A\n',1)[1].split('  END A',1)[0]
        self.assertIn('LAYER via2 ;',a);self.assertIn('LAYER via ;',a)

    def test_upper_metal_lvs_text_purpose_owns_cut(self):
        self.cut_fixture('box(69,20,110,110,190,190); box(68,44,130,130,150,150); label(69,5,"A",140,140)')
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('LAYER via ;',(self.root/'inv.lef').read_text().split('  PIN A\n',1)[1].split('  END A',1)[0])

    def test_path_cut_exact_geometry(self):
        self.cut_fixture('box(69,20,110,110,190,190); c.shapes(l.layer(68,44)).insert(pya.Path([pya.Point(130,140),pya.Point(150,140)],10))')
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); a=lef.split('  PIN A\n',1)[1].split('  END A',1)[0]; cut=a.split('LAYER via ;',1)[1]
        self.assertIn('0.13',cut);self.assertIn('0.15',cut);self.assertIn('0.135',cut);self.assertIn('0.145',cut)

    def test_cut_partial_enclosure_rejected(self):
        self.cut_fixture('box(69,20,140,110,190,190); box(68,44,130,130,150,150)')
        result=self.invoke(); self.assertNotEqual(result.returncode,0); self.assertIn('fully enclosed by both conductors',result.stderr)
        self.assertFalse((self.root/'inv.lef').exists())

    def test_cut_wrong_net_and_ambiguous_rejected(self):
        self.cut_fixture('box(69,20,110,110,190,190); box(68,44,130,130,150,150); label(69,10,"Y",140,140)')
        result=self.invoke(); self.assertNotEqual(result.returncode,0); self.assertIn('different nets share a cross-layer conductor',result.stderr)
        self.assertFalse((self.root/'inv.lef').exists())

    def test_nonrectangular_cut_is_not_bounding_box(self):
        self.cut_fixture('box(69,20,110,110,190,190); c.shapes(l.layer(68,44)).insert(pya.Polygon([pya.Point(130,130),pya.Point(150,130),pya.Point(150,140),pya.Point(140,140),pya.Point(140,150),pya.Point(130,150)]))')
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); a=lef.split('  PIN A\n',1)[1].split('  END A',1)[0]; cut=a.split('LAYER via ;',1)[1]
        polys=[line for line in cut.splitlines() if 'POLYGON ' in line]; self.assertGreaterEqual(len(polys),2)
        from decimal import Decimal
        area=Decimal(0)
        for line in polys:
            values=[Decimal(x) for x in line.strip().split()[1:-1]]; pts=list(zip(values[::2],values[1::2])); area+=abs(sum(pts[i][0]*pts[(i+1)%len(pts)][1]-pts[(i+1)%len(pts)][0]*pts[i][1] for i in range(len(pts))))/2
        self.assertEqual(area,Decimal('0.0003'))

    def test_dangling_cut_rejected(self):
        self.cut_fixture('box(68,44,130,130,150,150)')
        result=self.invoke()
        self.assertNotEqual(result.returncode,0)
        self.assertIn('component',result.stderr)

    def test_real_inv_and_nand_cut_goldens_and_openroad_readback(self):
        fixture = Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-wire-union-v2-image')
        openroad = Path('/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad')
        tech = Path('/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd/lef/sky130_fd_sc_hd.tlef')
        if not fixture.exists() or not openroad.exists() or not tech.exists(): self.skipTest('retained native golden fixtures unavailable')
        for name, expected_cuts in [('inv9',0),('nand',2)]:
            with self.subTest(cell=name):
                old=fixture/name; request=json.loads((old/'request.json').read_text())
                for key in ('netlist','gds','manifest'): request[key]=str(old/request[key].removeprefix('/work/'))
                request['layerMap']=str(ROOT/'layer_maps/sky130_research_v4_cut_visibility.json')
                request['lef']=str(self.root/(name+'.lef'));request['evidence']=str(self.root/(name+'.json'))
                path=self.root/(name+'-request.json');path.write_text(json.dumps(request))
                result=subprocess.run(['klayout','-b','-r',str(WRITER),'-rd','request='+str(path)],capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(json.loads(Path(request['evidence']).read_text())['cutVisibility']['cutShapes'],expected_cuts)
                checker=self.root/'cut-union.py'; checker.write_text('import pya,json,re\nfrom decimal import Decimal\nfrom pathlib import Path\nq=json.loads(Path(request).read_text())\nl=pya.Layout();l.read(q["gds"]);c=l.top_cell();dbu=Decimal(str(l.dbu))\nactual={"via":pya.Region(),"via2":pya.Region()}\nlayer=None\nfor line in Path(q["lef"]).read_text().splitlines():\n s=line.strip()\n if s.startswith("LAYER "): layer=s.split()[1]\n elif s.startswith("POLYGON ") and layer in actual:\n  parts=s.split()[1:-1]; nums=[Decimal(x)/dbu for x in parts]\n  assert all(x==x.to_integral_value() for x in nums)\n  actual[layer].insert(pya.Polygon([pya.Point(int(nums[i]),int(nums[i+1])) for i in range(0,len(nums),2)]))\nres={}\nfor name,pair in [("via",(68,44)),("via2",(69,44))]:\n idx=l.find_layer(*pair); expected=pya.Region(c.begin_shapes_rec(idx)) if idx is not None else pya.Region()\n delta=expected^actual[name];res[name]={"sourceArea":expected.area(),"lefArea":actual[name].area(),"emptyDifference":delta.is_empty()}\nassert all(x["emptyDifference"] for x in res.values())\nPath(output).write_text(json.dumps(res,indent=2))\nprint(json.dumps(res))\n')
                result=subprocess.run(['klayout','-b','-r',str(checker),'-rd','request='+str(path),'-rd','output='+str(self.root/(name+'-cut-union.json'))],capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                tcl=self.root/(name+'.tcl');tcl.write_text('read_lef '+str(tech)+'\nread_lef '+request['lef']+'\nexit\n')
                result=subprocess.run([str(openroad),'-exit',str(tcl)],capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertIn('created 1 library cells',result.stdout+result.stderr)

    def test_golden_inv_size_and_m2_m3_rails(self):
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); evidence=json.loads((self.root/'evidence.json').read_text())
        self.assertIn('SIZE 1 BY 0.9 ;',lef); self.assertIn('SITE acg_sky130_research_w100_h900',lef)
        self.assertIn('LAYER met2',lef); self.assertIn('LAYER met3',lef); self.assertEqual(evidence['boundaryDbu'],[0,0,1000,900])

    def test_v2_met1_label_purpose_and_unclipped_pg_overhang(self):
        generator=self.root/'fixture.py'; s=generator.read_text().replace('label(68,251,', 'label(68,5,').replace('box(69,20,0,0,1000,50)', 'box(69,20,0,-70,1000,50)')
        generator.write_text(s); subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        self.request['layerMap']=str(ROOT/'layer_maps/sky130_research_v2.json')
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        ev=json.loads((self.root/'evidence.json').read_text()); lef=(self.root/'inv.lef').read_text()
        self.assertEqual(ev['pgOverhangs'],[{'net':'VSS','layer':'met2','outsideBoundingBoxDbu':[0,-70,1000,0]}]); self.assertIn('-0.07',lef)

    def test_wrong_met1_label_purpose_rejected(self):
        generator=self.root/'fixture.py'; s=generator.read_text().replace('label(68,251,', 'label(68,6,'); generator.write_text(s)
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        self.request['layerMap']=str(ROOT/'layer_maps/sky130_research_v2.json'); self.assertNotEqual(self.invoke().returncode,0); self.assertFalse((self.root/'inv.lef').exists())

    def test_signal_overhang_is_rejected(self):
        generator=self.root/'fixture.py'; s=generator.read_text().replace('box(68,20,100,100,200,200)', 'box(68,20,-10,100,200,200)'); generator.write_text(s)
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        result=self.invoke(); self.assertNotEqual(result.returncode,0); self.assertIn('outside cell boundary',result.stderr)

    def test_mismatched_manifest_net_rejected(self):
        self.request['pins']['FAKE']='INPUT'; self.assertNotEqual(self.invoke().returncode,0); self.assertFalse((self.root/'inv.lef').exists())

    def test_native_golden_sky130_7t_inverter(self):
        fixture=ROOT/'fixtures/sky130_7t_inv'
        self.request.update(gds=str(fixture/'cell.gds'),manifest=str(fixture/'manifest.json'),siteWidthNm=30,siteHeightNm=2100)
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); ev=json.loads((self.root/'evidence.json').read_text())
        self.assertIn('SIZE 1.83 BY 2.1 ;',lef); self.assertEqual(ev['boundaryDbu'],[0,0,7320,8400]); self.assertEqual(ev['dbuUm'],'0.00025')
        self.assertEqual(set(ev['pinLabelCounts']),{'A','Y','VDD','VSS'})

    def test_native_golden_sky130_9t_inverter(self):
        fixture=ROOT/'fixtures/sky130_9t_inv'
        self.request.update(gds=str(fixture/'cell.gds'),manifest=str(fixture/'manifest.json'),siteWidthNm=30,siteHeightNm=2700)
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); ev=json.loads((self.root/'evidence.json').read_text())
        self.assertIn('SIZE 0.75 BY 2.7 ;',lef); self.assertEqual(ev['boundaryDbu'],[0,0,3000,10800]); self.assertEqual(ev['dbuUm'],'0.00025')
        self.assertEqual(set(ev['pinLabelCounts']),{'A','Y','VDD','VSS'})

    def test_open_pdk_9t_inverter_full_pg_rails(self):
        fixture=ROOT/'fixtures/sky130_9t_inv_open_pdk'
        self.request.update(gds=str(fixture/'cell.gds'),manifest=str(fixture/'manifest.json'),netlist=str(fixture/'netlist.sp'),subckt='sky130_inverter',layerMap=str(ROOT/'layer_maps/sky130_research_v2.json'),siteWidthNm=30,siteHeightNm=2700)
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text(); ev=json.loads((self.root/'evidence.json').read_text())
        self.assertIn('SIZE 2.4 BY 2.7 ;',lef); self.assertEqual(ev['boundaryDbu'],[0,0,9600,10800])
        self.assertEqual({x['net'] for x in ev['pgOverhangs']},{'VSS','VDD'}); self.assertIn('-0.07',lef); self.assertIn('2.77',lef)

    def test_research_nor2_holes_export(self):
        # Research geometry only: the independent DRC and LVS failed.
        fixture=ROOT/'fixtures/sky130_nor2_research_holes'
        self.request.update(gds=str(fixture/'cell.gds'),manifest=str(fixture/'manifest.json'),netlist=str(fixture/'netlist.sp'),subckt='sky130_fd_sc_hd__nor2_1',layerMap=str(ROOT/'layer_maps/sky130_research_v4_cut_visibility.json'),siteWidthNm=30,siteHeightNm=2700,pins={'A':'INPUT','B':'INPUT','Y':'OUTPUT','VDD':'POWER','VSS':'GROUND'})
        result=self.invoke(); self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue((self.root/'inv.lef').read_text().count('POLYGON') > 4)

    def test_hole_decomposition_exact_and_rejects_missing_piece(self):
        probe=self.root/'hole_probe.py'
        probe.write_text("""import sys
sys.path.insert(0, root)
import pya
from lef_writer import decompose_region
r=pya.Region(pya.Box(0,0,100,100))-pya.Region(pya.Box(20,20,80,80))
pieces=decompose_region(r)
assert len(pieces)>1 and all(not p.holes() for p in pieces)
reconstructed=pya.Region()
for p in pieces: reconstructed.insert(p)
assert (r-reconstructed).is_empty() and (reconstructed-r).is_empty()
assert not (r-pya.Region(pieces[0])).is_empty()
assert (reconstructed & pya.Region(pya.Box(20,20,80,80))).is_empty()
""")
        result=subprocess.run(['klayout','-b','-r',str(probe),'-rd','root='+str(ROOT)],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_unlabeled_obstruction_overhang_is_rejected(self):
        generator=self.root/'fixture.py'; s=generator.read_text().replace('box(81,12,0,0,1000,900)', 'box(81,12,0,0,1000,900)\nbox(68,20,900,500,1100,600)'); generator.write_text(s)
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        result=self.invoke(); self.assertNotEqual(result.returncode,0); self.assertIn('outside cell boundary',result.stderr)

    def test_wrong_drawing_datatype_rejected(self):
        mapping=json.loads(MAP.read_text()); mapping['routing'][0]['drawing']=[68,21]
        bad=self.root/'map.json'; bad.write_text(json.dumps(mapping)); self.request['layerMap']=str(bad)
        self.assertNotEqual(self.invoke().returncode,0); self.assertFalse((self.root/'inv.lef').exists())

    def test_conflicting_label_component_rejected(self):
        generator=self.root/'fixture.py'; s=generator.read_text().replace('label(68,251,"Y",550,150)','label(68,251,"Y",150,150)'); generator.write_text(s)
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        self.assertNotEqual(self.invoke().returncode,0); self.assertFalse((self.root/'inv.lef').exists())

    def test_nonzero_boundary_origin_rejected(self):
        generator=self.root/'fixture.py'; s=generator.read_text().replace('box(81,12,0,0,1000,900)','box(81,12,10,0,1010,900)'); generator.write_text(s)
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        self.assertNotEqual(self.invoke().returncode,0); self.assertFalse((self.root/'inv.lef').exists())

    def test_schema2_dbu_mismatch_rejected(self):
        m=json.loads(self.manifest.read_text()); m.update(schema_version=2,projection_status='COMPLETE',dbu_um=0.002,site_height_nm=900,row_count=1,rails=[],expected_counts={'terminals':4,'rails':0})
        for t in m['terminals']: t['external_pin']=True
        self.manifest.write_text(json.dumps(m))
        self.assertNotEqual(self.invoke().returncode,0); self.assertFalse((self.root/'inv.lef').exists())

    def test_wrong_site_height_rejected(self):
        self.request['siteHeightNm']=1000; self.assertNotEqual(self.invoke().returncode,0); self.assertFalse((self.root/'inv.lef').exists())

    def test_missing_label_rejected(self):
        self.request['pins']['MISSING']='INPUT'; (self.root/'netlist.sp').write_text('.subckt inv A Y VDD VSS MISSING\n*.PININFO A:I Y:O VDD:B VSS:B MISSING:I\n.ends inv\n'); m=json.loads(self.manifest.read_text()); m['terminals'].append({'expected_net':'MISSING'});self.manifest.write_text(json.dumps(m))
        self.assertNotEqual(self.invoke().returncode,0); self.assertFalse((self.root/'inv.lef').exists())


    def windows(self, signals=None):
        digest=lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
        value={'schemaVersion':'acg.lef.pin-windows.v1','gdsSha256':digest(self.gds),'manifestSha256':digest(self.manifest),'topcell':'inv','dbuUm':'0.001','signals':signals or {'A':[[120,120,160,160]],'Y':[[520,120,560,160]]}}
        path=self.root/'windows.json';path.write_text(json.dumps(value));self.request['pinWindows']=str(path);return path

    def test_selected_windows_preserve_remaining_metal_as_obs(self):
        self.windows(); result=self.invoke();self.assertEqual(result.returncode,0,result.stderr)
        lef=(self.root/'inv.lef').read_text();ev=json.loads((self.root/'evidence.json').read_text())
        self.assertIn('0.12 0.12',lef);self.assertIn('  OBS',lef)
        self.assertEqual(ev['pinWindows']['counts'],{'A':1,'Y':1});self.assertIn('no track',ev['pinWindows']['scope'])
        self.assertIn('0.1 0.1',lef); self.assertIn('0.2 0.2',lef)

    def test_selected_windows_reject_foreign_or_uncovered_metal(self):
        self.windows({'A':[[520,120,560,160]],'Y':[[520,120,560,160]]})
        r=self.invoke();self.assertNotEqual(r.returncode,0);self.assertIn('one connected conductor',r.stderr);self.assertFalse((self.root/'inv.lef').exists())

    def test_selected_window_cannot_cover_hole(self):
        generator=self.root/'fixture.py';s=generator.read_text().replace('box(68,20,100,100,200,200); label(68,251,"A",150,150)', 'box(68,20,100,100,200,120); box(68,20,100,180,200,200); box(68,20,100,120,120,180); box(68,20,180,120,200,180); label(68,251,"A",110,110)')
        generator.write_text(s);subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        self.windows({'A':[[110,110,190,190]],'Y':[[520,120,560,160]]})
        result=self.invoke();self.assertNotEqual(result.returncode,0);self.assertIn('one connected conductor',result.stderr);self.assertFalse((self.root/'inv.lef').exists())

    def test_selected_windows_reject_stale_and_overlap(self):
        p=self.windows();v=json.loads(p.read_text());v['gdsSha256']='0'*64;p.write_text(json.dumps(v))
        self.assertNotEqual(self.invoke().returncode,0);self.assertFalse((self.root/'inv.lef').exists())
        self.windows({'A':[[120,120,160,160],[140,140,170,170]],'Y':[[520,120,560,160]]})
        r=self.invoke();self.assertNotEqual(r.returncode,0);self.assertIn('overlap',r.stderr)



    def composite_fixture(self):
        # Synthetic translated geometry, not native integration evidence.
        self.cut_fixture('box(69,20,110,110,190,190); box(68,44,130,130,150,150)')
        generator=self.root/'fixture.py'
        text=generator.read_text().replace('l.write(out)', 'box(81,12,0,0,500,900)\nc.transform(pya.Trans(100,3400))\nl.write(out)')
        generator.write_text(text)
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        self.request['layerMap']=str(ROOT/'layer_maps/sky130_research_v5_composite_boundary.json')
        value={'schemaVersion':'acg.lef.composite-boundary.v1','sourceGdsSha256':hashlib.sha256(self.gds.read_bytes()).hexdigest(),
               'topcell':'inv','dbuUm':'0.001','sourceOriginDbu':[100,3400],'sizeDbu':[1000,900],
               'provenance':'Synthetic two-parent composite test; no physical qualification.'}
        path=self.root/'composite.json';path.write_text(json.dumps(value));self.request['compositeBoundary']=str(path)
        return path,value

    def test_composite_translation_preserves_ports_cuts_and_parent_boundaries(self):
        self.composite_fixture();r=self.invoke();self.assertEqual(r.returncode,0,r.stderr)
        ev=json.loads((self.root/'evidence.json').read_text());proof=ev['compositeBoundary']
        self.assertEqual(ev['boundaryDbu'],[100,3400,1100,4300]);self.assertEqual(len(proof['parentBoundariesDbu']),2)
        self.assertTrue(all(x['inverseUnionExact'] for x in proof['geometryProofs']))
        self.assertIn('SIZE 1 BY 0.9 ;',(self.root/'inv.lef').read_text())
        self.assertIn('0.13',(self.root/'inv.lef').read_text());self.assertEqual(ev['cutVisibility']['cutShapes'],1)
        self.assertEqual(proof['sourceGdsSha256'],hashlib.sha256(self.gds.read_bytes()).hexdigest())

    def test_composite_rejects_wrong_source_identity(self):
        path,value=self.composite_fixture()
        for field,bad in [('sourceGdsSha256','0'*64),('topcell','other'),('dbuUm','0.002')]:
            with self.subTest(field=field):
                path.write_text(json.dumps(dict(value,**{field:bad})));r=self.invoke();self.assertNotEqual(r.returncode,0)
                self.assertIn('bind exact GDS',r.stderr);self.assertFalse((self.root/'inv.lef').exists())

    def test_composite_rejects_origin_size_and_site_mismatch(self):
        path,value=self.composite_fixture()
        for change in [{'sourceOriginDbu':[True,3400]},{'sizeDbu':[0,900]},{'sourceOriginDbu':[101,3400]},
                       {'sizeDbu':[1001,900]},{'sizeDbu':[1000,901]},{'sourceOriginDbu':[100,3500]},{'sourceOriginDbu':[100,3401]},{'sizeDbu':[1000,True]}]:
            with self.subTest(change=change):
                path.write_text(json.dumps(dict(value,**change)));r=self.invoke();self.assertNotEqual(r.returncode,0)
                self.assertFalse((self.root/'inv.lef').exists())

    def test_composite_requires_explicit_map_and_declaration(self):
        self.composite_fixture();del self.request['compositeBoundary'];r=self.invoke()
        self.assertNotEqual(r.returncode,0);self.assertIn('explicit compositeBoundary',r.stderr)
        self.request['compositeBoundary']=str(self.root/'composite.json');self.request['layerMap']=str(ROOT/'layer_maps/sky130_research_v4_cut_visibility.json')
        r=self.invoke();self.assertNotEqual(r.returncode,0);self.assertIn('explicit composite map',r.stderr)

    def composite_extra(self, extra):
        path,value=self.composite_fixture();generator=self.root/'fixture.py'
        generator.write_text(generator.read_text().replace('c.transform(pya.Trans(100,3400))',extra+'\nc.transform(pya.Trans(100,3400))'))
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        value['sourceGdsSha256']=hashlib.sha256(self.gds.read_bytes()).hexdigest();path.write_text(json.dumps(value))

    def test_composite_rejects_unmapped_real_met4(self):
        self.composite_extra('box(71,20,300,300,350,350)')
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unmapped SKY130 routing or cut geometry 71/20', result.stderr)
        self.assertFalse((self.root / 'inv.lef').exists())

    def test_composite_rejects_unmapped_real_via3(self):
        self.composite_extra('box(70,44,300,300,350,350)')
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unmapped SKY130 routing or cut geometry 70/44', result.stderr)
        self.assertFalse((self.root / 'inv.lef').exists())

    def test_composite_rejects_signal_overhang(self):
        self.composite_extra('box(68,20,100,150,200,1000)')
        r=self.invoke();self.assertNotEqual(r.returncode,0);self.assertIn('outside cell boundary',r.stderr)
        self.assertFalse((self.root/'inv.lef').exists())

    def test_composite_rejects_unknown_obstruction_overhang(self):
        self.composite_extra('box(68,20,1100,300,1200,400)')
        r=self.invoke();self.assertNotEqual(r.returncode,0);self.assertIn('outside cell boundary',r.stderr)
        self.assertFalse((self.root/'inv.lef').exists())

    def test_composite_preserves_pg_overhang_without_height_inflation(self):
        path,value=self.composite_fixture();generator=self.root/'fixture.py'
        generator.write_text(generator.read_text().replace('box(69,20,0,0,1000,50)', 'box(69,20,0,-70,1000,50)'))
        subprocess.run(['klayout','-b','-r',str(generator),'-rd','out='+str(self.gds)],check=True,capture_output=True)
        value['sourceGdsSha256']=hashlib.sha256(self.gds.read_bytes()).hexdigest();path.write_text(json.dumps(value))
        r=self.invoke();self.assertEqual(r.returncode,0,r.stderr);ev=json.loads((self.root/'evidence.json').read_text())
        self.assertEqual(ev['siteHeightNm'],900);self.assertEqual(ev['pgOverhangs'][0]['net'],'VSS')
        self.assertIn('-0.07',(self.root/'inv.lef').read_text())

if __name__ == '__main__': unittest.main()
