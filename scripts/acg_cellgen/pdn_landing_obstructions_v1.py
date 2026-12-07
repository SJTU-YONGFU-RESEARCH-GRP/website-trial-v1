"""Temporary met5 generation obstructions from real placed geometry.

Conservative axis-aligned bloat is a screening aid, not a DRC replacement.
All existing placed shapes remain unchanged; no net ownership is assumed.
"""
from pdn_landing_planner_v1 import box
SPACING_DBU=1600

def rectangles(obstacles):
    result=set()
    for item in obstacles:
        if item.get('layer')!='met5' or item.get('net') in ('VDD','VSS'): continue
        x0,y0,x1,y1=box(item.get('box'))
        result.add((x0-SPACING_DBU,y0-SPACING_DBU,x1+SPACING_DBU,y1+SPACING_DBU))
    return sorted(result)

def create(block,tech,odb,obstacles):
    layer=tech.findLayer('met5')
    if layer is None: raise ValueError('missing met5 technology layer')
    owned=[]
    try:
        for r in rectangles(obstacles):
            o=odb.dbObstruction_create(block,layer,*r)
            if o is None: raise ValueError('temporary obstruction creation failed')
            owned.append(o)
        return owned
    except BaseException:
        remove(odb,owned)
        raise

def remove(odb,owned):
    for obstruction in reversed(owned): odb.dbObstruction_destroy(obstruction)
