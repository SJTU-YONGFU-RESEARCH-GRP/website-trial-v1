import copy,json,sys,tempfile,types,unittest
from pathlib import Path
sys.modules.setdefault('pya',types.ModuleType('pya'))
from postfill_source_frame_audit_v1 import partition,unique_lef_owners,authorize_sources,normalized_metadata

class Correction(unittest.TestCase):
 def test_exact_actual_path_widths_types(self):
  from postfill_source_frame_geometry_v1 import exact_straight_path_box as box
  self.assertEqual(box(560,[(0,10800),(100680,10800)],0,0),(0,10520,100680,11080))
  self.assertEqual(box(560,[(720,4760),(720,6120)],280,280),(440,4480,1000,6400))
  self.assertEqual(box(560,[(100,0),(0,0)],280,0),(0,-280,380,280))
  self.assertEqual(box(1200,[(0,0),(0,2000)],600,600),(-600,-600,600,2600))
 def test_unsupported_path_never_rounds(self):
  from postfill_source_frame_geometry_v1 import exact_straight_path_box as box
  for args in [(3,[(0,0),(10,0)],0,0),(560,[(0,0),(10,10)],0,0),(560,[(0,0),(10,0),(10,10)],0,0),(560,[(0,0),(10,0)],0,0,True),(560,[(0,0),(10,0)],-1,0)]:
   with self.subTest(args=args),self.assertRaises(ValueError):box(*args)
 def test_partition(self):
  partition({'A','B'},{'A'},{'B'})
  for old,new in [({'A'},{'A','B'}),({'A'},set()),({'A','C'},{'B'})]:
   with self.assertRaises(ValueError):partition({'A','B'},old,new)
 def test_unique_lef_selection(self):
  with tempfile.TemporaryDirectory() as d:
   a=Path(d)/'a.lef';b=Path(d)/'b.lef';a.write_text('# MACRO M\nMACRO M\nEND M\n');b.write_text('MACRO M\nEND M\n')
   A={'path':str(a),'sha256':'a'};B={'path':str(b),'sha256':'b'}
   self.assertEqual(unique_lef_owners(['M'],[A,A],lambda r:r['path']),{'M':[A]})
   self.assertEqual(unique_lef_owners(['M'],[A,B],lambda r:r['path']),{'M':[A,B]})
   a.write_text('MACRO M\nEND M\nMACRO M\nEND M\n')
   with self.assertRaises(ValueError):unique_lef_owners(['M'],[A],lambda r:r['path'])
 def test_ambiguous_lef_rejected_and_missing_tap_gds_supported(self):
  with tempfile.TemporaryDirectory() as d:
   a=Path(d)/'a';b=Path(d)/'b';a.write_text('MACRO M\nEND M\n');b.write_text('MACRO M\nEND M\n')
   A={'path':str(a),'sha256':'a'};B={'path':str(b),'sha256':'b'};G={'path':'/g','sha256':'g'};P={'path':'/p','sha256':'p'}
   v={'lefs':[A],'additionalLefs':[],'tapLef':A}
   plan={'reference':P,'value':{'branches':{'reference':v},'commonGds':G}}
   mapping={'gdsSources':{'reference':[G]}};filler={'plan':P,'branches':{'reference':{}}};m={'M':{'lef':A,'gds':G}}
   authorize_sources(m,'reference',plan,mapping,filler,lambda r:r['path'])
   v['additionalLefs']=[B]
   with self.assertRaises(ValueError):authorize_sources(m,'reference',plan,mapping,filler,lambda r:r['path'])
 def fixture(self):
  ref=lambda n:{'path':'/'+n,'sha256':n}
  m={'top':'research_buf_2inv_v1','sourceFrameNm':[0,0],'gds':ref('normalized'),'lef':ref('lef'),'normalizationRequest':ref('request'),'frameEvidence':ref('evidence')}
  inputs={k:ref(k) for k in ('sourceGds','compositeBoundary','lef','lefEvidence','layerMap')};inputs['lef']=m['lef']
  e={'schemaVersion':'acg.gds.source-frame.evidence.v1','topcell':m['top'],'normalizedGdsSha256':'normalized','sourceGdsSha256':'sourceGds','requestSha256':'request','inputs':inputs,'sourceOriginDbu':[7560,13600],'sizeDbu':[100800,10800],'dbuUm':'0.00025'}
  r={'schemaVersion':'acg.gds.source-frame.request.v1','outputGds':'/normalized','evidence':'/evidence',**inputs}
  b={'schemaVersion':'acg.lef.composite-boundary.v1','topcell':m['top'],'sourceGdsSha256':'sourceGds','sourceOriginDbu':[7560,13600],'sizeDbu':[100800,10800],'dbuUm':'0.00025'}
  return m,e,r,b
 def test_metadata_valid(self):
  m,e,r,b=self.fixture();self.assertEqual(normalized_metadata(m['top'],m,e,r,b),[7560,13600])
 def test_metadata_mismatches(self):
  for group,key,value in [(0,'lef',{'path':'/other','sha256':'lef'}),(0,'sourceFrameNm',[1,0]),(1,'requestSha256','bad'),(1,'sourceOriginDbu',[0,0]),(1,'normalizedGdsSha256','bad'),(2,'sourceGds',{'path':'/bad','sha256':'sourceGds'}),(2,'outputGds','/other'),(3,'dbuUm','0.001'),(3,'sizeDbu',[0,10800]),(3,'topcell','OTHER')]:
   x=list(self.fixture());x[group][key]=value
   with self.subTest(group=group,key=key),self.assertRaises(ValueError):normalized_metadata(x[0]['top'],*x)
 def test_unsupported_legacy_master(self):
  m,e,r,b=self.fixture()
  with self.assertRaises(ValueError):normalized_metadata('ARBITRARY',m,e,r,b)
if __name__=='__main__':unittest.main()
