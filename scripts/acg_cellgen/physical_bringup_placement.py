#!/usr/bin/env python3
"""Pure checks and reusable native placement stage; no process launcher or timing model."""
from collections import defaultdict
import heapq
import math


def rectangle(value):
    if type(value) not in (tuple,list) or len(value)!=4 or any(type(x) is not int for x in value):
        raise ValueError('integer DBU rectangle required')
    if value[2]<=value[0] or value[3]<=value[1]:raise ValueError('positive rectangle required')
    return tuple(value)


def audit_geometry(rows,instances,core):
    """Exact axis-aligned, single-height R0 diagnostic placement only."""
    core=rectangle(core);by_y={};capacity=0
    for row in rows:
        box=rectangle(row['bbox']);sw=row['siteWidth']
        if row['orient']!='R0' or type(sw) is not int or sw<=0 or (box[2]-box[0])%sw:
            raise ValueError('unsupported row/site')
        if box[1] in by_y:raise ValueError('split/duplicate row unsupported')
        if not (core[0]<=box[0]<box[2]<=core[2] and core[1]<=box[1]<box[3]<=core[3]):raise ValueError('row outside core')
        by_y[box[1]]=dict(row,bbox=box);capacity+=(box[2]-box[0])*(box[3]-box[1])
    prior=None
    for row in sorted(by_y.values(),key=lambda r:r['bbox'][1]):
        if prior is not None and row['bbox'][1]<prior:raise ValueError('row overlap')
        prior=row['bbox'][3]
    occupied=defaultdict(list);area=0;names=set()
    for inst in instances:
        if inst['name'] in names:raise ValueError('duplicate instance')
        names.add(inst['name']);b=rectangle(inst['bbox']);r=by_y.get(b[1])
        if inst['status'] not in ('PLACED','FIRM','LOCKED') or inst['orient']!='R0':raise ValueError('unplaced/unsupported orientation')
        if r is None or inst['site']!=r['site']:raise ValueError('instance absent from matching site row')
        q=r['bbox'];sw=r['siteWidth']
        if b[3]!=q[3] or not q[0]<=b[0]<b[2]<=q[2] or (b[0]-q[0])%sw or (b[2]-b[0])%sw:raise ValueError('instance row/grid/bounds mismatch')
        occupied[b[1]].append((b[0],b[2],inst['name']));area+=(b[2]-b[0])*(b[3]-b[1])
    for intervals in occupied.values():
        edge=None
        for lo,hi,name in sorted(intervals):
            if edge is not None and lo<edge:raise ValueError('instance overlap')
            edge=hi
    if not instances or not rows or area>capacity:raise ValueError('empty/insufficient placement capacity')
    return {'instances':len(instances),'rows':len(rows),'instanceAreaDbu2':area,'rowAreaDbu2':capacity}



def capacity(rows,instances):
    """Constructive longest-first width packing witness on actual retained rows."""
    if not rows or not instances:raise ValueError('empty row/instance inventory')
    heights={rectangle(r['bbox'])[3]-r['bbox'][1] for r in rows}
    sites={r['site'] for r in rows};widths={r['siteWidth'] for r in rows}
    if len(heights)!=1 or len(sites)!=1 or len(widths)!=1:raise ValueError('mixed row site/height unsupported')
    height=next(iter(heights));site=next(iter(sites));sw=next(iter(widths))
    bins=[];area=0
    for index,r in enumerate(rows):
        b=rectangle(r['bbox'])
        if r['orient']!='R0' or sw<=0 or (b[2]-b[0])%sw:raise ValueError('unsupported retained row')
        heapq.heappush(bins,(-(b[2]-b[0]),index))
    total=sum(-w*height for w,_ in bins);longest=0
    for inst in sorted(instances,key=lambda i:i['bbox'][2]-i['bbox'][0],reverse=True):
        b=rectangle(inst['bbox']);w=b[2]-b[0];longest=max(longest,w)
        if inst['site']!=site or b[3]-b[1]!=height or w%sw:raise ValueError('master does not fit actual retained site')
        space,index=heapq.heappop(bins);space=-space
        if w>space:raise ValueError('width fragmentation: no constructive row packing')
        heapq.heappush(bins,(-(space-w),index));area+=w*height
    if not 0<area<total:raise ValueError('insufficient retained row capacity')
    return {'rowAreaDbu2':total,'instanceAreaDbu2':area,'occupationFraction':area/total,
            'longestMasterWidthDbu':longest,'packingWitness':True,'retainedRows':len(rows)}


