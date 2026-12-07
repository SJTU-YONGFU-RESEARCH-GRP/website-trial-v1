# KLayout: -b -r SCRIPT -rd request=TRUSTED.json. Static shape routing only.
# No solver, no randomized orders; physical qualification requires full independent PV.
import pya,json,hashlib,re,heapq,time
from pathlib import Path
cfg=json.loads(Path(request).read_text());out=Path(cfg['output']);out.mkdir()
h=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
refs={str(Path(request).resolve()):h(request),str(Path(__file__).resolve()):h(__file__)}
def load(p):
 p=Path(p);refs[str(p)]=h(p);return json.loads(p.read_text())
p=load(cfg['plan']);cards=Path(cfg['cards']);meta=load(cards/'report.json');ap=load(cfg['pinAccessReceipt']);access=load(cards/'access-lef-receipt.json');order=load(cfg['order'])['order']
for receipt in (ap,access):
 assert receipt['status']=='PASS'
 for path,digest in receipt['inputs'].items():assert h(path)==digest
assert len(order)==21 and set(order)=={i['instance'] for i in p['instances']}
by={i['instance']:i for i in p['instances']};U=4;ROW=(3400,5500);YS=(3740,4420,5100)
def box(x1,y1,x2,y2):return pya.Box(*(round(v*U) for v in (x1,y1,x2,y2)))
def rect(x,y,hx,hy):return pya.Region(box(x-hx,y-hy,x+hx,y+hy))
def metal(a,b):return pya.Region(box(min(a[0],b[0])-150,min(a[1],b[1])-150,max(a[0],b[0])+150,max(a[1],b[1])+150))
def empty():return pya.Region()
shapes={};terms={};insts=[]
for idx,name in enumerate(order):
 inst=by[name];kind=inst['kind'];d=cards/kind;pv=load(d/'pv-receipt.json');assert pv['status']=='PASS';assert h(d/'candidate.gds')==meta['cards'][kind]['candidateSha256']
 lef=d/'access.lef';refs[str(lef)]=h(lef);text=lef.read_text();ox=4600+15640*idx;insts.append({**inst,'originNm':[ox,3400],'master':meta['cards'][kind]['topcell']})
 for pin,net in inst['ports'].items():
  if pin in ('VDD','VSS'):continue
  block=re.search(r'  PIN '+pin+r'\n.*?  END '+pin+r'\n',text,re.S)[0];assert 'LAYER met3 ;' in block
  region=empty()
  for coord in re.findall(r'POLYGON ([0-9. ]+) ;',block):
   v=list(map(float,coord.split()));region.insert(pya.Polygon([pya.Point(round((ox+1000*v[j])*U),round((3400+1000*v[j+1])*U)) for j in range(0,len(v),2)]))
  shapes.setdefault(net,empty());shapes[net]+=region
  dx,dy=meta['cards'][kind]['ports'][pin]['m3LandingCenterUm'];pt=(ox+round(dx*1000),3400+round(dy*1000));assert pt[1] in YS and (pt[0]-460)%920==0
  terms.setdefault(net,[]).append({'instance':name,'pin':pin,'pointNm':pt})
XS=tuple(range(460,insts[-1]['originNm'][0]+15640,920));XI={x:i for i,x in enumerate(XS)};YI={y:i for i,y in enumerate(YS)}
intervals={n:(min(t['pointNm'][0] for t in ts),max(t['pointNm'][0] for t in ts)) for n,ts in terms.items()};xs=sorted({x for v in intervals.values() for x in v});cuts=[]
for a,b in zip(xs,xs[1:]):
 active=[n for n,(lo,hi) in intervals.items() if lo<=a and hi>=b];cuts.append({'xRangeNm':[a,b],'nets':active,'cutwidth':len(active)})
