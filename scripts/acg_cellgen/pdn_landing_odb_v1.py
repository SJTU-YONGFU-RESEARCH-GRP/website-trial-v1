"""Fail-closed R0-only placed OpenDB geometry collection. No mutation."""
from pdn_landing_planner_v1 import LAYERS, box
LOWER_LAYERS={'li1','mcon','nwell','pwell'}
ALL_LAYERS=set(LAYERS)|{'via4','met5'}|LOWER_LAYERS

def rect(b):
    if not b.getTechLayer(): raise ValueError('geometry without technology layer')
    layer=b.getTechLayer().getName()
    if layer not in ALL_LAYERS: raise ValueError('unsupported geometry layer: '+str(layer))
    return layer,box((b.xMin(),b.yMin(),b.xMax(),b.yMax()))

def infer_mcon_owner(cut, local_items):
    """Prove an OBS cut belongs to one typed PG pin; ambiguous metal fails closed."""
    c=box(cut['box'])
    def overlap(a,b): return min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1])
    metals=[x for x in local_items if x['layer']=='met1' and overlap(c,box(x['box']))]
    owners=set()
    for x in metals:
        b=box(x['box']); n=x.get('net')
        if x.get('kind')=='iterm' and n in ('VDD','VSS') and x.get('signalType')==('POWER' if n=='VDD' else 'GROUND') and b[0]<=c[0] and b[1]<=c[1] and b[2]>=c[2] and b[3]>=c[3]: owners.add(n)
    if len(owners)!=1: return None
    n=next(iter(owners))
    if any(x.get('net')!=n for x in metals): return None
    return n

def collect(block, pg_nets, odb):
    """Input objects are actual OpenDB; all boxes returned in block DBUs.

    R0 only: instance dbTransform is applied to master-coordinate geometry.
    Existing regular routing is rejected, never silently omitted.
    """
    if not isinstance(pg_nets,dict) or set(pg_nets.values())!={'POWER','GROUND'} or len(pg_nets)!=2: raise ValueError('two distinct typed PG nets required')
    obstacles=[]; seeds=[]; wires=[]; placements=[]; master_items=[]; bterm_items=[]; insts=list(block.getInsts())
    if not insts: raise ValueError('empty placement')
    for inst in insts:
        if str(inst.getPlacementStatus()) not in ('PLACED','LOCKED','FIRM'): raise ValueError('unplaced instance '+inst.getName())
        if str(inst.getOrient()) != 'R0': raise ValueError('unsupported orientation '+inst.getName())
        master=inst.getMaster(); transform=inst.getTransform(); site=master.getSite(); b=inst.getBBox(); local_start=len(master_items); obstacle_start=len(obstacles)
        if not site or not b: raise ValueError('missing site or instance bounds')
        placements.append({'name':inst.getName(),'bbox':[b.xMin(),b.yMin(),b.xMax(),b.yMax()],'site':site.getName(),'siteWidth':site.getWidth(),'siteHeight':site.getHeight()})
        def transformed(z):
            # R0 is checked above; native Point overload works in installed SWIG.
            lo=odb.Point(z[0],z[1]); hi=odb.Point(z[2],z[3])
            transform.apply(lo); transform.apply(hi)
            return list(box((lo.getX(),lo.getY(),hi.getX(),hi.getY())))
        for obs in master.getObstructions():
            l,b=rect(obs); item={'layer':l,'net':None,'box':transformed(b)}; obstacles.append(item); master_items.append(dict(item,instance=inst.getName(),kind='obstruction'))
        found=set(); local_seed=set()
        for it in inst.getITerms():
            term=it.getMTerm(); typ=str(term.getSigType()); netobj=it.getNet(); name=netobj.getName() if netobj else None
            if typ in ('POWER','GROUND') and (name not in pg_nets or pg_nets[name] != typ): raise ValueError('unbound or wrong-kind power pin '+inst.getName()+'/'+term.getName())
            owner=name if name in pg_nets and typ in ('POWER','GROUND') else None
            if owner: found.add(owner)
            pin_shapes=0
            for pin in term.getMPins():
                for b in pin.getGeometry():
                    pin_shapes+=1
                    l,z=rect(b); item={'layer':l,'net':owner,'box':transformed(z)}
                    obstacles.append(item); master_items.append(dict(item,instance=inst.getName(),kind='iterm',terminal=term.getName(),terminalNet=name,signalType=typ))
                    if owner and l=='met1':
                        seeds.append(dict(item,instance=inst.getName(),seed=True)); local_seed.add(owner)
            if not pin_shapes: raise ValueError('pin without geometry '+inst.getName()+'/'+term.getName())
        local_items=master_items[local_start:]
        for j,item in enumerate(local_items):
            if item['kind']=='obstruction' and item['layer']=='mcon':
                owner=infer_mcon_owner(item,local_items)
                if owner:
                    item['net']=owner; obstacles[obstacle_start+j]['net']=owner
        if found!=set(pg_nets): raise ValueError('instance PG terminals incomplete '+inst.getName())
        if local_seed!=set(pg_nets): raise ValueError('instance missing M1 PG seed')
    for term in block.getBTerms():
        net=term.getNet(); name=net.getName() if net else None
        owner=name if name in pg_nets and str(term.getSigType()) == pg_nets[name] else None
        for pin in term.getBPins():
            for b in pin.getBoxes():
                l,z=rect(b); item={'layer':l,'net':owner,'box':list(z)}; obstacles.append(item); bterm_items.append(dict(item,terminal=term.getName(),terminalNet=name,signalType=str(term.getSigType())))
    for net in block.getNets():
        if net.getWire() is not None: raise ValueError('regular wire geometry is not supported')
        owner=net.getName() if net.getName() in pg_nets else None
        for wire in net.getSWires():
            for b in wire.getWires():
                if b.isVia():
                    via=b.getTechVia() or b.getBlockVia()
                    if not via: raise ValueError('unresolved via')
                    x,y=b.getViaXY(); shapes=via.getBoxes()
                    if not shapes: raise ValueError('empty via')
                    for v in shapes:
                        l,z=rect(v); wires.append({'layer':l,'net':owner,'box':[z[0]+x,z[1]+y,z[2]+x,z[3]+y]})
                else:
                    l,z=rect(b); wires.append({'layer':l,'net':owner,'box':list(z)})
    return {'obstacles':obstacles,'seeds':seeds,'wires':wires,'instances':len(insts),'placements':placements,'masterItems':master_items,'btermItems':bterm_items}

