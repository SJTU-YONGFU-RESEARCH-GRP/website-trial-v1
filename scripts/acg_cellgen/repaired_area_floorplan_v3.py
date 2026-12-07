"""Prospective repaired-area floorplan derivative. No execution entrypoint/native GO.
Caller must authenticate V4 insertion and catalog before apply_floorplan; this
helper is not a lineage verifier. Old placement/tap geometry is intentionally
replaced, while signal topology, masters and original non-tap PG stay exact.
"""
import math
import tap_reservation_v2 as taps

POLICY = dict(schemaVersion='acg.repaired-area-floorplan.v1',
    utilizationPercent=30, utilizationBasis='geometric core area before alternating-row R0 filter, not retained-row utilization',
    aspectRatio=1, marginUm=1, orientations=['R0'],
    areaBasis='actual sealed repaired instances excluding authenticated old reservation taps',
    tapPolicy=taps.POLICY, coordinates='retain original movable seeds; no coordinate scaling',
    ports='preserve logical BTerm/net identities; regenerate physical pins using original met3/met2 policy',
    tracks='regenerate original bound platform make_tracks policy over new die',
    density='existing native lower-bound/occupation formula after regeneration',
    electricalTargets=dict(maxTransitionNs=.5,maxCapacitancePf=.04,maxFanout=20),
    activity='UNAVAILABLE_AT_STRUCTURAL_STAGE',power='UNAVAILABLE',
    freshCtsRequired=True,bodyDistanceQualification=False,publishPpa=False)

def floorplan(area, site_width, site_height, dbu):
    if any(type(v) is not int or v <= 0 for v in (area,site_width,site_height,dbu)):
        raise ValueError('positive exact DBU area/site/unit required')
    target=area/(POLICY['utilizationPercent']/100)
    width=math.ceil(math.sqrt(target/POLICY['aspectRatio'])/site_width)*site_width
    height=math.ceil(target/width/site_height)*site_height
    margin=math.ceil(POLICY['marginUm']*dbu/site_width)*site_width
    coords=lambda values:' '.join(format(v/dbu,'.12g') for v in values)
    core=[margin,margin,width+margin,height+margin]
    die=[0,0,width+2*margin,height+2*margin]
    return dict(areaBasisDbu2=area,siteWidthDbu=site_width,siteHeightDbu=site_height,dbuPerUm=dbu,
        coreDbu=core,dieDbu=die,targetCoreAreaDbu2=target,
        commandPrefix='initialize_floorplan -die_area {'+coords(die)+'} -core_area {'+coords(core)+'} -site ')

def old_tap_names(before, reservation):
    plan=reservation.get('plan');items=[] if plan is None else plan['insertions']
    names={x['name'] for x in items}
    if len(names)!=len(items):raise ValueError('duplicate authenticated tap names')
    actual={n for n in before['instances'] if n.startswith(taps.PREFIX)}
    if actual != names:raise ValueError('unknown/missing reserved tap')
    for item in items:
        old=before['instances'][item['name']]
        if (old['master']!=item['master'] or old['bbox']!=item['bbox'] or old['orient']!='R0'
            or old['status']!='LOCKED' or old['fixed'] is not True
            or {p:v['net'] for p,v in old['pg'].items()}!=item['pg']
            or any(v['type']!=('POWER' if v['net']=='VDD' else 'GROUND' if v['net']=='VSS' else None)
                   for v in old['pg'].values())):raise ValueError('authenticated old tap geometry/status/typed PG differs')
    if any(v['fixed'] for n,v in before['instances'].items() if n not in names):
        raise ValueError('unmodeled fixed obstacle cannot be discarded')
    return names

def repaired_area(before, names):
    return sum((v['bbox'][2]-v['bbox'][0])*(v['bbox'][3]-v['bbox'][1])
               for n,v in before['instances'].items() if n not in names)

