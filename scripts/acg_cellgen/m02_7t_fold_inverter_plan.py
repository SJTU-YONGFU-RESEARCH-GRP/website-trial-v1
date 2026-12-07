"""Plan sampled 7T inverter landings using the source LEF and OpenDB."""
from pathlib import Path
import os
from functools import lru_cache
import itertools
import sys
from openroad import Tech
out = Path(__file__).resolve().parent
sys.path.insert(0,str(out))
from m02_prepare_9t_access_catalog import read, reference, save, verified
from router_access_policy_v2 import master_geometry
from pin_access_policy import box_at, separated, SPACING

from m02_7t_latch_assembly_v1 import INV,INV_SP,PINNED,check_refs
root=Path(os.environ['M02_ACCESS_SOURCE'])
design=Path(os.environ['M02_CAMPAIGN_DESIGN'])
point=os.environ['M02_SAMPLE_POINT']
row,=[r for r in read(reference(design))['points'] if r['pointId']==point]
variables=row['variables']
alternative=os.environ.get('M02_INTERDIGIT_BUF_LEF_EVIDENCE')
required=(9,'interdigit') if alternative else (7,'fold')
if (variables['cell_height_tracks'],variables['tx_arrangement'])!=required:
    raise ValueError('Sample does not match the selected access planner')
count=variables['pin_access_count']
phase=variables['pin_offset_phase']
if count not in (1,2) or phase not in (0,1): raise ValueError('Unsupported access profile')
function=os.environ.get('M02_ACCESS_FUNCTION','INV')
if alternative:
    if function!='BUF':
        raise ValueError('The alternative source applies only to a 9T interdigit buffer')
    proof=read(reference(Path(alternative)))
    request=Path(alternative).parent/'request.json'
    if reference(request)['sha256']!=proof['requestSha256'] or proof['pinDirections']!={'A':'INPUT','Y':'OUTPUT','VDD':'POWER','VSS':'GROUND'}:
        raise ValueError('Alternative LEF request or buffer pin binding differs')
    cfg=read(reference(request))
    bindings={'request':reference(request)}
    for key,digest in [('gds','gdsSha256'),('lef','lefSha256'),('netlist','netlistSha256'),('manifest','manifestSha256'),('layerMap','layerMapSha256')]:
        bindings[key]=reference(Path(cfg[key]))
        if bindings[key]['sha256']!=proof[digest]:
            raise ValueError('Alternative geometry differs from the LEF evidence: '+key)
    lef=verified(bindings['lef'])
elif function in ('BUF','TIEHI','TIELO','LATCH_N','DFF_RESET','DFF_SET'):
    catalog=read(read(reference(design))['catalog'])
    entry,=[e for e in catalog['cells'] if e['height']==7 and e['function']==function]
    cell=read(entry['config'])['cell']
    bindings={key:cell[key] for key in ('gds','netlist','lef')}
    lef=verified(bindings['lef'])
    if function in ('BUF','LATCH_N','DFF_RESET','DFF_SET'):
        request=reference(lef.with_name('request.json'))
    else:
        donor=design.parent.parent/'acg-m02-7t-ties-v1'/cell['master']
        request=read(entry['config'])['assets']['lefProfile']
        evidence=read(cell['lefEvidence'])
        bindings.update(manifest=reference(donor/'manifest.json'),layerMap=read(entry['config'])['assets']['lefLayerMap'])
        if bindings['manifest']['sha256']!=evidence['manifestSha256'] or bindings['layerMap']['sha256']!=evidence['layerMapSha256']:
            raise ValueError('Constant-cell manifest or layer map differs from donor')
    if function in ('BUF','LATCH_N','DFF_RESET','DFF_SET') and request['sha256']!=read(cell['lefEvidence'])['requestSha256']: raise ValueError('Stale buffer source request')
    bindings['request']=request
