"""Common fixture-derived stripe and candidate policy, in integer DBU.

Diagnostic screening only. It does not create or qualify a PDN.
"""
from pdn_landing_planner_v1 import box, SpatialIndex

def stripe_commands(rail, dbu):
    if type(dbu) is not int or dbu != 1000: raise ValueError('fixture policy requires verified 1000 DBU/um')
    if rail.get('layer') != 'met1' or rail.get('powerEdgeDbu') != rail.get('heightDbu') or rail.get('groundEdgeDbu') != 0:
        raise ValueError('unsupported row-rail interface')
    w,p=rail.get('widthDbu'),rail.get('sameNetPitchDbu')
    if type(w) is not int or type(p) is not int or w<=0 or p<=0: raise ValueError('invalid rail')
    # M1-M4 is intentionally connected by individually screened local stacks.
    return ['set_voltage_domain -name CORE -power VDD -ground VSS',
      'define_pdn_grid -name shared_diagnostic -voltage_domains CORE -pins {met5}',
      f'add_pdn_stripe -grid shared_diagnostic -layer met1 -width {w/dbu:g} -pitch {p/dbu:g} -offset 0 -followpins',
      'add_pdn_stripe -grid shared_diagnostic -layer met4 -width 1.6 -pitch 9.2 -offset 4.6',
      'add_pdn_stripe -grid shared_diagnostic -layer met5 -width 1.6 -pitch 13.6 -offset 3.4',
      'add_pdn_connect -grid shared_diagnostic -layers {met4 met5}', 'pdngen']

def candidates(seeds, stripes, grid, maximum):
    if type(grid) is not int or grid<=0 or type(maximum) is not int or maximum<=0: raise ValueError('invalid candidate bounds')
    result=set(); index=SpatialIndex(10000)
    for stripe in stripes:
        if stripe.get('layer')!='met4' or not isinstance(stripe.get('net'),str): raise ValueError('invalid stripe')
        box(stripe.get('box')); index.add(stripe)
    for seed in seeds:
        a=box(seed.get('box')); net=seed.get('net')
        if seed.get('layer')!='met1' or not isinstance(net,str) or not net: raise ValueError('invalid seed')
        for stripe in index.query('met4',a,0):
            if stripe.get('layer')!='met4' or stripe.get('net') != net: continue
            b=box(stripe.get('box'))
            # Try the grid point nearest the intersection center; later exact
            # overlap/clearance checks decide whether it is usable.
            loX=max(a[0],b[0]); hiX=min(a[2],b[2]); loY=max(a[1],b[1]); hiY=min(a[3],b[3])
            if loX>=hiX or loY>=hiY: continue
            x=((loX+hiX)//(2*grid))*grid; y=((loY+hiY)//(2*grid))*grid
            if not(loX<=x<=hiX and loY<=y<=hiY): continue
            result.add((net,x,y))
            if len(result)>maximum: raise ValueError('candidate bound exceeded')
    return [{'net':n,'center':[x,y]} for n,x,y in sorted(result)]

def placed_rails(instances,seeds,grid):
    """Derive common R0 edge rails from transformed geometry, not LEF origin."""
    if type(grid) is not int or grid<=0 or not instances: raise ValueError('invalid grid or placement')
    sites={(i['site'],i['siteWidth'],i['siteHeight']) for i in instances}
    if len(sites)!=1: raise ValueError('mixed sites')
    name,sw,h=sites.pop()
    if not isinstance(name,str) or not name or min(sw,h)<=0: raise ValueError('invalid site')
    by={}
    for s in seeds:
        by.setdefault((s.get('instance'),s.get('net')),[]).append(box(s.get('box')))
    widths=[]; evidence={}
    for inst in instances:
        b=box(inst.get('bbox')); n=inst.get('name')
        if not isinstance(n,str) or not n or b[3]-b[1]!=h or (b[2]-b[0])%sw: raise ValueError('unsupported instance size')
        per={}
        for net,edge in (('VDD',b[3]),('VSS',b[1])):
            rs=[r for r in by.get((n,net),[]) if r[1]<edge<r[3] and max(r[0],b[0])<min(r[2],b[2])]
            if not rs: raise ValueError('missing placed edge rail '+n+'/'+net)
            widths.extend(2*min(edge-r[1],r[3]-edge) for r in rs)
            per[net]=len(rs)
        evidence[n]=per
    width=min(widths)//(2*grid)*(2*grid)
    if width<=0: raise ValueError('rail narrower than grid')
    return {'site':{'name':name,'widthDbu':sw,'heightDbu':h},'rail':{'layer':'met1','widthDbu':width,'powerEdgeDbu':h,'groundEdgeDbu':0,'sameNetPitchDbu':2*h},'edgeEvidence':evidence}

def screen_stripes(wires,obstacles,spacing):
    """Reject PG stripes/vias near unknown or opposite-net placed geometry."""
    from pdn_landing_planner_v1 import near,connects
    index=SpatialIndex(10000)
    for o in obstacles:
        # Geometry on other layers is preserved and compared after serialization.
        # This stage adds no shapes there, so it cannot collide on that layer.
        box(o.get('box'))
        if o.get('layer') in spacing or o.get('layer')=='mcon': index.add(o)
        elif o.get('layer') not in {'li1','nwell','pwell'}: raise ValueError('unclassified obstacle layer')
    for wire in wires:
        layer=wire.get('layer'); net=wire.get('net'); b=box(wire.get('box'))
        if net not in ('VDD','VSS'): continue
        if layer not in spacing: raise ValueError('missing stripe layer spacing')
        if layer=='met1':
            for o in index.query('mcon',b,0):
                c=box(o['box'])
                if o.get('net')!=net and min(b[2],c[2])>max(b[0],c[0]) and min(b[3],c[3])>max(b[1],c[1]): raise ValueError('PG stripe touches unknown/opposite mcon')
        for o in index.query(layer,b,spacing[layer]):
            if layer.startswith('met') and o.get('net')==net: continue
            if (layer.startswith('met') and connects(b,box(o['box']))) or near(b,box(o['box']),spacing[layer]):
                raise ValueError('PG stripe conflicts with placed geometry '+layer)

def geometry_inventory_diff(initial, striped):
    """Diff exact owned placed shapes and BPin records without depending on order."""
    import json
    from collections import Counter
    def counts(xs): return Counter(json.dumps(x,sort_keys=True,separators=(',',':')) for x in xs)
    def diff(key):
        a,b=counts(initial[key]),counts(striped[key])
        def records(counter): return [{'record':json.loads(k),'count':n} for k,n in sorted(counter.items())]
        return {'removed':records(a-b),'added':records(b-a),'beforeCount':sum(a.values()),'afterCount':sum(b.values())}
    return {'masterItems':diff('masterItems'),'seeds':diff('seeds'),'placements':diff('placements'),'btermItems':diff('btermItems')}

def require_pdn_inventory_diff(diff, striped_wires):
    """Only add typed PG met5 BPins fully contained by same-net actual met5 wire."""
    for key in ('masterItems','seeds','placements'):
        if diff[key]['removed'] or diff[key]['added']: raise ValueError('changed placed geometry: '+key)
    if diff['btermItems']['removed']: raise ValueError('removed existing BPin geometry')
    stripes=[w for w in striped_wires if w.get('layer')=='met5' and w.get('net') in ('VDD','VSS')]
    for e in diff['btermItems']['added']:
        p=e['record']; net=p.get('net'); r=box(p.get('box'))
        if net not in ('VDD','VSS') or p.get('terminalNet')!=net or p.get('signalType')!=('POWER' if net=='VDD' else 'GROUND') or p.get('layer')!='met5':
            raise ValueError('unexpected added BPin')
        if not any(w['net']==net and (lambda q:q[0]<=r[0] and q[1]<=r[1] and q[2]>=r[2] and q[3]>=r[3])(box(w['box'])) for w in stripes):
            raise ValueError('added BPin not covered by same-net met5 stripe')


def planned_edge_extensions(wires, seeds):
    """Extend only actual via4-backed vertical M4 stripes to each PG seed envelope."""
    nets=('VDD','VSS'); spans={}
    for net in nets:
        a=[box(z['box']) for z in seeds if z.get('layer')=='met1' and z.get('net')==net]
        if not a: raise ValueError('missing PG seed '+net)
        spans[net]=(min(z[1] for z in a),max(z[3] for z in a))
    via=SpatialIndex(10000)
    for w in wires:
        if w.get('layer')=='via4':via.add(w)
    out=[];found=set(); groups={}
    for w in wires:
        if w.get('layer')!='met4' or w.get('net') not in nets:continue
        b=box(w['box']); width=b[2]-b[0]
        if width!=1600 or b[3]-b[1]<=width:continue
        def overlap(z):
            a=box(z['box']);return min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1])
        if not any(z.get('net')==w['net'] and overlap(z) for z in via.query('via4',b,0)):continue
        found.add(w['net']); groups.setdefault((w['net'],b[0],b[2]),[]).append(b)
    if found!=set(nets):raise ValueError('missing via4-backed vertical stripe')
    for (net,x0,x1),segments in sorted(groups.items()):
        lo,hi=spans[net]
        bottom=min(b[1] for b in segments); top=max(b[3] for b in segments)
        if lo<bottom:out.append({'layer':'met4','net':net,'box':[x0,lo,x1,bottom]})
        if hi>top:out.append({'layer':'met4','net':net,'box':[x0,top,x1,hi]})
    # Exact same-net stripes may coincide; emit a deterministic unique list.
    return [dict(layer='met4',net=n,box=list(b)) for n,b in sorted({(z['net'],tuple(z['box'])) for z in out})]