def placement_density(tool_lower_bound,occupation):
    if any(type(x) not in (int,float) or not math.isfinite(x) or not 0<x<1 for x in (tool_lower_bound,occupation)):
        raise ValueError('impossible placement lower bound/capacity')
    lower=max(tool_lower_bound,occupation)
    density=lower+(1-lower)*.10+.01
    if density>=1:raise ValueError('density margin exceeds retained capacity')
    return density


def retain_r0_rows(block):
    import odb
    original=list(block.getRows());removed=[]
    for row in original:
        orientation=str(row.getOrient())
        if orientation not in ('R0','MX'):raise ValueError('unexpected floorplan row orientation')
        if orientation=='MX':removed.append(row.getName())
    # Retain existing row geometry; never turn an unsupported reflection into R0.
    for row in original:
        if str(row.getOrient())=='MX':odb.dbRow.destroy(row)
    rows=list(block.getRows())
    if not rows:raise ValueError('no retained R0 rows')
    boxes=sorted((db_rect(r.getBBox()) for r in rows),key=lambda b:b[1])
    for a,b in zip(boxes,boxes[1:]):
        if b[1]-a[3]<min(a[3]-a[1],b[3]-b[1]):raise ValueError('R0 rows lack alternate-row gap')
    return {'originalRows':len(original),'retainedRows':len(rows),'removedMxRows':removed}


def commands(density, legalizer=None):
    if type(density) not in (int,float) or not 0<density<1:raise ValueError('density must be finite between zero and one')
    if legalizer not in (None, 'diamond-physical-displacement-v1'):raise ValueError('unsupported legalizer policy')
    detailed='detailed_placement' if legalizer is None else 'detailed_placement -use_diamond_legalizer -max_displacement {516 272}'
    # Same flags for both branches. No timing, resizer, buffering or mirror optimization.
    return ['place_pins -hor_layers met3 -ver_layers met2',
            'global_placement -density '+format(density,'.12g')+' -pad_left 0 -pad_right 0 -random_seed 0 -force_center_initial_place',
            'set_placement_padding -global -left 0 -right 0',
            detailed,'check_placement -verbose']



def execute_placement_phases(design, output, issued, checkpoint_metadata):
    """Durable phase timing and pre-legalization DB; never advertises GPL as legal."""
    import json,time,datetime,hashlib
    from pathlib import Path
    output=Path(output)
    phases=[]
    def save():
        (output/'phases.json').write_text(json.dumps(phases,indent=2)+'\n')
    def run(name,command):
        phase={'name':name,'command':command,'status':'running',
               'startedAtUtc':datetime.datetime.now(datetime.timezone.utc).isoformat()}
        phases.append(phase);save();start=time.monotonic()
        try:design.evalTclString(command)
        except BaseException:
            phase.update(status='failed',elapsedSeconds=time.monotonic()-start);save();raise
        phase.update(status='completed',elapsedSeconds=time.monotonic()-start);save()
    run('global-placement',issued[1])
    run('padding',issued[2])
    # Save before the potentially expensive legalizer, even if it is later killed.
    refs={}
    for name,writer in [('global.odb',design.writeDb),('global.def',design.writeDef)]:
        path=output/name;writer(str(path));h=hashlib.sha256()
        with path.open('rb') as stream:
            for part in iter(lambda:stream.read(1024*1024),b''):h.update(part)
        if path.stat().st_size<=0:raise ValueError('empty global-placement checkpoint')
        refs[name]={'path':str(path),'sha256':h.hexdigest()}
    (output/'global-checkpoint.json').write_text(json.dumps(dict(checkpoint_metadata,
        schemaVersion='acg.physical-global-checkpoint.v1',files=refs,
        globalPlacementCompleted=True,legalPlacementVerified=False,
        eligibleForPpa=False,eligibleForFlow=False),indent=2)+'\n')
    run('detailed-placement',issued[3])
    run('check-placement',issued[4])