elif function=='NAND2':
    donor=read(reference(design.parent.parent/'acg-m02-7t-nand-coordinate-v1/row-v1/receipt.json'))
    bindings={k:donor[v] for k,v in [('gds','gds'),('lef','lef'),('netlist','schematic')]}
    lef=verified(bindings['lef'])
    for entry in bindings.values(): verified(entry)
else:
    lef=INV.with_name('candidate.lef')
    check_refs({str(INV):PINNED[str(INV)], str(INV_SP):PINNED[str(INV_SP)],
               str(lef):'486806c06dae6e6f17ba67f19fc97fe003202f901c606a4d7611ea6ae542233f'})
    bindings=dict(gds=reference(INV),lef=reference(lef),netlist=reference(INV_SP))
tech=Tech()
technology=read(reference(design.parent/'m02-48-access-char/lef-windows.json'))['technology']
tech.readLef(str(verified(technology)))
tech.readLef(str(lef))
db=tech.getDB()
master,=[m for lib in db.getLibs() for m in lib.getMasters()]
geo=master_geometry(master)
if db.getTech().getDbUnitsPerMicron()!=1000 or geo['height']!=300*variables['cell_height_tracks'] or geo['origin']!=[0,0]:
    raise ValueError('Unexpected inverter site or database units')
shapes = [(net,layer,b) for net,pin in geo['pins'].items() for port in pin['ports'] for layer,b in port]
shapes.extend((None,layer,b) for layer,b in geo['obs'])

def options(net,detours=False):
    choices = {}
    metal_obstacles = [box for other, layer, box in shapes if other != net and layer == 'met1']

    @lru_cache(maxsize=32768)
    def clear_metal(rect):
        return all(separated(rect, obstacle, 140) for obstacle in metal_obstacles)

    for x in range(230,geo['width']-159,460):
        for y in range(170+340*phase,geo['height']-159,680):
            if any(not separated(box_at(x,y,upper),b,SPACING[upper])
                   for other,layer,b in shapes for upper,lef in [('M2','met2'),('VIA1','via')]
                   if layer==lef):
                continue
            w = tuple(box_at(x,y,'M1'))
            if not clear_metal(w):
                continue
            for n,l,b in shapes:
                if (n,l)!=(net,'met1'): continue
                bx=max(b[0]+70,min(x,b[2]-70))
                by=max(b[1]+70,min(y,b[3]-70))
                if bx+70>b[2] or by+70>b[3]: continue
                if function in ('LATCH_N','DFF_RESET','DFF_SET') and abs(bx-x)+abs(by-y)>1500: continue
                paths=[[(x,by)],[(bx,y)]]
                if detours:
                    # Add a horizontal channel between the source and the pad.
                    paths.extend([[(bx,track),(x,track)] for track in range(310,geo['height']-280,70)])
                if detours==2:
                    paths.extend([[(track,by),(track,y)] for track in range(230,geo['width']-70,70)])
                    paths.extend([[(bx,track),(x,track)] for track in range(275,geo['height']-245,70)])
                for bends in paths:
                    vertices=[(bx,by),*bends,(x,y)]
                    legs=tuple((min(x1,x2)-70,min(y1,y2)-70,max(x1,x2)+70,max(y1,y2)+70)
                               for (x1,y1),(x2,y2) in zip(vertices,vertices[1:]))
                    if not all(clear_metal(rect) for rect in legs): continue
                    path=(w,*legs)
                    choices[(x,y,path)]=sum(abs(x1-x2)+abs(y1-y2) for (x1,y1),(x2,y2) in zip(vertices,vertices[1:]))
    return sorted(choices,key=lambda c:(choices[c],c))

