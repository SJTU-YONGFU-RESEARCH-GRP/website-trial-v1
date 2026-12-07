"""Check experimentally verified receiver moves against whole-chip placement and global guides."""
import json
import os
from pathlib import Path
import sys
import argparse
import subprocess

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_ibex_finish_from_floorplan import checked,ref,save


def inventory(block):
    return {i.getName():(i.getMaster().getName(),i.getOrient(),*i.getLocation()) for i in block.getInsts()}


def local(path):
    import openroad
    tech=openroad.Tech()
    design=openroad.Design(tech)
    design.readDb(str(path))
    return inventory(design.getBlock())


def rectangle(box):
    return [box.xMin(),box.yMin(),box.xMax(),box.yMax()]


def guide_coverage(term,net):
    box=rectangle(term.getBBox())
    guides=[rectangle(g.getBox()) for g in net.getGuides()]
    overlapping=[b for b in guides if max(b[0],box[0])<min(b[2],box[2]) and max(b[1],box[1])<min(b[3],box[3])]
    return dict(pinBounds=box,totalGuides=len(guides),overlappingGuideBounds=overlapping)


def inspect(global_route,original,comparison,output):
    import odb
    import openroad
    receipt=json.loads(comparison.read_text())
    case=receipt['results']['candidate']['inspection']
    if not case['clean'] or case['routingViolations'] or not case['designIsRouted']:
        raise ValueError('Expected clean locally routed candidate')
    before=local(original)
    after=local(checked(case['database']))
    if before.keys()!=after.keys():
        raise ValueError('Different local cell populations')
    tech=openroad.Tech()
    design=openroad.Design(tech)
    source=json.loads(global_route.read_text())['database']
    design.readDb(str(checked(source)))
    block=design.getBlock()
    full=inventory(block)
    if any(full.get(n)!=p for n,p in before.items()):
        raise ValueError('Local input differs from whole-block placement')
    moves={}
    incident={}
    for name,old in before.items():
        new=after[name]
        if old==new:
            continue
        inst=block.findInst(name)
        if old[:2]!=new[:2] or old[3]!=new[3] or inst.getPlacementStatus()!='PLACED':
            raise ValueError('Expected horizontal moves on placed instances')
        terms=[t for t in inst.getITerms() if t.getNet() and t.getNet().getSigType() not in ('POWER','GROUND')]
        original_guides={t.getMTerm().getName():guide_coverage(t,t.getNet()) for t in terms}
        inst.setLocation(*new[2:])
        moves[name]=dict(master=old[0],orientation=old[1],original=old[2:],candidate=new[2:])
        for t in terms:
            net=t.getNet()
            pin=t.getMTerm().getName()
            row=incident.setdefault(net.getName(),dict(terminals=sorted(i.getInst().getName()+'/'+i.getMTerm().getName() for i in net.getITerms()),movedPins={}))
            row['movedPins'][name+'/'+pin]=dict(original=original_guides[pin],candidate=guide_coverage(t,net))
    if not moves or str(design.evalTclString('catch {check_placement} reason'))!='0':
        raise ValueError('Expected a legal whole-chip trial with moved receivers')
    summary=dict(database=source,globalRoute=ref(global_route),localSource=ref(original),comparison=ref(comparison),
                 wholePlacementLegal=True,instances=len(full),moves=moves,incidentNets=incident)
    if os.environ.get('M02_WHOLE_CHECKPOINT'):
        from m02_detail_snapshot_inventory import inventory as snapshot_inventory
        checkpoint=Path(os.environ['M02_WHOLE_CHECKPOINT']).resolve()
        if checkpoint.exists():
            raise ValueError('Whole-chip checkpoint path must be new')
        design.writeDb(str(checkpoint))
        expected=dict(full)
        expected.update({n:after[n] for n in moves})
        if local(checkpoint)!=expected:
            raise ValueError('Reopened whole-chip receiver positions differ')
        baseline=snapshot_inventory(checked(source))
        updated=snapshot_inventory(checkpoint)
        if any(baseline[k]!=updated[k] for k in ('top','instances','nets','wiredSignalNets','connectivitySha256')):
            raise ValueError('Whole-chip connectivity changed during placement trial')
        summary.update(wholeCheckpoint=ref(checkpoint),sourceInventory=baseline,candidateInventory=updated)
    if os.environ.get('M02_EXTRACT_PLACED'):
        destination=Path(os.environ['M02_EXTRACT_PLACED']).resolve()
        if destination.exists() or destination==Path(source['path']).resolve():
            raise ValueError('Expected a fresh path for local routing input')
        boxes=[]
        ends=set()
        for name in incident:
            net=block.findNet(name)
            ends.update(t.getInst().getName() for t in net.getITerms())
            boxes.extend(rectangle(g.getBox()) for g in net.getGuides())
        margin=10*block.getDbUnitsPerMicron()
        for net in list(block.getNets()):
            if net.getName() not in incident and net.getSigType() not in ('POWER','GROUND'):
                odb.dbNet_destroy(net)
        for inst in list(block.getInsts()):
            if inst.getName() in ends:
                continue
            l,b,r,t=rectangle(inst.getBBox())
            if not any(l<=x1+margin and r>=x0-margin and b<=y1+margin and t>=y0-margin for x0,y0,x1,y1 in boxes):
                odb.dbInst_destroy(inst)
        design.writeDb(str(destination))
        summary.update(extractedPlacement=ref(destination),retainedInstances=len(block.getInsts()),guideMarginDbu=margin)
    save(output,summary)