def connectivity(block):
    """Exact real logical/PG attachment identities, invariant under physical placement."""
    insts=[]
    for i in block.getInsts():
        pins=[]
        for t in i.getITerms():
            if t.getNet() is None:raise ValueError('unconnected instance pin')
            pins.append((t.getMTerm().getName(),t.getNet().getName()))
        insts.append((i.getName(),i.getMaster().getName(),tuple(sorted(pins))))
    ports=[]
    for t in block.getBTerms():
        if t.getNet() is None:raise ValueError('unconnected top port')
        ports.append((t.getName(),t.getNet().getName(),str(t.getIoType()),str(t.getSigType())))
    pg=[]
    for n in block.getNets():
        if str(n.getSigType()) in ('POWER','GROUND'):
            if not n.isSpecial():raise ValueError('PG must remain native SpecialNet')
            pg.append((n.getName(),str(n.getSigType()),n.isSpecial()))
    return {'instances':sorted(insts),'ports':sorted(ports),'pg':sorted(pg)}


def db_rect(r):return [r.xMin(),r.yMin(),r.xMax(),r.yMax()]


def geometry(block):
    rows=[{'bbox':db_rect(r.getBBox()),'siteWidth':r.getSite().getWidth(),
           'site':r.getSite().getName(),'orient':str(r.getOrient())} for r in block.getRows()]
    inst=[{'name':i.getName(),'bbox':db_rect(i.getBBox()),'site':i.getMaster().getSite().getName(),
           'orient':str(i.getOrient()),'status':str(i.getPlacementStatus())} for i in block.getInsts()]
    return rows,inst,db_rect(block.getCoreArea())



def audit_io(block,expected,require_signal_geometry=True):
    counts={'signal':0,'pg':0}
    for term in block.getBTerms():
        pg=str(term.getSigType()) in ('POWER','GROUND')
        counts['pg' if pg else 'signal']+=1
        if not pg and require_signal_geometry and not any(pin.getBoxes() for pin in term.getBPins()):
            raise ValueError('IO placer left signal port without physical pin')
    if counts!=expected:raise ValueError('actual input IO inventory mismatch')
    return dict(counts,pgPhysicalPlacement='pending-PDN')


def place_stage(design,output,tracks,io_counts,legalizer=None):
    """Reuse inside a separately bounded pinned native caller; not a launcher.

    Rows must already satisfy an explicitly reviewed R0-only policy. Never changes
    row orientations or admits a missing master symmetry itself.
    """
    import json
    from pathlib import Path
    from physical_bringup_prepare import checked
    output=Path(output);output.mkdir(exist_ok=False)
    checked(tracks)
    block=design.getBlock();before=connectivity(block)
    audit_io(block,io_counts,False)
    row_filter=retain_r0_rows(block)
    rows,inst,core=geometry(block)
    packing=capacity(rows,inst)
    if any(r['orient']!='R0' for r in rows):raise ValueError('reviewed R0-only row policy required')
    row_area=sum((r['bbox'][2]-r['bbox'][0])*(r['bbox'][3]-r['bbox'][1]) for r in rows)
    inst_area=sum((i['bbox'][2]-i['bbox'][0])*(i['bbox'][3]-i['bbox'][1]) for i in inst)
    if not 0<inst_area<row_area:raise ValueError('insufficient retained row capacity')
    # Pin placer needs actual track grids, not an invented pin coordinate grid.
    design.evalTclString('source {'+tracks['path']+'}')
    design.evalTclString(commands(.5)[0])
    density=float(design.evalTclString('gpl::get_global_placement_uniform_density -pad_left 0 -pad_right 0'))
    tool_lower_bound=density
    density=placement_density(tool_lower_bound,packing['occupationFraction'])
    issued=commands(density,legalizer)
    execute_placement_phases(design,output,issued,{'tracks':tracks,'commands':issued[:3],
        'rowFilter':row_filter,'packing':packing,'density':density,'legalizer':legalizer})
    if connectivity(block)!=before:raise ValueError('native placement changed exact connectivity/master/PG identities')
    audit=audit_geometry(*geometry(block))
    io=audit_io(block,io_counts)
    checked(tracks)
    design.writeDb(str(output/'placed.odb'));design.writeDef(str(output/'placed.def'))
    (output/'placement.json').write_text(json.dumps({'diagnosticOnly':True,'eligibleForPpa':False,'eligibleForFlow':False,
        'commands':issued,'tracks':tracks,'audit':audit,'rowFilter':row_filter,'packing':packing,
        'toolUniformDensityLowerBound':tool_lower_bound,'density':density,'io':io,'connectivityExact':True,
        'libertyRead':False,'timingDriven':False,'pgContinuityVerified':False,'pdnRun':False,'routeRun':False},indent=2)+'\n')
    return audit


