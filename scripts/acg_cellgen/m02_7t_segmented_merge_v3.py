# KLayout exact union of qualified source cards + explicit static paths + PG bridges.
import pya,json,hashlib,re
from pathlib import Path
cfg=json.loads(Path(request).read_text());w=Path(cfg['work']);report=json.loads(Path(cfg['report']).read_text());cards=Path(cfg['cards']);U=4
h=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert report['status']=='STATIC_CHANNELS_FOUND_NOT_QUALIFIED' and not report['finalConflicts'] and not report['minAreaFailures']
for p,digest in report['inputs'].items():assert h(p)==digest
for p,digest in cfg['inputs'].items():assert h(p)==digest
layout=pya.Layout();layout.dbu=.00025;top=layout.create_cell(cfg['topcell']);expected={};route={0:{},1:{}};cutnets={};insts=report['instances']
def empty():return pya.Region()
def box(x1,y1,x2,y2):return pya.Box(*(round(v*U) for v in (x1,y1,x2,y2)))
def rect(x,y,hx,hy):return pya.Region(box(x-hx,y-hy,x+hx,y+hy))
def add(key,r):expected[key]=expected.get(key,empty())+r
for inst in insts:
 one=pya.Layout();one.read(str(cards/inst['kind']/'candidate.gds'));src=one.top_cell();assert one.dbu==layout.dbu and src.child_instances()==0
 tr=pya.Trans(inst['originNm'][0]*U,inst['originNm'][1]*U)
 for ix in one.layer_indexes():
  info=one.get_info(ix);reg=empty()
  for sh in src.shapes(ix).each():
   if not sh.is_text():reg.insert((sh.box if sh.is_box() else sh.polygon).transformed(tr))
  if not reg.is_empty():add((info.layer,info.datatype),reg)
for result in report['results']:
 net=result['net'];assert result['status']=='STATIC_PATH_FOUND'
 for layer in (0,1):route[layer][net]=empty()
 cutnets[net]=empty()
 for path in result['paths']:
  for a,b in zip(path,path[1:]):
   x,y=a['pointNm'];xx,yy=b['pointNm'];la=int(a['layer'][-1])-3;lb=int(b['layer'][-1])-3
   if la==lb:
    assert x==xx or y==yy;route[la][net]+=pya.Region(box(min(x,xx)-150,min(y,yy)-150,max(x,xx)+150,max(y,yy)+150))
   else:
    assert (x,y)==(xx,yy);route[0][net]+=rect(x,y,190,160);route[1][net]+=rect(x,y,165,165);cutnets[net]+=rect(x,y,100,100)
for layer in (0,1):
 for reg in route[layer].values():add((70+layer,20),reg)
for reg in cutnets.values():add((70,44),reg)
partial=pya.Layout();partial.read(cfg['staticGds']);assert partial.dbu==layout.dbu;pt=partial.top_cell();actual={}
for ix in partial.layer_indexes():
 info=partial.get_info(ix);reg=empty()
 for sh in pt.shapes(ix).each():
  if not sh.is_text():reg.insert(sh.box if sh.is_box() else sh.polygon)
 if not reg.is_empty():actual[(info.layer,info.datatype)]=reg
for key in set(expected)|set(actual):
 a=actual.get(key,empty());e=expected.get(key,empty());assert (a-e).is_empty() and (e-a).is_empty(),'static route/source union mismatch '+str(key)
pin_owned={n:empty() for n in report['terminals']}
for inst in insts:
 text=(cards/inst['kind']/'access.lef').read_text();ox,oy=inst['originNm']
 for pin,net in inst['ports'].items():
  if pin in ('VDD','VSS'):continue
  block=re.search(r'  PIN '+pin+r'\n.*?  END '+pin+r'\n',text,re.S)[0]
  for coord in re.findall(r'POLYGON ([0-9. ]+) ;',block):
   v=list(map(float,coord.split()));pin_owned[net].insert(pya.Polygon([pya.Point(round((ox+1000*v[j])*U),round((oy+1000*v[j+1])*U)) for j in range(0,len(v),2)]))
