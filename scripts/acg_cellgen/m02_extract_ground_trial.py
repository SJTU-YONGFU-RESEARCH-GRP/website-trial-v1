"""Extract recurrent spacing targets with their original pin placements and routing guides."""
import json
import os
import sys
from pathlib import Path

import odb
import openroad

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_ibex_finish_from_floorplan import checked, ref
from m02_trial_row_ground_width import narrow_row_rails
from m02_placed_rail_contacts import bounds


def extract(source, target, adjacent=False, rail='VSS', adjacent_margin_dbu=1000):
    if adjacent_margin_dbu < 0:
        raise ValueError('Adjacent instance margin must be nonnegative')
    receipt = json.loads(source.read_text())
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(checked(receipt['inspectedDatabase'])))
    block = design.getBlock()
    design.evalTclString('source {'+str(Path(__file__).with_name('m02_route_supply_completion.tcl').resolve())+'}')
    groups = [c for c in receipt['recurringSpacingCandidates'] if c['connectedPinHits']
              and c['rail']==rail and c['layer']=='met1']
    nets = {c['net'] for c in groups}
    if not nets or block.getDbUnitsPerMicron()!=1000:
        raise ValueError('Expected met1 target nets on the measured grid')
    target_nets = nets.copy()
    neighbors = []
    if adjacent:
        drivers = {pin['instance'] for group in groups for hit in group['connectedPinHits']
                   for pin in hit['connectedPins']}
        windows = [bounds(block.findInst(name).getBBox()) for name in sorted(drivers)]
        margin = adjacent_margin_dbu
        for inst in block.getInsts():
            a,b,A,B = bounds(inst.getBBox())
            if any(a<=X+margin and A>=x-margin and b<=Y+margin and B>=y-margin for x,y,X,Y in windows):
                neighbors.append(inst.getName())
                for term in inst.getITerms():
                    linked = term.getNet()
                    if linked and linked.getSigType()=='SIGNAL' and linked.getGuides():
                        nets.add(linked.getName())
    pins = set()
    guides = []
    terminals = {}
    for name in sorted(nets):
        net = block.findNet(name)
        terminals[name] = sorted(t.getInst().getName()+'/'+t.getMTerm().getName() for t in net.getITerms())
        pins.update(t.getInst().getName() for t in net.getITerms())
        boxes = [bounds(g.getBox()) for g in net.getGuides()]
        if not boxes or not terminals[name]:
            raise ValueError('Missing native guides or terminals for '+name)
        if name in target_nets:
            guides.extend(boxes)
    for net in list(block.getNets()):
        if net.getName() not in nets and net.getSigType() not in ('GROUND','POWER'):
            odb.dbNet_destroy(net)
    margin = 10*block.getDbUnitsPerMicron()
    for inst in list(block.getInsts()):
        if inst.getName() in pins:
            continue
        a,b,A,B = bounds(inst.getBBox())
        if not any(a<=X+margin and A>=x-margin and b<=Y+margin and B>=y-margin for x,y,X,Y in guides):
            odb.dbInst_destroy(inst)
    target.mkdir(parents=True,exist_ok=False)
    result = dict(source=ref(source),database=receipt['inspectedDatabase'],targetMarkers=groups,terminals=terminals,
                  guideCount=len(guides),guideMarginDbu=margin,retainedInstances=len(block.getInsts()))
    if adjacent:
        result.update(adjacentInstances=sorted(neighbors),adjacentMarginDbu=adjacent_margin_dbu,
                      retainedSignalNets=len(nets))
    for name in ('baseline','candidate'):
        folder = target/name
        folder.mkdir()
        if name=='candidate':
            count = len(narrow_row_rails(block,rail,20 if rail=='VDD' else 50))
            result['changedPowerRows' if rail=='VDD' else 'changedGroundRows']=count
        path = folder/'input.odb'
        design.writeDb(str(path))
        result[name]=ref(path)
    (target/'extraction.json').write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':
    extract(Path(os.environ['INPUT']),Path(os.environ['M02_LOCAL_TRIAL']),os.getenv('M02_LOCAL_ADJACENT')=='1',
            os.getenv('M02_LOCAL_RAIL','VSS'),int(os.getenv('M02_LOCAL_ADJACENT_MARGIN_DBU','1000')))