def validate_request(ref):
    import json
    from pathlib import Path
    from physical_bringup_prepare import checked
    value=json.loads(checked(ref))
    if set(value)!={'schemaVersion','executable','helper','tracks','dependencies','policy','branches'} or value['schemaVersion'] not in ('acg.physical-placement-request.v1','acg.physical-placement-request.v2'):raise ValueError('exact placement request required')
    expected_policy={'rowPolicy':'retain-r0-with-alternate-gap-v1','timeoutSeconds':120,'threads':1,'timingDriven':False,'densityAddon':.10,'densityExtra':.01,'seed':0}
    if value['schemaVersion']=='acg.physical-placement-request.v2':
        expected_policy.update(timeoutSeconds=300,legalizer='diamond-physical-displacement-v1',maxDisplacementMicrons=[516,272])
    if json.dumps(value['policy'],sort_keys=True)!=json.dumps(expected_policy,sort_keys=True):raise ValueError('unsupported common placement policy')
    if set(value['branches'])!={'reference','treatment'}:raise ValueError('both actual stage inputs required')
    for key in ('executable','helper','tracks'):checked(value[key])
    if Path(value['helper']['path']).resolve()!=Path(__file__).resolve():raise ValueError('placement helper identity mismatch')
    expected=[Path(__file__).with_name(n).resolve() for n in ('physical_bringup_prepare.py','support_role_resolver.py')]
    if [Path(r['path']).resolve() for r in value['dependencies']]!=expected:raise ValueError('dependency closure mismatch')
    for r in value['dependencies']:checked(r)
    for branch,spec in value['branches'].items():
        if set(spec)!={'odb','checkpoint','receipt','ioCounts'}:raise ValueError('exact actual floorplan refs required')
        for key in ('odb','checkpoint','receipt'):checked(spec[key])
        if set(spec['ioCounts'])!={'signal','pg'} or any(type(n) is not int or n<0 for n in spec['ioCounts'].values()):raise ValueError('typed input IO counts required')
        checkpoint=json.loads(checked(spec['checkpoint']))
        if checkpoint.get('branch')!=branch:raise ValueError('floorplan branch mismatch')
        if sum(spec['ioCounts'].values())!=checkpoint.get('bterms'):raise ValueError('floorplan IO count mismatch')
        if checkpoint.get('placed') is not False or checkpoint.get('routeRun') is not False or checkpoint.get('libertyRead') is not False:raise ValueError('unexpected input stage')
    return value


def native_main():
    import os,json
    from pathlib import Path
    from openroad import Tech,Design
    from physical_bringup_prepare import checked
    ref={'path':os.environ['ACG_PLACEMENT_REQUEST'],'sha256':os.environ['ACG_PLACEMENT_REQUEST_SHA256']}
    request=validate_request(ref);branch=os.environ['ACG_PLACEMENT_BRANCH']
    if branch not in request['branches']:raise ValueError('unknown physical branch')
    output=Path(os.environ['ACG_PLACEMENT_OUTPUT']);output.mkdir(exist_ok=False)
    tech=Tech();design=Design(tech);design.readDb(request['branches'][branch]['odb']['path'])
    result=place_stage(design,output/'stage',request['tracks'],request['branches'][branch]['ioCounts'],request['policy'].get('legalizer'))
    validate_request(ref)
    (output/'result.json').write_text(json.dumps({'branch':branch,'audit':result,'eligibleForPpa':False,'eligibleForFlow':False},indent=2)+'\n')


if __name__=='__main__':native_main()