cleanup=[];closed={0:{},1:{}}
for layer in (0,1):
 owned={n:(r+(pin_owned[n] if layer==0 else empty())).merged() for n,r in route[layer].items()};union=empty()
 for r in owned.values():union+=r
 assert (union-expected[(70+layer,20)]).is_empty() and (expected[(70+layer,20)]-union).is_empty(),'net ownership must cover entire M3/M4 union'
 for net,r in owned.items():
  filled=r.sized(150*U).sized(-150*U).merged();assert (r-filled).is_empty(),'cleanup removed original geometry'
  patch=filled-r
  if not patch.is_empty():
   assert patch.bbox().bottom>=3400*U and patch.bbox().top<=5500*U
   for other,foreign in owned.items():
    if other!=net:assert (filled.sized(300*U)&foreign).is_empty(),'notch fill enters foreign keepout'
   cleanup.append({'net':net,'layer':layer+3,'addedAreaNm2':patch.area()/U**2,'bboxNm':[v/U for v in (patch.bbox().left,patch.bbox().bottom,patch.bbox().right,patch.bbox().top)]})
  closed[layer][net]=filled
 names=list(closed[layer]);union=empty()
 for k,n in enumerate(names):
  union+=closed[layer][n]
  for other in names[k+1:]:assert (closed[layer][n].sized(300*U)&closed[layer][other]).is_empty(),'filled net spacing'
 expected[(70+layer,20)]=union

bridges=[]
for left,right in zip(insts,insts[1:]):
 x0=left['originNm'][0]+left['widthNm'];x1=right['originNm'][0]+right['railStartNm'];assert x1>x0
 for net,y in (('VDD',5500),('VSS',3400)):
  r=pya.Region(box(x0-70,y-70,x1+70,y+70));add((68,20),r);bridges.append({'net':net,'boxNm':[x0-70,y-70,x1+70,y+70]})
for key,reg in expected.items():top.shapes(layout.layer(*key)).insert(reg)
rail=expected[(68,20)].merged();rails={}
for name,y in (('VDD',5500),('VSS',3400)):
 matches=[]
 for poly in rail.each():
  r=pya.Region(poly)
  if all(not (r&rect(i['originNm'][0]+i['widthNm']//2,y,1,1)).is_empty() for i in insts):matches.append(r)
 assert len(matches)==1,'supply must physically join all21 parents';rails[name]=matches[0]
assert (rails['VDD']&rails['VSS']).is_empty()
ports={}
for name in ('D','CLK',cfg['control'],'Q'):
 x,y=report['terminals'][name][0]['pointNm'];assert not (expected[(70,20)]&rect(x,y,1,1)).is_empty();ports[name]=[x,y];top.shapes(layout.layer(70,5)).insert(pya.Text(name,pya.Trans(x*U,y*U)))
for name,y in (('VDD',5500),('VSS',3400)):ports[name]=[7990,y];top.shapes(layout.layer(68,5)).insert(pya.Text(name,pya.Trans(7990*U,y*U)))
target=w/'candidate.gds';layout.write(str(target));read=pya.Layout();read.read(str(target));rt=read.top_cell();keys=set(expected);mismatches=[]
for ix in read.layer_indexes():
 info=read.get_info(ix);key=(info.layer,info.datatype);reg=empty()
 for sh in rt.shapes(ix).each():
  if not sh.is_text():reg.insert(sh.box if sh.is_box() else sh.polygon)
 if not reg.is_empty():
  keys.discard(key);e=expected.get(key,empty());extra=(reg-e).area();missing=(e-reg).area()
  if extra or missing:mismatches.append({'layer':key,'extraQuarterNm2':extra,'missingQuarterNm2':missing})
assert not keys and not mismatches,'candidate non-text geometry differs'
for p,digest in cfg['inputs'].items():assert h(p)==digest
result={'schemaVersion':'acg.m02.7t-segmented-assembly.v3','status':'ASSEMBLED_NOT_PV','inputs':cfg['inputs'],'topcell':cfg['topcell'],'kind':cfg['kind'],'candidateSha256':h(target),'referenceSha256':h(w/'reference.sp'),'exactStaticSourceUnion':True,'exactCandidateGeometryUnion':True,'mismatches':mismatches,'instances':len(insts),'mosCount':70,'signalNetCount':len(report['terminals']),'ports':ports,'supplyM1ContinuousAcrossAllParents':True,'supplyBridges':bridges,'sameNetNotchCleanup':cleanup,'cleanupPolicy':'150nm outward/inward closing per complete same-net M3/M4 ownership; no source geometry removed; pairwise foreign300nm keepouts rechecked','rowHeightNm':2100,'routing':'Explicit deterministic physical M3/M4 segments and via3 cuts; no native ACG or unconstrained detailed-route iterations.','publicPV':'NOT_CHECKED','characterization':'NOT_CHECKED','eligibleForFlow':False}
(w/'assembly-receipt.json').write_text(json.dumps(result,indent=2)+'\n');print('ASSEMBLED_NOT_PV exact union;21 instances70MOS24 signalnets6 named ports')
