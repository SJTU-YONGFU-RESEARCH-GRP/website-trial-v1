"""Compare net/layer unions after applying a proposed PDN landing ledger."""
from collections import defaultdict
from pdn_landing_planner_v1 import box, LAYERS
ALL_LAYERS=set(LAYERS)|{"via4","met5"}

def regions(records):
    out=defaultdict(list)
    for item in records:
        if item.get('layer') not in ALL_LAYERS: raise ValueError('unsupported layer')
        net=item.get('net')
        if net is not None and (not isinstance(net,str) or not net): raise ValueError('invalid owner')
        out[(item['layer'],net)].append(box(item.get('box')))
    return out

def union_equal(a,b):
    # Identical serialized rectangle multisets imply identical unions. For
    # split/merged rectangles retain the exact slab proof at bounded size.
    if sorted(a)==sorted(b): return True
    if len(a)+len(b)>2000: raise ValueError('large nonidentical decomposition needs scalable exact-union audit')
    xs=sorted({x for r in a+b for x in (r[0],r[2])})
    for lo,hi in zip(xs,xs[1:]):
        if lo==hi: continue
        def intervals(rs):
            vv=sorted((r[1],r[3]) for r in rs if r[0]<=lo and r[2]>=hi); merged=[]
            for y0,y1 in vv:
                if merged and y0<=merged[-1][1]: merged[-1]=(merged[-1][0],max(merged[-1][1],y1))
                else: merged.append((y0,y1))
            return merged
        if intervals(a)!=intervals(b): return False
    return True

def audit(before,ledger,after):
    if ledger.get('schema')!='acg.pdn-landing-ledger.v1' or ledger.get('qualification')!='necessary_screen_only': raise ValueError('invalid ledger')
    added=[]
    for site in ledger.get('selected',[]):
        for shape in site['shapes']:
            if shape.get('net')!=site['net']: raise ValueError('site/shape ownership mismatch')
            added.append(shape)
    want=regions(before+added); got=regions(after)
    keys=want.keys() | got.keys(); mismatches=[{'layer':k[0],'net':k[1]} for k in sorted(keys,key=lambda k:(k[0],str(k[1]))) if not union_equal(want[k],got[k])]
    return {'schema':'acg.pdn-landing-union-audit.v1','exact':not mismatches,'mismatches':mismatches,'qualification':'geometry_only'}
