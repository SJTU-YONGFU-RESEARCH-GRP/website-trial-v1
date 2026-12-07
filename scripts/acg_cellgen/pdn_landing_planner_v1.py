"""Deterministic placed-PDN landing planner. Necessary geometric screen, not DRC."""
from collections import defaultdict

METALS = ("met1", "met2", "met3", "met4")
CUTS = ("via", "via2", "via3")
LAYERS = METALS + CUTS

def box(b):
    if not isinstance(b, (list, tuple)) or len(b) != 4 or any(type(x) is not int for x in b) or b[0] >= b[2] or b[1] >= b[3]:
        raise ValueError("box must be four integer DBUs with positive area")
    return tuple(b)

def connects(a, b):
    dx = min(a[2], b[2]) - max(a[0], b[0]); dy = min(a[3], b[3]) - max(a[1], b[1])
    return (dx > 0 and dy >= 0) or (dy > 0 and dx >= 0)

def near(a, b, spacing):
    return a[0] < b[2]+spacing and b[0] < a[2]+spacing and a[1] < b[3]+spacing and b[1] < a[3]+spacing

class SpatialIndex:
    """Coarse bins only narrow the candidate set; callers retain exact checks."""
    def __init__(self, size=10000):
        if type(size) is not int or size<=0: raise ValueError('invalid spatial bin size')
        self.size=size; self.bins=defaultdict(list); self.records=[]
    def _cells(self,b,margin=0):
        x0,y0,x1,y1=b; size=self.size
        for x in range((x0-margin)//size,(x1+margin)//size+1):
            for y in range((y0-margin)//size,(y1+margin)//size+1): yield x,y
    def add(self,record):
        i=len(self.records); self.records.append(record)
        for x,y in self._cells(record['box']): self.bins[(record['layer'],x,y)].append(i)
    def query(self,layer,b,margin):
        hits=set()
        for x,y in self._cells(b,margin): hits.update(self.bins.get((layer,x,y),()))
        return (self.records[i] for i in sorted(hits))

def place_shape(shape, center, net):
    layer = shape.get("layer"); rel = box(shape.get("box"))
    if layer not in LAYERS: raise ValueError("unsupported layer")
    x,y = center
    return {"layer":layer, "box":(rel[0]+x,rel[1]+y,rel[2]+x,rel[3]+y), "net":net, "purpose":shape.get("purpose", "")}

def plan(request):
    if request.get("schema") != "acg.pdn-landing-planner.v1" or request.get("placementStatus") != "PLACED": raise ValueError("placed geometry required")
    if not request.get("geometryDigest") or not request.get("technologyDigest"): raise ValueError("geometry and technology bindings required")
    nets=request.get("nets"); spacing=request.get("spacing"); shapes=request.get("template"); obstacles=request.get("obstacles"); candidates=request.get("candidates")
    if not isinstance(nets,list) or not nets or len(set(nets)) != len(nets) or any(not isinstance(n,str) or not n for n in nets): raise ValueError("invalid nets")
    if not isinstance(spacing,dict) or set(spacing) != set(LAYERS) or any(type(v) is not int or v < 0 for v in spacing.values()): raise ValueError("invalid spacing")
    if not isinstance(shapes,list) or not shapes or not isinstance(obstacles,list) or not isinstance(candidates,list): raise ValueError("missing geometry")
    checked=SpatialIndex(request.get("spatialBinSize",10000))
    for o in obstacles:
        layer=o.get("layer"); own=o.get("net")
        if layer not in LAYERS+('mcon',) or (own is not None and (not isinstance(own,str) or not own)): raise ValueError("invalid obstacle")
        checked.add({"layer":layer,"box":box(o.get("box")),"net":own})
    area=request.get("minMet3RectArea")
    if type(area) is not int or area <= 0: raise ValueError("positive met3 area bound required")
    minimum=request.get("endpointMinOverlap")
    if type(minimum) is not int or minimum <= 0: raise ValueError("positive endpoint overlap required")
    def endpoint(a,b):
        return min(a[2],b[2])-max(a[0],b[0]) >= minimum and min(a[3],b[3])-max(a[1],b[1]) >= minimum
    seeds=request.get("seeds",[]); stripes=request.get("stripes",[])
    for records,layer in ((seeds,"met1"),(stripes,"met4")):
        if not isinstance(records,list): raise ValueError("invalid endpoints")
        for record in records:
            if record.get("net") not in nets or record.get("layer") != layer: raise ValueError("invalid endpoint owner/layer")
            box(record.get("box"))
    seed_index=SpatialIndex(request.get("spatialBinSize",10000)); stripe_index=SpatialIndex(request.get("spatialBinSize",10000))
    for item in seeds: seed_index.add(item)
    for item in stripes: stripe_index.add(item)
    selected=[]; rejected=[]
    canonical=[]
    for c in candidates:
        xy=c.get("center"); net=c.get("net")
        if net not in nets or not isinstance(xy,(list,tuple)) or len(xy)!=2 or any(type(v) is not int for v in xy): raise ValueError("invalid candidate")
        canonical.append((net,xy[0],xy[1]))
    if len(set(canonical))!=len(canonical): raise ValueError("duplicate site")
    for net,x,y in sorted(canonical):
        actual=[place_shape(v,(x,y),net) for v in shapes]
        by=defaultdict(list)
        for a in actual: by[a["layer"]].append(a["box"])
        # Each tech via cut must have positive-area enclosure on adjacent metals.
        valid=True
        for i,cut in enumerate(CUTS):
            if not by[cut]: valid=False; continue
            for c in by[cut]:
                for metal in METALS[i:i+2]:
                    if not any(m[0]<=c[0] and m[1]<=c[1] and m[2]>=c[2] and m[3]>=c[3] for m in by[metal]): valid=False
        if any(not by[m] for m in METALS): valid=False
        if not any((b[2]-b[0])*(b[3]-b[1])>=area for b in by['met3']): valid=False
        # Build actual material graph: same-layer shared edges connect; cuts
        # require positive overlap and link only their adjacent metal layers.
        nodes=[(a['layer'],a['box']) for a in actual]
        reached={i for i,(layer,b) in enumerate(nodes) if layer=='met1' and any(endpoint(b,box(a['box'])) for a in seed_index.query('met1',b,0) if a['net']==net)}
        pending=list(reached)
        while pending:
            i=pending.pop(); li,bi=nodes[i]
            for j,(lj,bj) in enumerate(nodes):
                if j in reached: continue
                same=li==lj and li in METALS and connects(bi,bj)
                inter=any({li,lj}=={cut,METALS[k]} or {li,lj}=={cut,METALS[k+1]} for k,cut in enumerate(CUTS))
                dx=min(bi[2],bj[2])-max(bi[0],bj[0]); dy=min(bi[3],bj[3])-max(bi[1],bj[1])
                if same or (inter and dx>0 and dy>0): reached.add(j); pending.append(j)
        if not reached or len(reached)!=len(nodes): valid=False
        if not any(i in reached and layer=='met4' and endpoint(b,box(a['box'])) for i,(layer,b) in enumerate(nodes) for a in stripe_index.query('met4',b,0) if a['net']==net): valid=False
        if not valid: rejected.append({'net':net,'center':[x,y],'reason':'disconnected_or_incomplete_stack'}); continue
        conflict=False
        for a in actual:
            if a['layer']=='met1':
                b=a['box']
                for o in checked.query('mcon',b,0):
                    c=o['box']
                    if o['net']!=net and min(b[2],c[2])>max(b[0],c[0]) and min(b[3],c[3])>max(b[1],c[1]): conflict=True; break
            if conflict: break
            for o in checked.query(a["layer"],a["box"],spacing[a["layer"]]):
                if a['layer'] != o['layer']: continue
                if a['layer'] in METALS and o['net']==net: continue
                if (a['layer'] in METALS and connects(a['box'],o['box'])) or near(a['box'],o['box'],spacing[a['layer']]): conflict=True; break
            if conflict: break
        if conflict: rejected.append({'net':net,'center':[x,y],'reason':'obstacle_clearance'}); continue
        selected.append({'net':net,'center':[x,y],'shapes':actual})
        for a in actual: checked.add(a)
    return {'schema':'acg.pdn-landing-ledger.v1','geometryDigest':request['geometryDigest'],'technologyDigest':request['technologyDigest'],'selected':selected,'rejected':rejected,'netsWithoutSelection':[n for n in nets if not any(s['net']==n for s in selected)],'qualification':'necessary_screen_only'}