def fit(signals,distinct_columns=True):
    # Each candidate eliminates a subset of the other pin's paths. Intersect
    # bitsets to avoid repeatedly testing the same wire geometry for every pair.
    def site(c): return c[0] if distinct_columns else c[:2]
    ordered=sorted(signals.items(),key=lambda item:len(item[1]))
    if len(ordered)==1:
        pin,paths=ordered[0]
        selected={}
        for path in paths:
            selected.setdefault(site(path),path)
            if len(selected)==count: return {pin:list(selected.values())}
        return None
    if len(ordered)>=3:
        (third,paths),*rest=ordered
        from functools import lru_cache
        if any(len({site(c) for c in cs})<count for _,cs in ordered): return None
        @lru_cache(maxsize=None)
        def allowed(net,rect):
            return sum(1<<i for i,c in enumerate(signals[net])
                       if all(separated(rect,s,140) for s in c[2]))
        masked=[]
        for path in paths:
            masks=[]
            for pin,cs in rest:
                mask=(1<<len(cs))-1
                for rect in path[2]: mask &= allowed(pin,rect)
                masks.append(mask)
            if all(masks): masked.append((path,masks))
        tried=set()
        for group in itertools.combinations(masked,count):
            if len({site(path) for path,_ in group})!=count: continue
            masks=tuple(a & b for a,b in zip(group[0][1],group[-1][1]))
            if not all(masks) or masks in tried: continue
            tried.add(masks)
            filtered={pin:[c for i,c in enumerate(cs) if mask & (1<<i)]
                      for (pin,cs),mask in zip(rest,masks)}
            pair=fit(filtered,distinct_columns)
            if pair: return {third:[path for path,_ in group],**pair}
        return None
    (first,a),(second,b)=ordered
    if len({site(c) for c in a})<count or len({site(c) for c in b})<count: return None
    from functools import lru_cache
    @lru_cache(maxsize=None)
    def compatible(rect):
        return sum(1<<i for i,(_,_,path) in enumerate(b)
                   if all(separated(rect,other,140) for other in path))
    allowed=[]
    for candidate in a:
        mask=(1<<len(b))-1
        for rect in candidate[2]:
            mask &= compatible(rect)
        if mask: allowed.append((candidate,mask))
    for group in itertools.combinations(allowed,count):
        if len({site(c) for c,_ in group})!=count: continue
        mask=group[0][1]
        for _,m in group[1:]: mask &= m
        chosen=[]
        while mask:
            low=mask & -mask
            candidate=b[low.bit_length()-1]
            if all(site(candidate)!=site(entry) for entry in chosen): chosen.append(candidate)
            if len(chosen)==count: return {first:[c for c,_ in group],second:chosen}
            mask ^= low
    return None