occupied={0:{},1:{}};cut_regions={};results=[];started=time.monotonic();MAX_SECONDS=90;MAX_EXPANSIONS=12000
net_order=sorted(terms,key=lambda n:(-(intervals[n][1]-intervals[n][0]),n))
for net in net_order:
 foreign={0:empty(),1:empty()}
 for n,r in shapes.items():
  if n!=net:foreign[0]+=r
 for layer in (0,1):
  for n,r in occupied[layer].items():
   if n!=net:foreign[layer]+=r
  foreign[layer]=foreign[layer].sized(300*U).merged()
 cache={}
 def legal(region,layer):return region.bbox().bottom>=ROW[0]*U and region.bbox().top<=ROW[1]*U and (region&foreign[layer]).is_empty()
 def xy(node):return XS[node[0]],YS[node[1]]
 def edge(a,b):
  key=tuple(sorted((a,b)))
  if key in cache:return cache[key]
  if a[2]!=b[2]:
   x,y=xy(a);r0=rect(x,y,190,160);r1=rect(x,y,165,165);ok=legal(r0,0) and legal(r1,1)
  else:ok=legal(metal(xy(a),xy(b)),a[2])
  cache[key]=ok;return ok
 tree={(XI[terms[net][0]['pointNm'][0]],YI[terms[net][0]['pointNm'][1]],0)};paths=[];failure=None;expanded=0
 for term in terms[net][1:]:
  point=term['pointNm'];start=(XI[point[0]],YI[point[1]],0);queue=[(0,0,start)];cost={start:0};parent={};end=None
  while queue:
   _,g,node=heapq.heappop(queue)
   if g!=cost[node]:continue
   if node in tree:end=node;break
   expanded+=1
   if expanded>MAX_EXPANSIONS or time.monotonic()-started>MAX_SECONDS:failure='STATIC_BUDGET_EXCEEDED';break
   i,j,layer=node;neighbors=[]
   for ni,nj in ((i-1,j),(i+1,j),(i,j-1),(i,j+1)):
    if 0<=ni<len(XS) and 0<=nj<len(YS):neighbors.append((ni,nj,layer))
   neighbors.append((i,j,1-layer))
   for nxt in neighbors:
    if not edge(node,nxt):continue
    step=800 if layer!=nxt[2] else (920 if i!=nxt[0] else 680)
    if layer==0 and i!=nxt[0]:step+=100
    if layer==1 and j!=nxt[1]:step+=500
    ng=g+step
    if ng>=cost.get(nxt,10**20):continue
    cost[nxt]=ng;parent[nxt]=node;heuristic=min(abs(nxt[0]-t[0])*920+abs(nxt[1]-t[1])*680 for t in tree);heapq.heappush(queue,(ng+heuristic,ng,nxt))
  if end is None:failure=failure or 'NO_CONSTRUCTIVE_PATH_ON_FIXED_GRID';break
  path=[end]
  while path[-1]!=start:path.append(parent[path[-1]])
  paths.append(path);tree.update(path)
 if failure:results.append({'net':net,'status':failure,'expanded':expanded,'terminalCount':len(terms[net]),'partialPaths':len(paths)});break
 for layer in (0,1):occupied[layer][net]=empty()
 cuts_net=empty()
 for path in paths:
  for a,b in zip(path,path[1:]):
   if a[2]==b[2]:occupied[a[2]][net]+=metal(xy(a),xy(b))
   else:
    x,y=xy(a);occupied[0][net]+=rect(x,y,190,160);occupied[1][net]+=rect(x,y,165,165);cuts_net+=rect(x,y,100,100)
 cut_regions[net]=cuts_net;results.append({'net':net,'status':'STATIC_PATH_FOUND','expanded':expanded,'terminalCount':len(terms[net]),'paths':[[{'layer':'met'+str(n[2]+3),'pointNm':xy(n)} for n in path] for path in paths]})
checks=[]
for layer in (0,1):
 nets=list(occupied[layer])
 for i,n in enumerate(nets):
  for other in nets[i+1:]:assert (occupied[layer][n].sized(300*U)&occupied[layer][other]).is_empty(),'foreign routed metal spacing'
  for other,r in shapes.items():
   if layer==0 and n!=other:assert (occupied[layer][n].sized(300*U)&r).is_empty(),'foreign pin spacing'
  component_region=occupied[layer][n]+(shapes[n] if layer==0 else empty())
  for poly in component_region.merged().each():
   if poly.area()<240000*U*U:checks.append({'layer':'met'+str(layer+3),'net':n,'rule':'MIN_AREA_0.24_UM2','areaNm2':poly.area()/U**2})
layout=pya.Layout();layout.dbu=.00025;top=layout.create_cell('research_7t_dff_reset_static_segments_v1')
for inst in insts:
 src=cards/inst['kind']/'candidate.gds';refs[str(src)]=h(src);one=pya.Layout();one.read(str(src));source=one.top_cell();tr=pya.Trans(inst['originNm'][0]*U,inst['originNm'][1]*U)
 for ix in one.layer_indexes():
  dst=layout.layer(one.get_info(ix))
  for shape in source.shapes(ix).each():
   if shape.is_text():top.shapes(dst).insert(shape.text.transformed(tr))
   else:top.shapes(dst).insert((shape.box if shape.is_box() else shape.polygon).transformed(tr))
for layer in (0,1):
 for r in occupied[layer].values():top.shapes(layout.layer(70+layer,20)).insert(r)
for r in cut_regions.values():top.shapes(layout.layer(70,44)).insert(r)
layout.write(str(out/'static-partial.gds'))
for path,digest in refs.items():assert h(path)==digest,'input drift '+path
complete=len(results)==len(terms) and all(r['status']=='STATIC_PATH_FOUND' for r in results)
report={'schemaVersion':'acg.m02.7t-segmented-static.v2','status':'STATIC_CHANNELS_FOUND_NOT_QUALIFIED' if complete and not checks else 'STATIC_BLOCKED','inputs':refs,'instances':insts,'terminals':terms,'peakPinCoordinateCutwidth':max(r['cutwidth'] for r in cuts),'cuts':cuts,'routingGrid':{'xOffsetNm':460,'xPitchNm':920,'yNm':YS,'widthNm':300,'spacingNm':300,'via3M3PadNm':[380,320],'via3M4PadNm':[330,330],'rowYNm':ROW,'M4NonpreferredHorizontalExplicit':True},'netOrder':net_order,'results':results,'minAreaFailures':checks,'elapsedSeconds':round(time.monotonic()-started,3),'externalPorts':'NOT_CHECKED','supplyContinuity':'NOT_CHECKED','nativeRoutingAllowed':False,'publicPV':'NOT_CHECKED','partialGds':{'path':str(out/'static-partial.gds'),'sha256':h(out/'static-partial.gds')},'limits':{'maxSeconds':MAX_SECONDS,'maxExpandedPerNet':MAX_EXPANSIONS,'nativeJobsStarted':0}}
(out/'report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({k:report[k] for k in ('status','peakPinCoordinateCutwidth','elapsedSeconds','minAreaFailures')},indent=2));print([(r['net'],r['status']) for r in results])
