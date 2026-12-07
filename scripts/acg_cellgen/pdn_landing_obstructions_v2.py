"""Temporary upper-layer generation obstructions from real placed geometry.

Conservative axis-aligned bloat is a screening aid, not a DRC replacement.
All existing placed shapes remain unchanged; no net ownership is assumed.
"""
from pdn_landing_planner_v1 import box
SPACING_DBU={'met4':300,'met5':1600,'via4':800}

def rectangles(obstacles):
    result=set()
    for item in obstacles:
        layer=item.get('layer')
        if layer not in SPACING_DBU or item.get('net') in ('VDD','VSS'): continue
        x0,y0,x1,y1=box(item.get('box'))
        s=SPACING_DBU[layer]
        result.add((layer,(x0-s,y0-s,x1+s,y1+s)))
    return sorted(result)

def create(block,tech,odb,obstacles):
    owned=[]
    try:
        for name,r in rectangles(obstacles):
            layer=tech.findLayer(name)
            if layer is None: raise ValueError('missing technology layer '+name)
            o=odb.dbObstruction_create(block,layer,*r)
            if o is None: raise ValueError('temporary obstruction creation failed')
            owned.append(o)
        return owned
    except BaseException:
        remove(odb,owned)
        raise

def remove(odb,owned):
    for obstruction in reversed(owned): odb.dbObstruction_destroy(obstruction)