def apply_ledger(block, tech, odb, ledger, net_types):
    """Prevalidate all records then insert exact via/patch SBoxes; caller serializes.

    Caller MUST validate source hashes/DBU and compare serialized readback union
    to the ledger, and run the global PG graph and physical verification.
    """
    if ledger.get('schema')!='acg.pdn-landing-ledger.v1' or ledger.get('netsWithoutSelection') != []:
        raise ValueError('invalid or incomplete ledger')
    sites=ledger.get('selected',[])
    if not isinstance(sites,list) or {s.get('net') for s in sites}!=set(net_types): raise ValueError('incomplete supply sites')
    keys=[(s.get('net'),tuple(s.get('center',()))) for s in sites]
    if len(keys)!=len(set(keys)): raise ValueError('duplicate supply site')
    names=('M1M2_PR','M2M3_PR','M3M4_PR'); prepared=[]
    for site in sites:
        netname=site.get('net'); xy=site.get('center')
        if netname not in net_types or not isinstance(xy,(list,tuple)) or len(xy)!=2 or any(type(v) is not int for v in xy): raise ValueError('bad site')
        net=block.findNet(netname)
        if not net: raise ValueError('missing net '+netname)
        grouped={}
        for shape in site.get('shapes',[]):
            if shape.get('net')!=netname: raise ValueError('shape ownership mismatch')
            purpose=shape.get('purpose'); grouped.setdefault(purpose,[]).append((shape.get('layer'),box(shape.get('box'))))
        if set(grouped)!=set(names)|{'area-patch'} or len(grouped['area-patch'])!=1 or grouped['area-patch'][0][0]!='met3': raise ValueError('unsupported shape purpose')
        vias=[]
        for name in names:
            via=tech.findVia(name)
            if not via: raise ValueError('missing technology via '+name)
            actual=[]
            for b in via.getBoxes():
                l,z=rect(b);actual.append((l,(z[0]+xy[0],z[1]+xy[1],z[2]+xy[0],z[3]+xy[1])))
            if sorted(actual)!=sorted(grouped[name]): raise ValueError('technology via shape mismatch '+name)
            vias.append(via)
        layer=tech.findLayer('met3')
        if not layer: raise ValueError('missing met3')
        prepared.append((net,tuple(xy),vias,layer,grouped['area-patch'][0][1]))
    if not prepared: raise ValueError('empty ledger')
    for net,xy,vias,layer,patch in prepared:
        wire=odb.dbSWire_create(net,'ROUTED')
        if wire is None: raise ValueError('wire creation failed')
        for via in vias:
            if odb.dbSBox_create(wire,via,*xy,'STRIPE') is None: raise ValueError('via insertion failed')
        if odb.dbSBox_create(wire,layer,*patch,'STRIPE') is None: raise ValueError('patch insertion failed')
