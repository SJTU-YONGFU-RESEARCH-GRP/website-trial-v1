"""Measure implicated buffer pin clearances and trial rail widths on placed geometry."""
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

import openroad

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m02_ibex_finish_from_floorplan import checked, ref
from m02_placed_rail_contacts import bounds, transformed, overlaps


def measure(source):
    receipt = json.loads(source.read_text())
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(checked(receipt['inspectedDatabase'])))
    block = design.getBlock()
    units = block.getDbUnitsPerMicron()
    rules = tech.getDB().getTech().findLayer('met1')
    spacing = rules.getSpacing()
    grid = tech.getDB().getTech().getManufacturingGrid()
    if not 0 < grid <= spacing:
        raise ValueError('Missing met1 spacing or manufacturing grid')
    targets = {(pin['master'], pin['pin']) for group in receipt['recurringSpacingCandidates']
               if group['rail'] == 'VSS' and group['layer'] == 'met1'
               for hit in group['connectedPinHits'] for pin in hit['connectedPins']}
    if not targets:
        raise ValueError('No met1 buffer pin targets')
    rows = defaultdict(list)
    for wire in block.findNet('VSS').getSWires():
        for shape in wire.getWires():
            if shape.isVia() or shape.getTechLayer().getName() != 'met1':
                continue
            box = bounds(shape)
            if box[2]-box[0] <= box[3]-box[1]:
                continue
            for row in range((box[1]-units)//units, (box[3]+units)//units+1):
                rows[row].append(box)
    groups = defaultdict(Counter)
    counts = Counter()
    for inst in block.getInsts():
        master = inst.getMaster()
        for name, pin in targets:
            if master.getName() != name:
                continue
            key = (name, pin, inst.getOrient())
            counts[key] += 1
            def rectangles(label):
                term = master.findMTerm(label)
                return [transformed(bounds(box), inst.getTransform()) for mp in term.getMPins()
                        for box in mp.getGeometry() if not box.isVia() and box.getTechLayer().getName() == 'met1']
            candidates = []
            for x, y, X, Y in rectangles(pin):
                nearby = {b for row in range(y//units,Y//units+1) for b in rows[row]}
                for rail in nearby:
                    a,b,A,B = rail
                    if min(X,A)>max(x,a):
                        candidates.append((max(y-B,b-Y,0),rail))
            if not candidates:
                continue
            gap, rail = min(candidates)
            inset = max(0, ((spacing-gap+grid-1)//grid)*grid)
            a,b,A,B = rail
            narrowed = (a,b+inset,A,B-inset)
            net = inst.findITerm('VSS').getNet()
            supply = net.getName() if net else '(unassigned)'
            ground_shapes = rectangles('VSS')
            original_contact = any(overlaps(box,rail) for box in ground_shapes)
            trial_contact = any(overlaps(box,narrowed) for box in ground_shapes)
            groups[key][(gap,B-b,B-b-2*inset,supply,original_contact,trial_contact)] += 1
    return dict(source=ref(source), database=receipt['inspectedDatabase'], layer='met1',rail='VSS',
                dbuPerMicron=units,baseSpacing=spacing,manufacturingGrid=grid,
                groups=[dict(master=k[0],pin=k[1],orientation=k[2],instances=n,
                             measurements=[dict(instances=v,gap=g,originalWidth=w,trialWidth=t,
                                                groundNet=supply, originalGroundOverlap=original, trialGroundOverlap=trial)
                                           for (g,w,t,supply,original,trial),v in sorted(groups[k].items())])
                        for k,n in sorted(counts.items())])


if __name__ == '__main__':
    source = Path(os.environ['INPUT']).resolve()
    Path(os.environ['M02_CLEARANCE_OUTPUT']).write_text(json.dumps(measure(source),indent=2)+'\n')