def audit_identity(before,after,old_names,new_names):
    old=set(before['instances'])-set(old_names);new=set(after['instances'])-set(new_names)
    if old!=new or before['terminals']!=after['terminals']:
        raise ValueError('floorplan changed signal/port identity or non-tap instance inventory')
    if set(after['instances']) & set(old_names)-set(new_names):raise ValueError('stale old tap survived')
    for n in old:
        if before['instances'][n]!=after['instances'][n]:
            raise ValueError('floorplan changed original master/PG/status/seed geometry')
    return dict(status='ORIGINAL_SIGNAL_PORT_MASTER_PG_AND_SEEDS_EXACT',
                preservedInstances=len(old),oldReservationCount=len(old_names),newReservationCount=len(new_names))

def port_shapes(block):
    return sorted((t.getName(),str(t.getIoType()),str(t.getSigType()),t.getNet().getName() if t.getNet() else None,
        sorted((str(p.getPlacementStatus()),sorted((b.getTechLayer().getName() if b.getTechLayer() else None,
            b.xMin(),b.yMin(),b.xMax(),b.yMax()) for b in p.getBoxes())) for p in t.getBPins()))
        for t in block.getBTerms())

def apply_floorplan(design,database,reservation,catalog,selected,tap_master,tracks_ref,evaluation_path):
    """Unexecuted native API. Caller writes/reopens checkpoint and authenticates lineage.
    No placement/CTS/routing, no unit/RC changes, no optimizer or power hook.
    initialize_floorplan resets tracks; regenerate exact bound original track/IO policy.
    """
    import odb
    import checked_tcl_eval_v1 as tcl
    from common_prects_data_repair_v1 import snapshot
    block=design.getBlock();before=snapshot(block)
    if any(n.getWire() or list(n.getSWires()) for n in block.getNets()) or list(block.getObstructions()):
        raise ValueError('floorplan derivative requires unrouted/unobstructed source')
    old=old_tap_names(before,reservation)
    if reservation.get('plan') is not None:taps.audit_reservation(block,reservation['plan'])
    movable=[i for i in block.getInsts() if i.getName() not in old]
    sites={i.getMaster().getSite().getName():i.getMaster().getSite() for i in movable if i.getMaster().getSite()}
    if len(sites)!=1 or len(movable)!=sum(i.getMaster().getSite() is not None for i in movable):
        raise ValueError('one actual native site required')
    site=next(iter(sites.values()));dbu=database.getTech().getDbUnitsPerMicron()
    if any(i.getMaster().getHeight()!=site.getHeight() or i.getMaster().getWidth()%site.getWidth() for i in movable):
        raise ValueError('single-height native grid required')
    layout=floorplan(repaired_area(before,old),site.getWidth(),site.getHeight(),dbu)
    tracks_before=track_inventory(block,database.getTech())
    for name in sorted(old):odb.dbInst.destroy(block.findInst(name))
    tcl.evaluate(design,layout['commandPrefix']+'{'+site.getName()+'}',evaluation_path)
    tracks_after_reset=track_inventory(block,database.getTech())
    assert_tracks_cleared(tracks_after_reset)
    for row in list(block.getRows()):
        if str(row.getOrient()) not in ('R0','MX'):raise ValueError('unexpected regenerated row orientation')
        if str(row.getOrient())=='MX':odb.dbRow.destroy(row)
    if not block.getRows() or any(str(r.getOrient())!='R0' or r.getSite().getName()!=site.getName() for r in block.getRows()):
        raise ValueError('regenerated R0 rows unavailable')
    actual_names={i.getMaster().getName() for i in block.getInsts()}
    if actual_names!=set(selected):raise ValueError('actual selected inventory differs')
    fresh=taps.prepare_native(block,database,catalog,selected,tap_master)
    new=set() if fresh['plan'] is None else {x['name'] for x in fresh['plan']['insertions']}
    identity=audit_identity(before,snapshot(block),old,new)
    packing=row_capacity(taps.row_records(block),snapshot(block))
    physical=restore_tracks_and_ports(design,block,database.getTech(),tracks_ref,evaluation_path)
    identity=audit_identity(before,snapshot(block),old,new)
    return dict(schemaVersion=POLICY['schemaVersion'],status='REFLOORPLANNED_UNPLACED_DERIVATIVE',
        policy=POLICY,policyDigest=taps.digest(POLICY),layout=layout,
        removedOldTapNames=sorted(old),reservation=fresh,identity=identity,
        actualGeometry=dict(dieDbu=rect_coords(block.getDieArea()),coreDbu=rect_coords(block.getCoreArea()),
            interpretation='native site snapping; layout contains requested coordinates'),
        physicalGrid=physical,trackReplacement=dict(before=tracks_before,afterReset=tracks_after_reset,
            status='OLD_GRIDS_DESTROYED_BEFORE_BOUND_MAKE_TRACKS'),packing=packing,legalPlacement=False,
        eligibleForFlow=False,eligibleForPpa=False,bodyDistanceQualification=False)


