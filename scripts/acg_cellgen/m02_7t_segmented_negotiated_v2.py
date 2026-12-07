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
by={i['instance']:i for i in p['instances']};U=4;ROW=(3400,5500);YS=(3550,3570,3740,4150,4420,4750,5100,5330,5350)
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
occupied={0:{},1:{}};cut_regions={};results=[];started=time.monotonic();MAX_SECONDS=75;MAX_EXPANSIONS=12000;MAX_PASSES=12
history={};passes=[];paths_by_net={};all_edges={};failure=None;conflict_degree={n:0 for n in terms}
def xy(node):return XS[node[0]],YS[node[1]]
def edge_regions(a,b):
 if a[2]==b[2]:return {a[2]:metal(xy(a),xy(b))}
 x,y=xy(a);return {0:rect(x,y,190,160),1:rect(x,y,165,165)}
def edgekey(a,b):return tuple(sorted((a,b)))
def conflict_pairs():
 rows=[]
 for layer in (0,1):
  names=list(occupied[layer])
  for k,n in enumerate(names):
   for other in names[k+1:]:
    area=occupied[layer][n].sized(300*U)&occupied[layer][other]
    if not area.is_empty():rows.append({'layer':layer+3,'nets':[n,other],'expandedIntersectionBBoxNm':[v/U for v in (area.bbox().left,area.bbox().bottom,area.bbox().right,area.bbox().top)]})
 return rows
for iteration in range(MAX_PASSES):
 net_order=sorted(terms,key=lambda n:(-conflict_degree[n],-(intervals[n][1]-intervals[n][0]),n));expanded_total=0
 for net in net_order:
  for layer in (0,1):occupied[layer].pop(net,None)
  foreign=empty()
  for n,r in shapes.items():
   if n!=net:foreign+=r
  foreign=foreign.sized(300*U).merged();cache={};own_edges=[];paths=[]
  obstacles={layer:{n:r.sized(300*U).merged() for n,r in occupied[layer].items()} for layer in (0,1)}
  def price(a,b):
   key=edgekey(a,b)
   if key in cache:return cache[key]
   regions=edge_regions(a,b)
   horizontal=a[0]!=b[0] and a[2]==b[2]
   allowed=(3740,4420,5100) if a[2]==0 else (3550,4150,4750,5350)
   if horizontal and xy(a)[1] not in allowed:cache[key]=None;return None
   if any(r.bbox().bottom<ROW[0]*U or r.bbox().top>ROW[1]*U for r in regions.values()) or (0 in regions and not (regions[0]&foreign).is_empty()):cache[key]=None;return None
   collisions={n for layer,r in regions.items() for n,obstacle in obstacles[layer].items() if not (r&obstacle).is_empty()}
   base=800 if a[2]!=b[2] else (920 if a[0]!=b[0] else abs(xy(a)[1]-xy(b)[1]))
   if a[2]==b[2]==0 and a[0]!=b[0]:base+=100
   if a[2]==b[2]==1 and a[1]!=b[1]:base+=500
   answer=base+len(collisions)*(10000+iteration*3000)+history.get(key,0)*2500;cache[key]=answer;return answer
  tree={(XI[terms[net][0]['pointNm'][0]],YI[terms[net][0]['pointNm'][1]],0)};expanded=0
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
     step=price(node,nxt)
     if step is None:continue
     ng=g+step
     if ng>=cost.get(nxt,10**20):continue
     cost[nxt]=ng;parent[nxt]=node;heuristic=min(abs(nxt[0]-t[0])*920+abs(YS[nxt[1]]-YS[t[1]]) for t in tree);heapq.heappush(queue,(ng+heuristic,ng,nxt))
   if end is None:failure=failure or 'NO_PATH_WITH_IMMUTABLE_PIN_OBSTACLES';break
   path=[end]
   while path[-1]!=start:path.append(parent[path[-1]])
   paths.append(path);tree.update(path)
  expanded_total+=expanded
  for layer in (0,1):occupied[layer][net]=empty()
  cuts_net=empty()
  for path in paths:
   for a,b in zip(path,path[1:]):
    for layer,r in edge_regions(a,b).items():occupied[layer][net]+=r
    own_edges.append((a,b))
    if a[2]!=b[2]:x,y=xy(a);cuts_net+=rect(x,y,100,100)
  cut_regions[net]=cuts_net;paths_by_net[net]=paths;all_edges[net]=own_edges
  if failure:break
 conflicts=conflict_pairs();passes.append({'pass':iteration+1,'conflicts':conflicts,'expanded':expanded_total,'elapsedSeconds':round(time.monotonic()-started,3),'failure':failure})
 print('pass',iteration+1,'conflicts',len(conflicts),'expanded',expanded_total,'seconds',passes[-1]['elapsedSeconds'],flush=True)
 if failure or not conflicts:break
 conflict_degree={n:sum(n in c['nets'] for c in conflicts) for n in terms}
 for net,edges in all_edges.items():
  for a,b in edges:
   key=edgekey(a,b);regions=edge_regions(a,b)
   if any(not (r.sized(300*U)&other).is_empty() for layer,r in regions.items() for n,other in occupied[layer].items() if n!=net):history[key]=history.get(key,0)+1
for net,paths in paths_by_net.items():results.append({'net':net,'status':'STATIC_PATH_FOUND','terminalCount':len(terms[net]),'paths':[[{'layer':'met'+str(n[2]+3),'pointNm':xy(n)} for n in path] for path in paths]})
checks=[]
for layer in (0,1):
 for n,r in occupied[layer].items():
  if layer==0:
   for other,pin in shapes.items():
    if n!=other:assert (r.sized(300*U)&pin).is_empty(),'immutable pin spacing violated'
  component_region=r+(shapes[n] if layer==0 else empty())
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
complete=not failure and not conflicts and len(results)==len(terms)
report={'schemaVersion':'acg.m02.7t-segmented-negotiated.v2','status':'STATIC_CHANNELS_FOUND_NOT_QUALIFIED' if complete and not checks else 'STATIC_BLOCKED','inputs':refs,'instances':insts,'terminals':terms,'peakPinCoordinateCutwidth':max(r['cutwidth'] for r in cuts),'cuts':cuts,'routingGrid':{'xOffsetNm':460,'xPitchNm':920,'yNm':YS,'widthNm':300,'spacingNm':300,'via3M3PadNm':[380,320],'via3M4PadNm':[330,330],'rowYNm':ROW,'M4NonpreferredHorizontalExplicit':True,'horizontalCentersNm':{'met3':[3740,4420,5100],'met4':[3550,4150,4750,5350]},'edgeViaCentersInnerOffsetNm':20},'negotiationPasses':passes,'finalConflicts':conflicts,'failure':failure,'netOrder':net_order,'results':results,'minAreaFailures':checks,'elapsedSeconds':round(time.monotonic()-started,3),'externalPorts':'NOT_CHECKED','supplyContinuity':'NOT_CHECKED','nativeRoutingAllowed':False,'publicPV':'NOT_CHECKED','partialGds':{'path':str(out/'static-partial.gds'),'sha256':h(out/'static-partial.gds')},'limits':{'maxPasses':MAX_PASSES,'maxSeconds':MAX_SECONDS,'maxExpandedPerNet':MAX_EXPANSIONS,'nativeJobsStarted':0}}
(out/'report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({k:report[k] for k in ('status','peakPinCoordinateCutwidth','elapsedSeconds','minAreaFailures')},indent=2));print([(r['net'],r['status']) for r in results])