def screen_edge_extensions(extensions,wires,obstacles,spacing):
    screen_stripes(extensions,obstacles+wires,spacing)
    idx=SpatialIndex(10000)
    for w in wires:
        if w.get('layer')=='via4':idx.add(w)
    for e in extensions:
        a=box(e['box'])
        for v in idx.query('via4',a,0):
            b=box(v['box'])
            if v.get('net')!=e['net'] and min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1]):raise ValueError('extension overlaps unknown/opposite via4')


def filter_edge_extensions(extensions,wires,obstacles,spacing):
    """Keep only individually clear optional edges; record all rejected shapes."""
    from pdn_landing_planner_v1 import near,connects
    metals=SpatialIndex(10000); cuts=SpatialIndex(10000)
    for o in obstacles+wires:
        if o.get('layer')=='met4': metals.add(o)
        elif o.get('layer')=='via4': cuts.add(o)
    accepted=[]; rejected=[]
    for e in extensions:
        a=box(e['box']); conflict=None
        for o in metals.query('met4',a,spacing['met4']):
            if o.get('net')==e['net']:continue
            if connects(a,box(o['box'])) or near(a,box(o['box']),spacing['met4']):
                conflict={'reason':'met4-clearance','obstacle':o};break
        if conflict is None:
            for o in cuts.query('via4',a,0):
                b=box(o['box'])
                if o.get('net')!=e['net'] and min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1]):
                    conflict={'reason':'via4-contact','obstacle':o};break
        if conflict is None:accepted.append(e)
        else:rejected.append({'extension':e,**conflict})
    return accepted,rejected
