"""Synthetic self-contained GDS/LEF fixtures; actual latch proof is separate."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT/'gds_source_frame.py'
MAP = ROOT/'layer_maps/sky130_research_v5_composite_boundary.json'


def ref(path):
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


class SourceFrameTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.gds = self.root/'source.gds'
        self.klayout('''import pya
l=pya.Layout();l.dbu=.001;c=l.create_cell('inv')
def box(a,b,x,y,r,t):return c.shapes(l.layer(a,b)).insert(pya.Box(x,y,r,t))
def label(a,b,n,x,y):c.shapes(l.layer(a,b)).insert(pya.Text(n,pya.Trans(x,y)))
box(81,12,0,0,1000,900).set_property(12,'parent')
box(81,12,0,0,500,900)
box(68,20,100,100,200,200);label(68,5,'A',150,150)
box(69,20,110,110,190,190);box(68,44,130,130,150,150)
box(68,20,500,100,600,200);label(68,5,'Y',550,150)
box(69,20,0,-70,1000,50);label(69,5,'VSS',500,10)
box(70,20,0,850,1000,900);label(70,5,'VDD',500,870)
c.shapes(l.layer(90,7)).insert(pya.Polygon([pya.Point(-100,-100),pya.Point(50,-100),pya.Point(50,0)]))
c.shapes(l.layer(91,3)).insert(pya.Path([pya.Point(20,20),pya.Point(40,60),pya.Point(70,60)],10))
c.shapes(l.layer(92,5)).insert(pya.Text('auxiliary',pya.Trans(1,False,75,75)))
box(93,7,20,20,30,30);box(93,7,20,20,30,30)
c.transform(pya.Trans(100,3400));l.write(out)
''', out=str(self.gds))
        self.boundary = self.root/'boundary.json'
        self.write_json(self.boundary,{'schemaVersion':'acg.lef.composite-boundary.v1',
            'sourceGdsSha256':ref(self.gds)['sha256'],'topcell':'inv','dbuUm':'0.001',
            'sourceOriginDbu':[100,3400],'sizeDbu':[1000,900],
            'provenance':'Synthetic translated two-parent fixture, not native evidence.'})
        manifest = self.root/'manifest.json'
        self.write_json(manifest,{'technology':'sky130','schema_version':1,'mode':'routed','topcell':'inv',
            'terminals':[{'expected_net':n} for n in ['A','Y','VDD','VSS']]})
        netlist = self.root/'cell.sp'
        netlist.write_text('.subckt inv A Y VDD VSS\n*.PININFO A:I Y:O VDD:B VSS:B\n.ends inv\n')
        self.lef,self.producer = self.root/'candidate.lef',self.root/'lef-evidence.json'
        request = self.root/'lef-request.json'
        self.write_json(request,{'gds':str(self.gds),'manifest':str(manifest),'netlist':str(netlist),'subckt':'inv',
            'layerMap':str(MAP),'compositeBoundary':str(self.boundary),'lef':str(self.lef),'evidence':str(self.producer),
            'siteWidthNm':100,'siteHeightNm':900,'rowCount':1,'pins':{'A':'INPUT','Y':'OUTPUT','VDD':'POWER','VSS':'GROUND'}})
        result = subprocess.run(['klayout','-b','-r',str(ROOT/'lef_writer.py'),'-rd','request='+str(request)],capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.request = {'schemaVersion':'acg.gds.source-frame.request.v1','diagnosticOnly':True,
            'sourceGds':ref(self.gds),'compositeBoundary':ref(self.boundary),'lef':ref(self.lef),
            'lefEvidence':ref(self.producer),'layerMap':ref(MAP),
            'outputGds':str(self.root/'normalized.gds'),'evidence':str(self.root/'proof.json')}

    def write_json(self,path,value):
        path.write_text(json.dumps(value,indent=2)+'\n')

    def klayout(self,code,**arguments):
        path=self.root/'probe.py';path.write_text(code)
        command=['klayout','-b','-r',str(path)]
        for key,value in arguments.items():command+=['-rd',key+'='+value]
        result=subprocess.run(command,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        return result

    def invoke(self):
        path=self.root/'request.json';self.write_json(path,self.request)
        return subprocess.run(['klayout','-b','-r',str(SCRIPT),'-rd','request='+str(path)],capture_output=True,text=True,timeout=30)

    def rejected(self):
        result=self.invoke();self.assertNotEqual(result.returncode,0)
        self.assertFalse((self.root/'normalized.gds').exists())
        self.assertFalse((self.root/'proof.json').exists())
        return result

    def update_producer(self,value):
        self.write_json(self.producer,value);self.request['lefEvidence']=ref(self.producer)

    def rebind_source(self):
        """Negative fixtures bind modified bytes honestly; semantic guards must reject."""
        self.request['sourceGds']=ref(self.gds)
        boundary=json.loads(self.boundary.read_text())
        boundary['sourceGdsSha256']=ref(self.gds)['sha256']
        self.write_json(self.boundary,boundary);self.request['compositeBoundary']=ref(self.boundary)
        value=json.loads(self.producer.read_text())
        value['gdsSha256']=ref(self.gds)['sha256']
        value['compositeBoundary']['sourceGdsSha256']=ref(self.gds)['sha256']
        value['compositeBoundary']['sha256']=ref(self.boundary)['sha256']
        self.update_producer(value)

    def test_all_layers_text_properties_and_boundaries_inverse_exact(self):
        before=ref(self.gds)
        result=self.invoke();self.assertEqual(result.returncode,0,result.stderr)
        proof=json.loads((self.root/'proof.json').read_text())
        self.assertTrue(proof['inverseSignatureExact']);self.assertFalse(proof['eligibleForFlow'])
        self.assertEqual(proof['parentBoundaryCount'],2)
        self.assertEqual(ref(self.gds),before)
        self.assertEqual(set(proof['mappedUnions']),{'met1','met2','met3','via','via2'})
        self.klayout('''import pya,sys
sys.path.insert(0,root)
from gds_source_frame import signature
a=pya.Layout();a.read(source);b=pya.Layout();b.read(normalized)
assert b.top_cell().shapes(b.find_layer(92,5)).size()==1
assert next(b.top_cell().shapes(b.find_layer(92,5)).each()).text.trans.rot==1
assert b.top_cell().shapes(b.find_layer(93,7)).size()==2
assert b.top_cell().shapes(b.find_layer(91,3)).size()==1
assert any(s.properties().get(12)=='parent' for s in b.top_cell().shapes(b.find_layer(81,12)).each())
b.top_cell().transform(pya.Trans(100,3400));assert signature(a)==signature(b)
''',root=str(ROOT),source=str(self.gds),normalized=self.request['outputGds'])

    def test_nonzero_instance_translation_is_exact(self):
        result=self.invoke();self.assertEqual(result.returncode,0,result.stderr)
        self.klayout('''import pya,sys
sys.path.insert(0,root)
from gds_source_frame import signature
a=pya.Layout();a.read(source);b=pya.Layout();b.read(normalized)
a.top_cell().transform(pya.Trans(12000-100,17000-3400))
b.top_cell().transform(pya.Trans(12000,17000))
assert signature(a)==signature(b)
''',root=str(ROOT),source=str(self.gds),normalized=self.request['outputGds'])

    def test_explicit_diagnostic_request_required(self):
        self.request['diagnosticOnly']=False;self.rejected()

    def test_wrong_hash_and_symlink_rejected(self):
        self.request['sourceGds']['sha256']='0'*64
        self.assertIn('SHA-256 mismatch',self.rejected().stderr)
        alias=self.root/'alias.gds';alias.symlink_to(self.gds);self.request['sourceGds']=ref(self.gds)
        self.request['sourceGds']['path']=str(alias)
        self.assertIn('nonsymlink',self.rejected().stderr)

    def test_stale_boundary_and_producer_binding_rejected(self):
        value=json.loads(self.boundary.read_text());value['sourceOriginDbu']=[True,3400]
        self.write_json(self.boundary,value);self.request['compositeBoundary']=ref(self.boundary)
        self.assertIn('declaration',self.rejected().stderr)

    def test_bad_top_dbu_and_size_rejected(self):
        original=json.loads(self.boundary.read_text())
        for key,value in [('topcell','other'),('dbuUm','0.002'),('sizeDbu',[1000,0])]:
            with self.subTest(key=key):
                data=dict(original,**{key:value});self.write_json(self.boundary,data)
                self.request['compositeBoundary']=ref(self.boundary);self.rejected()

    def test_lef_tampering_with_rebound_hash_still_rejected(self):
        text=self.lef.read_text()
        self.lef.write_text(re.sub(r'(POLYGON )(-?\d+(?:\.\d+)?)',lambda m:m[1]+str(float(m[2])+.001),text,count=1))
        self.request['lef']=ref(self.lef)
        value=json.loads(self.producer.read_text());value['lefSha256']=ref(self.lef)['sha256']
        self.update_producer(value)
        self.assertIn('mapped geometry mismatch',self.rejected().stderr)

    def test_missing_actual_label_rejected_even_with_rebound_hashes(self):
        self.klayout('''import pya
l=pya.Layout();l.read(source);c=l.top_cell()
for s in list(c.shapes(l.find_layer(68,5)).each()):
 if s.is_text() and s.text.string=='A':s.delete()
l.write(source)
''',source=str(self.gds))
        self.rebind_source()
        self.assertIn('missing actual source labels',self.rejected().stderr)

    def test_wrong_parent_inventory_rejected(self):
        value=json.loads(self.producer.read_text());value['compositeBoundary']['parentBoundariesDbu']=[]
        self.update_producer(value);self.assertIn('parent boundary inventory',self.rejected().stderr)

    def test_hierarchy_rejected(self):
        self.klayout('''import pya
l=pya.Layout();l.read(source);c=l.top_cell();c.name='child'
t=l.create_cell('inv');t.insert(pya.CellInstArray(c.cell_index(),pya.Trans()));l.write(source)
''',source=str(self.gds))
        self.rebind_source();self.assertIn('one flat',self.rejected().stderr)

    def test_source_collision_rejected_without_modification(self):
        before=ref(self.gds);self.request['outputGds']=str(self.gds)
        result=self.invoke();self.assertNotEqual(result.returncode,0);self.assertEqual(ref(self.gds),before)

    def test_oversize_input_fails_before_read_or_allocation(self):
        oversized=self.root/'large.gds'
        with oversized.open('wb') as f:f.truncate(64*1024*1024+1)
        self.request['sourceGds']={'path':str(oversized),'sha256':'0'*64}
        self.assertIn('size or type',self.rejected().stderr)

    def test_changed_input_identity_cleans_published_derivative(self):
        path=self.root/'request.json';self.write_json(path,self.request)
        self.klayout('''import sys
from pathlib import Path
sys.path.insert(0,root)
import gds_source_frame as m
original=m.revalidate;calls=[0]
def race(records):
 original(records);calls[0]+=1
 if calls[0]==1:
  p=Path(boundary);data=p.read_bytes();replacement=p.with_suffix('.replacement')
  replacement.write_bytes(data);replacement.replace(p)
m.revalidate=race
try:m.run(requestfile)
except ValueError as error:assert 'identity changed' in str(error)
else:raise AssertionError('replacement must fail closed')
assert not Path(output).exists() and not Path(proof).exists()
''',root=str(ROOT),boundary=str(self.boundary),requestfile=str(path),
             output=self.request['outputGds'],proof=self.request['evidence'])


if __name__=='__main__':
    unittest.main()