TRACKS = {'li1':(.23,.46,.17,.34),'met1':(.17,.34,.17,.34),
          'met2':(.23,.46,.23,.46),'met3':(.34,.68,.34,.68),
          'met4':(.46,.92,.46,.92),'met5':(1.70,3.40,1.70,3.40)}
PIN_COMMAND = 'place_pins -hor_layers met3 -ver_layers met2'

def validate_track_patterns(patterns, die, dbu, min_widths=None):
    for layer,values in TRACKS.items():
        for axis,index in [('X',0),('Y',1)]:
            expected=[round(values[index*2]*dbu),round(values[index*2+1]*dbu)]
            actual=patterns.get(layer+axis)
            if (not isinstance(actual,list) or len(actual)!=1 or len(actual[0])!=3
                or any(type(v) is not int for v in actual[0])):
                raise ValueError('missing/ambiguous exact routing grid')
            origin,count,pitch=actual[0]
            if min_widths is not None:
                want=expected_track_pattern(die[index],die[index+2],*expected,min_widths[layer])
                if actual[0]!=want:raise ValueError('routing grid differs from native edge-trim rule: '+layer+axis+' '+repr(actual[0])+' expected '+repr(want))
            elif [origin,pitch]!=expected or count<=0 or origin>die[index]+pitch or origin+(count-1)*pitch<die[index+2]-pitch:
                raise ValueError('routing grid pitch/origin/coverage differs')
    return patterns

def validate_port_shapes(ports, die, patterns):
    count=0
    for name,io,kind,net,pins in ports:
        if net is None:raise ValueError('unconnected logical port')
        if kind in ('POWER','GROUND'):continue
        boxes=[(status,box) for status,items in pins for box in items]
        if not boxes:raise ValueError('signal port lacks physical shape')
        for status,(layer,x0,y0,x1,y1) in boxes:
            if status not in ('PLACED','FIRM','LOCKED') or not (die[0]<=x0<x1<=die[2] and die[1]<=y0<y1<=die[3]):
                raise ValueError('signal pin unplaced/outside new die')
            if layer not in ('met2','met3'):raise ValueError('signal pin layer differs')
            axis='X' if layer=='met2' else 'Y';origin,_,pitch=patterns[layer+axis][0]
            center2=x0+x1 if axis=='X' else y0+y1
            if (center2-2*origin)%(2*pitch):raise ValueError('signal pin center off routing track')
        count+=1
    return dict(signalPorts=count,physicalPolicy=PIN_COMMAND,pgPhysicalPlacement='pending-PDN')

def restore_tracks_and_ports(design,block,technology,tracks_ref,evaluation_path):
    from pathlib import Path
    from physical_bringup_prepare import checked
    import checked_tcl_eval_v1 as tcl
    data=checked(tracks_ref)
    path=Path(tracks_ref['path'])
    expected=''.join('make_tracks '+name+' -x_offset '+format(v[0],'.2f')+' -x_pitch '+format(v[1],'.2f')+' -y_offset '+format(v[2],'.2f')+' -y_pitch '+format(v[3],'.2f')+'\n' for name,v in TRACKS.items())
    # The exact bound pinned platform policy; do not source arbitrary Tcl here.
    if data!=expected.encode('utf-8'):raise ValueError('original track policy source differs')
    assert_tracks_cleared(track_inventory(block,technology))
    tcl.evaluate(design,'source {'+str(path)+'}\n'+PIN_COMMAND,Path(evaluation_path).with_name('tracks-io-evaluation.json'))
    result=physical_grid(block,technology,Path(evaluation_path).with_name('physical-grid-witness.json'))
    checked(tracks_ref)
    return dict(result,tracks=tracks_ref)


