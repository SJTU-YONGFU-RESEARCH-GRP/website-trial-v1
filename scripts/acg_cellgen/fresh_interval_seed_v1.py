"""Deterministic actual-row interval seed for both fresh branches.

Native mutation is bounded by its caller. Native check_placement, graph/PG checks
and serialized readback remain mandatory after applying this geometric seed.
"""
import math
MAX_X,MAX_Y=516000,272000

def allocate(data):
 rows=data['rows'];sw=rows[0]['siteWidth'];sh=rows[0]['siteHeight']
 if any(r['siteWidth']!=sw or r['siteHeight']!=sh or r['orient']!='R0' for r in rows):raise ValueError('unsupported row/site/orientation')
 intervals={r['bbox'][1]:[] for r in rows}
 row_origins={r['bbox'][1]:r['bbox'][0] for r in rows}
 for a,y,b,d in data['freeIntervals']:
  if d-y!=sh:raise ValueError('free interval height differs')
  intervals[y].append((a,b))
 for v in intervals.values():v.sort()
 cx=(data['core'][0]+data['core'][2])//2;cy=(data['core'][1]+data['core'][3])//2
 cells=sorted([i for i in data['instances'] if not i['fixed']],key=lambda i:(-i['width']*i['height'],abs(i['bbox'][0]-cx)+abs(i['bbox'][1]-cy),i['name']))
 assignments=[];failures=[];candidates=0
 for i in cells:
  ox,oy=i['bbox'][:2];w=i['width'];best=None
  if i['height']!=sh or w%sw:raise ValueError('unsupported actual cell dimensions')
  for y in sorted(intervals,key=lambda y:(abs(y-oy),y)):
   dy=abs(y-oy)
   if dy>MAX_Y or (best is not None and dy>best[0]):break
   for index,(a,b) in enumerate(intervals[y]):
    candidates+=1
    origin=row_origins[y]
    lo=origin+math.ceil((max(a,ox-MAX_X)-origin)/sw)*sw;hi=origin+math.floor((min(b-w,ox+MAX_X)-origin)/sw)*sw
    if lo>hi:continue
    x=max(lo,min(hi,origin+((ox-origin+sw//2)//sw)*sw))
    key=(abs(x-ox)+dy,dy,abs(x-ox),y,x,index)
    if best is None or key<best:best=key
  if best is None:
   failures.append(i['name']);continue
  distance,dy,dx,y,x,index=best;a,b=intervals[y].pop(index)
  intervals[y][index:index]=([(a,x)] if a<x else [])+([(x+w,b)] if x+w<b else [])
  assignments.append(dict(name=i['name'],master=i['master'],oldBbox=i['bbox'],bbox=[x,y,x+w,y+sh],orient='R0',dxDbu=x-ox,dyDbu=y-oy))
 return dict(assignments=assignments,failures=failures,candidateIntervals=candidates)

def verify(data,seed):
 source={i['name']:i for i in data['instances'] if not i['fixed']}
 if seed['failures'] or set(source)!={a['name'] for a in seed['assignments']}:raise ValueError('incomplete source coverage or failures')
 if len(seed['assignments'])!=len({a['name'] for a in seed['assignments']}):raise ValueError('duplicate assignment')
 validrows={r['bbox'][1]:r for r in data['rows']};actual={}
 for a in seed['assignments']:
  i=source[a['name']];x,y,b,d=a['bbox'];r=validrows[y];rx,ry,rb,rd=r['bbox']
  if a['master']!=i['master'] or a['oldBbox']!=i['bbox'] or b-x!=i['width'] or d-y!=i['height'] or a['orient']!='R0':raise ValueError('source/master/geometry changed')
  if not(rx<=x<b<=rb and ry==y and d==rd and (x-rx)%r['siteWidth']==0):raise ValueError('outside actual row/site')
  dx=x-i['bbox'][0];dy=y-i['bbox'][1]
  if a['dxDbu']!=dx or a['dyDbu']!=dy:raise ValueError('reported displacement differs')
  if abs(dx)>MAX_X or abs(dy)>MAX_Y:raise ValueError('displacement exceeded')
  if not any(yy==y and aa<=x and b<=bb and dd==d for aa,yy,bb,dd in data['freeIntervals']):raise ValueError('outside actual unobstructed interval')
  actual.setdefault(y,[]).append((x,b,a['name']))
 for y,cells in actual.items():
  cells.sort()
  if any(a[1]>b[0] for a,b in zip(cells,cells[1:])):raise ValueError('overlap')
 return dict(checked=len(seed['assignments']),allSourceAssigned=set(source)=={a['name'] for a in seed['assignments']},allNonoverlap=True,exactSourceGeometry=True,exactRowsGridOrientation=True,maxAbsDxDbu=max((abs(a['bbox'][0]-source[a['name']]['bbox'][0]) for a in seed['assignments']),default=0),maxAbsDyDbu=max((abs(a['bbox'][1]-source[a['name']]['bbox'][1]) for a in seed['assignments']),default=0))



POLICY = dict(schemaVersion='acg.fresh-interval-seed.v1',
    order='descending actual area, distance of lower-left to core center, name',
    choice='minimum Manhattan origin; dy,dx,y,x,interval-index ties',
    rowGrid='actual row origin; ceiling and floor interval endpoints',
    obstacles='actual fixed instances and hard placement blockages',
    allowedOrientation='R0',maxDisplacementUm=[516,272],
    graphChanges=False,masterGeometryChanges=False)


def snapshot(block):
    if block.getDbUnitsPerMicron()!=1000:raise ValueError('reviewed interval bounds require1000DBU/um')
    def box(r):return [r.xMin(),r.yMin(),r.xMax(),r.yMax()]
    rows=sorted([dict(name=r.getName(),site=r.getSite().getName(),siteWidth=r.getSite().getWidth(),siteHeight=r.getSite().getHeight(),bbox=box(r.getBBox()),orient=str(r.getOrient()),spacing=r.getSpacing(),siteCount=r.getSiteCount()) for r in block.getRows()],key=lambda r:(r['bbox'][1],r['name']))
    instances=[dict(name=i.getName(),master=i.getMaster().getName(),bbox=box(i.getBBox()),width=i.getMaster().getWidth(),height=i.getMaster().getHeight(),fixed=i.isFixed(),status=str(i.getPlacementStatus()),orient=str(i.getOrient())) for i in block.getInsts()]
    obstacles=[i for i in instances if i['fixed']]+[dict(bbox=box(b.getBBox()),soft=b.isSoft()) for b in block.getBlockages()]
    free=[]
    for r in rows:
        x,y,b,d=r['bbox'];cuts=[]
        for o in obstacles:
            if o.get('soft'):continue
            a,yy,bb,dd=o['bbox']
            if yy<d and dd>y and a<b and bb>x:cuts.append((max(a,x),min(bb,b)))
        cursor=x
        for a,bb in sorted(cuts):
            if cursor<a:free.append([cursor,y,a,d])
            cursor=max(cursor,bb)
        if cursor<b:free.append([cursor,y,b,d])
    return dict(rows=rows,instances=instances,freeIntervals=free,core=box(block.getCoreArea()))


def apply(block):
    before=snapshot(block);allocation=allocate(before);verification=verify(before,allocation)
    actual={i.getName():i for i in block.getInsts()}
    for a in allocation['assignments']:
        i=actual[a['name']]
        if i.isFixed() or i.getMaster().getName()!=a['master']:raise ValueError('native source ownership differs')
        i.setLocation(a['bbox'][0],a['bbox'][1]);i.setPlacementStatus('PLACED')
    after=snapshot(block)
    if after['rows']!=before['rows'] or after['core']!=before['core'] or after['freeIntervals']!=before['freeIntervals']:raise ValueError('native row/obstacle geometry changed')
    record=dict(policy=POLICY,source=before,allocation=allocation,verification=verification)
    verify_final(record,after['instances'])
    expected={a['name']:a['bbox'] for a in allocation['assignments']}
    if any(i['bbox']!=expected[i['name']] for i in after['instances'] if not i['fixed']):raise ValueError('native did not apply exact seed')
    return record


def verify_final(record,instances):
    if record['policy']!=POLICY or verify(record['source'],record['allocation'])!=record['verification']:raise ValueError('seed policy/verification differs')
    source={i['name']:i for i in record['source']['instances']}
    if len(instances)!=len(source) or len({i['name'] for i in instances})!=len(source):raise ValueError('final cell coverage differs')
    for i in instances:
        if i['name'] not in source:raise ValueError('foreign final cell')
        old=source[i['name']];bb=i['bbox'];ob=old['bbox']
        if i['master']!=old['master'] or bb[2]-bb[0]!=old['width'] or bb[3]-bb[1]!=old['height'] or i['orient']!='R0':raise ValueError('final source geometry differs')
        if old['fixed']:
            if bb!=ob or i['status']!=old['status']:raise ValueError('fixed source instance moved')
        elif abs(bb[0]-ob[0])>MAX_X or abs(bb[1]-ob[1])>MAX_Y:raise ValueError('final displacement from GPL exceeded')
    return True