def route_incident(global_route,original,comparison,output,executable,whole_checkpoint=False):
    from m02_sampled_routing_recovery import inspect_snapshot_final_route
    output.mkdir(parents=True,exist_ok=False)
    report=output/'full-guide-readback.json'
    env=dict(os.environ,M02_GLOBAL_ROUTE=str(global_route),M02_ORIGINAL=str(original),M02_COMPARISON=str(comparison),
             M02_OUTPUT=str(report),M02_EXTRACT_PLACED=str(output/'placed.odb'))
    if whole_checkpoint:
        env['M02_WHOLE_CHECKPOINT']=str(output/'whole-placement.odb')
    with (output/'expand.log').open('w') as log:
        subprocess.run([executable,'-no_init','-threads','1','-python','-exit',Path(__file__).resolve()],
                       env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    geometry=json.loads(report.read_text())
    driver=Path(__file__).with_name('m02_replay_receiver_trial.tcl').resolve()
    with (output/'route.log').open('w') as log:
        subprocess.run([executable,'-no_init','-threads','1','-exit',driver],cwd=output,
                       env=dict(os.environ,M02_TRIAL_COUNT='0',M02_TRIAL_MOVE='0',
                                M02_TRIAL_DB=str(checked(geometry['extractedPlacement']))),
                       stdout=log,stderr=subprocess.STDOUT,timeout=180,check=True)
    row=inspect_snapshot_final_route(output/'routed.odb',executable,output,60)
    same=checked(row['markers']).read_bytes()==(output/'native.drc').read_bytes()
    guide_check=None
    if whole_checkpoint:
        from m02_ibex_finish_evidence import verify_guides
        guide_check=verify_guides(checked(geometry['wholeCheckpoint']),checked(json.loads(global_route.read_text())['guide']),executable)
    valid=same and row['clean'] and row['wiredSignals']==len(geometry['incidentNets'])
    save(output/'route-check.json',dict(source=ref(report),driver=ref(driver),routeLog=ref(output/'route.log'),
                                       inspection=row,nativeMarkersMatch=same,localRoutePassed=valid,wholeGuideReadback=guide_check))
    if not valid:
        raise ValueError('Affected nets did not pass independent routing checks: '+str(output/'route-check.json'))


def inspect_checkpoint_access(route_check, executable):
    from m02_sampled_routing_recovery import inspect_saved_detail_access

    trial = json.loads(route_check.read_text())
    geometry = json.loads(checked(trial['source']).read_text())
    if not (trial['localRoutePassed'] and trial['nativeMarkersMatch']
            and trial.get('wholeGuideReadback') and geometry['wholePlacementLegal']):
        raise ValueError('Expected a verified whole-chip receiver trial')
    candidate = checked(geometry['wholeCheckpoint'])
    access = inspect_saved_detail_access(candidate, executable)
    result = dict(routeCheck=ref(route_check), access=access)
    save(route_check.with_name('whole-placement-access.json'), result)
    return result


if __name__=='__main__':
    if 'M02_GLOBAL_ROUTE' in os.environ:
        inspect(*(Path(os.environ['M02_'+k]).resolve() for k in ('GLOBAL_ROUTE','ORIGINAL','COMPARISON','OUTPUT')))
    elif sys.argv[1:2] == ['--inspect-checkpoint-access']:
        parser = argparse.ArgumentParser(description='Read saved pin access after moving the receivers')
        parser.add_argument('--inspect-checkpoint-access', type=Path, required=True)
        parser.add_argument('openroad', type=Path)
        args = parser.parse_args()
        inspect_checkpoint_access(args.inspect_checkpoint_access.resolve(), args.openroad.resolve())
    else:
        parser=argparse.ArgumentParser(description=__doc__)
        for key in ('global_route','original','comparison','output','openroad'):
            parser.add_argument(key,type=Path)
        parser.add_argument('--whole-checkpoint',action='store_true')
        args=parser.parse_args()
        route_incident(args.global_route.resolve(),args.original.resolve(),args.comparison.resolve(),args.output.resolve(),args.openroad.resolve(),args.whole_checkpoint)
