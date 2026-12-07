"""Plan sampled sequential pin extensions on the source LEF's nanometre grid."""
from decimal import Decimal
from itertools import combinations
from pathlib import Path
import re
import sys
import pya

sys.path.insert(0,str(Path(__file__).resolve().parent))
from gds_source_frame import lef_geometry
from m02_buffer_placement import checked, load, read, ref, save
from pin_access_policy import box_at, separated


def plan(request_path, grid_path, output):
    req = read(request_path)
    grid = read(grid_path)
    if grid['request'] != ref(request_path) or grid['lef'] != req['lef']:
        raise ValueError('Window scan and request differ')
    proof = load(req['lefEvidence'])
    unit = Decimal(proof['dbuUm'])
    factor = Decimal('.001')/unit
    if factor != int(factor):
        raise ValueError('Non-integral grid scaling')
    factor = int(factor)
    text = checked(req['lef']).read_text()
    size = proof['compositeBoundary']['sizeDbu']
    layers = set(re.findall(r'^\s+LAYER (\w+) ;$',text,re.M))
    regions, ports = lef_geometry(text,req['master'],proof['pinDirections'],layers,unit,size)
    def region(box):
        return pya.Region(pya.Box(*(v*factor for v in box)))
    def wire(a,b):
        return [min(a[0],b[0])-70,min(a[1],b[1])-70,max(a[0],b[0])+70,max(a[1],b[1])+70]
    def options(pin, detours=False):
        own = ports[pin]['met1']
        reach = 4500 if pin=='GATE_N' and detours else 1500
        bounds = own.bbox().enlarged((reach+160)*factor)
        clip = pya.Region(bounds)
        blocked = ((regions['met1'] & clip)-own).sized(140*factor)
        upper = {name:(regions[layer] & clip).sized(gap*factor) for name,layer,gap in
                 [('M2','met2',140),('VIA1','via',170)]}
        anchors = []
        # Restrict attachment to a square fully inside a named source polygon.
        for shape in own.each():
            box = shape.bbox()
            lo = [(v+factor-1)//factor+70 for v in (box.left,box.bottom)]
            hi = [v//factor-70 for v in (box.right,box.top)]
            if all(l<=h for l,h in zip(lo,hi)):
                anchors.append((lo,hi))
        candidates = {}
        for x in range(230,size[0]//factor-159,460):
            if not bounds.left<=x*factor<=bounds.right: continue
            for y in range(170+340*grid['phase'],size[1]//factor-159,680):
                pad = box_at(x,y,'M1')
                if not (region(pad)&blocked).is_empty(): continue
                if any(not (region(box_at(x,y,name))&metal).is_empty() for name,metal in upper.items()): continue
                for lo,hi in anchors:
                    a = tuple(max(l,min(u,v)) for l,u,v in zip(lo,hi,(x,y)))
                    distance = abs(a[0]-x)+abs(a[1]-y)
                    if distance>reach or distance>=candidates.get((x,y),(9999,))[0]: continue
                    if not (region(wire(a,a))-own).is_empty(): continue
                    paths = [[(x,a[1])],[(a[0],y)]]
                    if detours:
                        paths.extend([[(a[0],track),(x,track)] for track in range(215,size[1]//factor-214,35)])
                        paths.extend([[(track,a[1]),(track,y)] for track in range(min(x,a[0])-420,max(x,a[0])+421,35)
                                      if 70<=track<=size[0]//factor-70])
                    for bends in paths:
                        points = [a,*bends,(x,y)]
                        pieces = [pad]+[wire(start,end) for start,end in zip(points,points[1:])]
                        if all((region(rect)&blocked).is_empty() for rect in pieces):
                            candidates[x,y] = (distance,pieces)
                            break
        return [[x,y,r] for (x,y),(_,r) in sorted(candidates.items(),key=lambda item:item[1][0])]
    choices = {pin:options(pin) for pin in grid['localCentersNm']}
    for pin,opts in choices.items():
        if len(opts)<grid["requiredPerSignal"]:
            choices[pin] = options(pin,detours=True)
    def select(remaining,selected):
        if not remaining: return selected
        pin,*rest = remaining
        for group in combinations(choices[pin],grid['requiredPerSignal']):
            if any(not separated(a,b,140) for x,y,rects in group for a in rects
                   for items in selected.values() for _,_,other in items for b in other): continue
            result = select(rest,{**selected,pin:group})
            if result: return result
        return None
    selected = select(sorted(choices,key=lambda pin:len(choices[pin])),{})
    save(output,dict(master=req['master'],phase=grid['phase'],count=grid['requiredPerSignal'],
                     source={'gds':req['gds'],'lef':req['lef']},grid=ref(grid_path),
                     available={p:len(opts) for p,opts in choices.items()},selected=selected))


if __name__ == '__main__':
    plan(Path(request_path),Path(grid_path),Path(output_path))
