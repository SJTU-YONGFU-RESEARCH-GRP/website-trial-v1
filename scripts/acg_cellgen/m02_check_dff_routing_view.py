from collections import Counter
from pathlib import Path
import hashlib
import json
import openroad

def master_shapes(path):
    tech=openroad.Tech()
    design=openroad.Design(tech)
    design.readDb(str(path))
    result={}
    for lib in design.getDb().getLibs():
        for master in lib.getMasters():
            if master.getName() in result:
                raise ValueError('Ambiguous master name')
            pins={}
            def boxes(shapes):
                return Counter((b.getTechLayer().getName(),b.xMin(),b.yMin(),b.xMax(),b.yMax()) for b in shapes)
            for pin in master.getMTerms():
                pins[pin.getName()]=[boxes(p.getGeometry()) for p in pin.getMPins()]
            result[master.getName()]=(pins,boxes(master.getObstructions()))
    return result

if __name__=='__main__':
    import os
    base=master_shapes(os.environ['M02_SOURCE_DB'])
    view=master_shapes(os.environ['M02_VIEW_DB'])
    target='research_nand_dff_reset_v1'
    if base.keys()!=view.keys() or any(base[m]!=view[m] for m in base if m!=target):
        raise ValueError('Other master geometry changed')
    a,obs=base[target]
    b,new_obs=view[target]
    if a.keys()!=b.keys() or any(a[n]!=b[n] for n in a if n!='D'):
        raise ValueError('Other pin geometry changed')
    old,=a['D']
    new,=b['D']
    moved=old-new
    layers = {'met2','met3','via2'} if os.environ.get('M02_INCLUDE_MET2')=='1' else {'met3'}
    if not new or not moved or new!={k:v for k,v in old.items() if k[0] in layers} or obs+moved!=new_obs:
        raise ValueError('Pin change differs from requested routing view')
    from m02_reset_d_access_readback import contacts, verify_substitution
    before = contacts(os.environ['M02_SOURCE_DB'])
    after = contacts(os.environ['M02_VIEW_DB'])
    verify_substitution(before, after)
    Path(os.environ['M02_VIEW_GEOMETRY']).write_text(json.dumps(dict(masters=len(base),retained=sum(new.values()),obstructionsAdded=sum(moved.values()))))
