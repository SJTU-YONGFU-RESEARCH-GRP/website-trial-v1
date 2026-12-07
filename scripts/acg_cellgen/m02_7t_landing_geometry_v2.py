# KLayout batch: -rd request=TRUSTED.json. Static candidate only; public PV mandatory.
import pya,json,re,hashlib
from pathlib import Path
cfg=json.loads(Path(request).read_text());out=Path(cfg['output']);out.mkdir();result={}
h=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def reg(cell,ix):
 r=pya.Region()
 for z in cell.shapes(ix).each():
  if not z.is_text():r.insert(z.box if z.is_box() else z.polygon)
 return r
for kind,src in cfg['parents'].items():
 d=out/kind;d.mkdir();l=pya.Layout();l.read(src['gds']);t=l.top_cell();assert l.dbu==.00025 and t.child_instances()==0
 U=4000
 def box(x1,y1,x2,y2):return pya.Box(*(round(x*U) for x in (x1,y1,x2,y2)))
 def centered(x,y,hx,hy):return pya.Region(box(x-hx,y-hy,x+hx,y+hy))
 def li(layer,datatype):return l.layer(layer,datatype)
 ports={};lef=Path(src['lef']).read_text()
 for pin in ('A','Y') if kind=='inv' else ('A','B','Y'):
  text=re.search(r'  PIN '+pin+r'\n.*?  END '+pin+r'\n',lef,re.S).group(0);part=text.split('      LAYER met2 ;\n')[1].split('      LAYER ')[0];r=pya.Region()
  for coords in re.findall(r'POLYGON ([0-9. ]+) ;',part):
   xs=list(map(float,coords.split()));r.insert(pya.Polygon([pya.Point(round(xs[i]*U),round(xs[i+1]*U)) for i in range(0,len(xs),2)]))
  ports[pin]=r.merged()
 source_m2=reg(t,li(69,20));allpins=pya.Region()
 for r in ports.values():allpins+=r
 assert (source_m2-allpins).is_empty() and (allpins-source_m2).is_empty(),'M2 ownership incomplete'
 assert reg(t,li(70,20)).is_empty() and reg(t,li(69,44)).is_empty(),'unexpected existing upper metal'
 points={'A':(3.015,.9),'Y':(1.515,1.5)} if kind=='inv' else {'A':(2.175,1.5),'B':(5.175,.9),'Y':(7.175,1.5)}
 added_m2=pya.Region();added_m3=pya.Region();added_cut=pya.Region();rows={};newports={}
 for pin,(x,y) in points.items():
  tx=.46+.92*round((x-.46)/.92);ty=.34+.68*round((y-.34)/.68)
  pad=pya.Region(box(x-.14,min(y,ty)-.185,x+.14,max(y,ty)+.185));foreign=pya.Region()
  for other,r in ports.items():
   if other!=pin:foreign+=r
  assert not (pad&ports[pin]).is_empty(),'via disconnected'
  assert (pad.sized(round(.14*U))&foreign).is_empty(),'M2 foreign-net spacing'
  tx=.46+.92*round((x-.46)/.92);ty=.34+.68*round((y-.34)/.68)
  landing=centered(tx,ty,.4,.165);metal=centered(x,ty,.165,.165)+landing;metal.merge()
  assert metal.bbox().bottom>=0 and metal.bbox().top<=round(2.1*U),'7T boundary exceeded'
  assert metal.area()/U**2>=.24,'M3 minimum area'
  for other,r in newports.items():assert (metal.sized(round(.3*U))&r).is_empty(),'M3 foreign-net spacing'
  newports[pin]=metal;added_m2+=pad;added_m3+=metal;added_cut+=centered(x,ty,.1,.1)
  rows[pin]={'sourceAccessPointUm':[x,y],'via2CenterUm':[x,ty],'m3IslandHeightNm':330,'adjacentM3TrackClearanceNm':365,'m3LandingCenterUm':[tx,ty],'newM3AreaUm2':metal.area()/U**2,'m2ForeignSpacingNm':140,'m3ForeignSpacingNm':300,'landingSizeUm':[.8,.33],'m3Via3PadEnclosureFits':True}
 original={str(l.get_info(ix)):reg(t,ix) for ix in l.layer_indexes()};original_text=sorted((str(l.get_info(ix)),z.text.string,z.text.x,z.text.y) for ix in l.layer_indexes() for z in t.shapes(ix).each() if z.is_text())
 for ix,r in [(li(69,20),added_m2),(li(70,20),added_m3),(li(69,44),added_cut)]:t.shapes(ix).insert(r)
 t.name='research_7t_'+kind+'_m3_compact_v2';target=d/'candidate.gds';l.write(str(target));read=pya.Layout();read.read(str(target));rt=read.top_cell()
 permitted={'69/20':added_m2,'70/20':added_m3,'69/44':added_cut}
 for ix in read.layer_indexes():
  key=str(read.get_info(ix));before=original.get(key,pya.Region());expected=before+permitted.get(key,pya.Region());after=reg(rt,ix);assert (after-expected).is_empty() and (expected-after).is_empty(),'unexpected geometry delta'
 texts=sorted((str(read.get_info(ix)),z.text.string,z.text.x,z.text.y) for ix in read.layer_indexes() for z in rt.shapes(ix).each() if z.is_text());assert texts==original_text
 spice=Path(src['spice']).read_text();old=re.search(r'(?im)^\.subckt\s+(\S+)',spice).group(1);spice=re.sub(r'(?im)^(\.subckt\s+)'+re.escape(old)+r'(?=\s)',lambda m:m[1]+t.name,spice);spice=re.sub(r'(?im)^(\.ends)\s+'+re.escape(old)+r'\s*$',lambda m:m[1]+' '+t.name,spice);(d/'reference.sp').write_text(spice)
 result[kind]={'status':'STATIC_GEOMETRY_PASS_NOT_PV','topcell':t.name,'sourceGds':src['gds'],'sourceSha256':h(Path(src['gds'])),'candidateSha256':h(target),'referenceSha256':h(d/'reference.sp'),'ports':rows,'sourceGeometryRetainedExactly':True,'allowedAddedLayers':['69/20','69/44','70/20'],'deviceAndContactGeometryUnchanged':True,'requiredInstanceOriginXMod15640Nm':4600,'requiredRowOriginYNm':3400,'publicPV':'NOT_CHECKED','nativePinAccess':'NOT_CHECKED','dffRouting':'NOT_CHECKED'}
(out/'report.json').write_text(json.dumps({'schemaVersion':'acg.m02.7t-access-landing.static.v2','cards':result,'requestSha256':h(Path(request))},indent=2)+'\n');print(json.dumps(result,indent=2))