def grid_paths(net):
    # Flood the available first-metal space from all source contacts. Every
    # traversed 10 nm edge must accommodate the full 140 nm wire and spacing.
    from collections import deque
    grid=10
    limit_x,limit_y=geo['width']-70,geo['height']-70
    blocked=set()
    for owner,layer,(left,bottom,right,top) in shapes:
        if layer!='met1' or owner==net: continue
        blocked.update((x,y) for x in range(max(70,(left-210)//grid*grid+grid),min(limit_x+1,right+210),grid)
                       for y in range(max(70,(bottom-210)//grid*grid+grid),min(limit_y+1,top+210),grid))
    parent={}
    for owner,layer,(left,bottom,right,top) in shapes:
        if (owner,layer)!=(net,'met1'): continue
        for x in range((left+79)//grid*grid,right-69,grid):
            for y in range((bottom+79)//grid*grid,top-69,grid):
                if (x,y) not in blocked: parent[x,y]=None
    queue=deque(parent)
    while queue:
        x,y=queue.popleft()
        for xy in ((x+grid,y),(x-grid,y),(x,y+grid),(x,y-grid)):
            if not (70<=xy[0]<=limit_x and 70<=xy[1]<=limit_y) or xy in blocked or xy in parent: continue
            parent[xy]=(x,y)
            queue.append(xy)
    result=[]
    for x in range(230,geo['width']-159,460):
        for y in range(170+340*phase,geo['height']-159,680):
            if (x,y) not in parent: continue
            pad=tuple(box_at(x,y,'M1'))
            if any(not separated(pad,b,140) for owner,layer,b in shapes if layer=='met1' and owner!=net): continue
            if any(not separated(box_at(x,y,upper),b,SPACING[upper]) for _,layer,b in shapes
                   for upper,lef in [('M2','met2'),('VIA1','via')] if layer==lef): continue
            trail=[(x,y)]
            while parent[trail[-1]] is not None: trail.append(parent[trail[-1]])
            corners=[trail[0]]+[b for a,b,c in zip(trail,trail[1:],trail[2:]) if a[0]!=c[0] and a[1]!=c[1]]+[trail[-1]]
            legs=tuple((min(a,c)-70,min(b,d)-70,max(a,c)+70,max(b,d)+70) for (a,b),(c,d) in zip(corners,corners[1:]))
            if all(separated(r,o,140) for r in legs for owner,l,o in shapes if l=='met1' and owner!=net):
                result.append((x,y,(pad,*legs)))
    return result

def fit_output_tap(signals):
    # Add a real via on the source output conductor, away from the router's
    # future via. Keep both cuts and both metal enclosures clear of other nets.
    def clear(rect,layer,space,exclude=None):
        return all(separated(rect,b,space) for n,l,b in shapes if l==layer and (exclude is None or n!=exclude))
    sources=[b for n,l,b in shapes if (n,l)==('Y','met2')]
    for x in range(230,geo['width']-159,460):
        for y in range(170+340*phase,geo['height']-159,680):
            pad=tuple(box_at(x,y,'M1'))
            if not clear(pad,'met1',140,'Y') or not clear(box_at(x,y,'M2'),'met2',140) or not clear(box_at(x,y,'VIA1'),'via',170): continue
            offsets=[(dx,dy) for dx in range(-600,601,100) for dy in range(-500,501,100)]
            for dx,dy in sorted(offsets,key=lambda d:abs(d[0])+abs(d[1])):
                tx,ty=x+dx,y+dy
                cut=box_at(tx,ty,'VIA1')
                upper=box_at(tx,ty,'M2')
                lower=tuple(box_at(tx,ty,'M1'))
                if min(lower[0],upper[0],lower[1],upper[1])<0 or max(lower[2],upper[2])>geo['width'] or max(lower[3],upper[3])>geo['height']: continue
                if not clear(upper,'met2',140,'Y') or not clear(cut,'via',170) or not clear(lower,'met1',140,'Y'): continue
                for left,bottom,right,top in sources:
                    sx=max(left+5,min(right-5,tx))
                    sy=max(bottom+5,min(top-5,ty))
                    for mx,my in ((tx,sy),(sx,ty)):
                        wire=[(min(a,c)-75,min(b,d)-75,max(a,c)+75,max(b,d)+75)
                              for a,b,c,d in ((sx,sy,mx,my),(mx,my,tx,ty))]
                        if not all(clear(r,'met2',140,'Y') and min(r[:2])>=0
                                   and r[2]<=geo['width'] and r[3]<=geo['height'] for r in wire): continue
                        def away(c):
                            return all(separated(r,box_at(*c[:2],'M2'),140) for r in [upper,*wire]) and separated(cut,box_at(*c[:2],'VIA1'),170)
                        if not away((x,y)): continue
                        for bx,by in ((x,ty),(tx,y)):
                            legs=tuple((min(a,c)-70,min(b,d)-70,max(a,c)+70,max(b,d)+70)
                                       for a,b,c,d in ((x,y,bx,by),(bx,by,tx,ty)))
                            if not all(clear(r,'met1',140,'Y') for r in legs): continue
                            trial={pin:[c for c in paths if away(c)] for pin,paths in signals.items()}
                            trial['Y'].append((x,y,(pad,*legs,lower)))
                            result=fit(trial) or fit(trial,False)
                            if result: return result,dict(pin='Y',window=[x,y],via=cut,met2=[upper,*wire])
    return None,None

def use_routed_plan():
    if os.environ.get('M02_MEASURE_ROUTED') != '1' or not (root/'route.json').is_file():
        return False
    routed = read(reference(root/'route.json'))
    if routed['source'] != reference(root/'physical.json'):
        raise ValueError('Route refers to another physical layout')
    physical = read(routed['source'])
    if physical['point'] != point or physical['plan'] != reference(root/'plan.json'):
        raise ValueError('Physical layout refers to another access plan')
    plan = read(physical['plan'])
    expected = dict(point=point,design=reference(design),variables=variables,source=bindings,
                    master=master.getName(),phase=phase,count=count,technology=technology)
    if any(plan[key] != value for key,value in expected.items()):
        raise ValueError('Routed access plan differs from the selected inputs')
    for binding in bindings.values():
        verified(binding)
    return True


def reuse_matching_plan():
    # Only the electrical model scale may differ between the two samples.
    if (root/'plan.json').exists():
        return False
    points = {p['pointId']:p['variables'] for p in read(reference(design))['points']}
    geometry = {key:value for key,value in variables.items() if key!='vth0Scale'}
    for donor, values in points.items():
        if donor==point or geometry!={key:value for key,value in values.items() if key!='vth0Scale'}:
            continue
        directory=root.parent/donor
        route=directory/'route.json'
        if not route.is_file():
            continue
        physical=read(reference(directory/'physical.json'))
        plan=read(physical['plan'])
        expected=dict(point=donor,design=reference(design),variables=values,source=bindings,
                      master=master.getName(),phase=phase,count=count,technology=technology)
        if (physical['point']!=donor or physical['plan']!=reference(directory/'plan.json')
                or read(reference(route))['source']!=reference(directory/'physical.json')
                or any(plan[key]!=value for key,value in expected.items())):
            continue
        for binding in bindings.values():
            verified(binding)
        save(root/'plan.json',dict(plan,point=point,variables=variables))
        return True
    return False


if not use_routed_plan() and not reuse_matching_plan():
    signals={net:options(net) for net,pin in geo['pins'].items() if pin['signal'] not in ('GROUND','POWER')}
    if set(signals)!={'INV':{'A','Y'},'BUF':{'A','Y'},'NAND2':{'A','B','Y'},'TIEHI':{'HI'},'TIELO':{'LO'},'LATCH_N':{'D','GATE_N','Q'},'DFF_RESET':{'D','CLK','RN','Q'},'DFF_SET':{'D','CLK','SN','Q'}}[function]: raise ValueError('Source signal names differ')
    selected=fit(signals)
    if not selected:
        signals={net:options(net,True) for net in signals}
        selected=fit(signals)
    if not selected:
        signals={net:options(net,2) for net in signals}
        selected=fit(signals)
    if not selected: selected=fit(signals,distinct_columns=False)
    if not selected and function in ('BUF','NAND2','LATCH_N','DFF_RESET','DFF_SET'):
        signals={net:paths+grid_paths(net) for net,paths in signals.items()}
        selected=fit(signals) or fit(signals,distinct_columns=False)
    counts={n:len({c[:2] for c in cs}) for n,cs in signals.items()}
    tap=None
    if not selected and function=='NAND2':
        selected,tap=fit_output_tap(signals)
    if not selected:
        save(root/'unresolved-access.json',dict(point=point,design=reference(design),source=bindings,phase=phase,
             requiredPerPin=count,availableCenters=counts,centers={n:sorted({c[:2] for c in cs}) for n,cs in signals.items()}))
        raise ValueError(f'No compatible access pair for {master.getName()}: {counts}')
    save(root/'plan.json',dict(point=point,design=reference(design),variables=variables,source=bindings,
        master=master.getName(),phase=phase,count=count,availableCenters=counts,selected=selected,technology=technology,**(dict(outputTap=tap) if tap else {})))