def physical_grid(block,technology,evidence=None):
    patterns={}
    for name in TRACKS:
        layer=technology.findLayer(name);grid=block.findTrackGrid(layer) if layer else None
        if grid is None:raise ValueError('actual routing grid missing')
        for axis in ('X','Y'):
            patterns[name+axis]=[list(getattr(grid,'getGridPattern'+axis)(i)) for i in range(getattr(grid,'getNumGridPatterns'+axis)())]
    rect=block.getDieArea();die=[rect.xMin(),rect.yMin(),rect.xMax(),rect.yMax()]
    widths={name:technology.findLayer(name).getMinWidth() for name in TRACKS}
    ports=port_shapes(block)
    if evidence is not None:
        import json
        from pathlib import Path
        Path(evidence).write_text(json.dumps(dict(patterns=patterns,dieDbu=die,dbuPerUm=technology.getDbUnitsPerMicron(),minWidthDbu=widths,ports=ports),indent=2)+'\n')
    validate_track_patterns(patterns,die,technology.getDbUnitsPerMicron(),widths)
    ports=port_shapes(block);audit=validate_port_shapes(ports,die,patterns)
    return dict(patterns=patterns,dieDbu=die,minWidthDbu=widths,ports=ports,audit=audit)


def row_capacity(rows,actual):
    if not rows or any(r['orient']!='R0' for r in rows):raise ValueError('actual R0 rows required')
    area=sum((r['bbox'][2]-r['bbox'][0])*(r['bbox'][3]-r['bbox'][1]) for r in rows)
    cells=repaired_area(actual,set())
    if not 0<cells<area:raise ValueError('regenerated retained-row capacity insufficient')
    return dict(rowAreaDbu2=area,cellAreaIncludingNewTapsDbu2=cells,
                realizedRetainedRowOccupation=cells/area,
                geometricCoreUtilizationTargetPercent=30,
                interpretation='R0 filter removes MX capacity; actual retained-row utilization is not30%',
                legalPlacementVerified=False)


def track_inventory(block,technology):
    result={}
    for layer in technology.getLayers():
        grid=block.findTrackGrid(layer)
        if grid is not None:
            result[layer.getName()]={axis:[list(getattr(grid,'getGridPattern'+axis)(i))
                for i in range(getattr(grid,'getNumGridPatterns'+axis)())] for axis in ('X','Y')}
    return result

def assert_tracks_cleared(inventory):
    # Even a surviving empty dbTrackGrid is rejected: make_tracks must start fresh.
    if inventory:raise ValueError('old routing track grids not destroyed before regeneration')
    return dict(status='NO_OLD_DBTRACKGRID')


def rect_coords(rect):
    return [rect.xMin(),rect.yMin(),rect.xMax(),rect.yMax()]


def expected_track_pattern(low,high,offset,pitch,min_width):
    # Pinned InitFloorplan.cc makeTracks: edge tracks must fit half min-width.
    if any(type(v) is not int for v in (low,high,offset,pitch,min_width)) or high<=low or pitch<=0 or min_width<=0 or offset<0:
        raise ValueError('exact native track geometry required')
    if offset==0:offset=pitch
    count=(high-low-offset)//pitch+1;origin=low+offset
    if origin-min_width//2<low:origin+=pitch;count-=1
    if origin+(count-1)*pitch+min_width//2>high:count-=1
    if count<=0:raise ValueError('no usable native tracks')
    return [origin,count,pitch]
