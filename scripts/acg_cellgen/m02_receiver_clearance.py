"""Read a checked route in OpenROAD Python and propose horizontal clearance trials."""
import json
import os
from pathlib import Path
import re
import sys
from collections import defaultdict
from decimal import Decimal

import odb
import openroad

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pdn_landing_odb_v1 import rect
from m02_marker_local_geometry import verified


def overlaps(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def via_boxes(wire):
    dec = odb.dbWireDecoder()
    dec.begin(wire)
    shape = odb.dbShape()
    while True:
        op = dec.next()
        if op == dec.END_DECODE:
            return
        if op not in (dec.TECH_VIA, dec.VIA):
            continue
        wire.getShape(dec.getJunctionId(), shape)
        via = shape.getTechVia() or shape.getVia()
        x, y = shape.getViaXY()
        for b in via.getBoxes():
            layer, (l, bottom, r, top) = rect(b)
            yield layer, [x+l, y+bottom, x+r, y+top]


def supply_boxes(inst):
    transform = inst.getTransform()
    for term in inst.getMaster().getMTerms():
        if term.getSigType() not in ('POWER', 'GROUND'):
            continue
        for pin in term.getMPins():
            for b in pin.getGeometry():
                if not b.getTechLayer():
                    continue
                a, z = odb.Point(b.xMin(), b.yMin()), odb.Point(b.xMax(), b.yMax())
                transform.apply(a)
                transform.apply(z)
                xs = sorted([a.getX(), z.getX()])
                ys = sorted([a.getY(), z.getY()])
                yield term.getName(), b.getTechLayer().getName(), [xs[0], ys[0], xs[1], ys[1]]


def spacing_by_net(report, units, expected):
    records = report.splitlines()
    if len(records) != 3 * expected:
        raise ValueError('native marker count differs from route receipt')
    grouped = defaultdict(list)
    for i in range(0, len(records), 3):
        rule, sources, bounds = records[i:i+3]
        if not rule.startswith('violation type: ') or not sources.lstrip().startswith('srcs:'):
            raise ValueError('invalid native marker')
        if rule != 'violation type: Metal Spacing':
            continue
        m = re.fullmatch(r'\s*bbox = \(([-.\d]+), ([-.\d]+)\) - \(([-.\d]+), ([-.\d]+)\) on Layer (\S+)', bounds)
        if not m:
            raise ValueError('invalid spacing marker bounds')
        coords = [Decimal(v)*units for v in m.groups()[:4]]
        if any(int(v) != v for v in coords):
            raise ValueError('unexpected marker coordinates')
        for net in {s[4:] for s in sources.split() if s.startswith('net:')}:
            grouped[net].append((m[5],list(map(int,coords))))
    return grouped


def candidates(db, term, markers, vias):
    inst = term.getInst()
    rails = list(supply_boxes(inst))
    pitch = inst.getMaster().getSite().getWidth()
    proposals = []
    for layer, marker in markers:
        spacing = db.getTech().findLayer(layer).getSpacing()
        for via_layer, via in vias:
            if via_layer != layer or not overlaps(via, marker):
                continue
            for rail, rail_layer, box in rails:
                if rail_layer != layer or not overlaps(box, marker):
                    continue
                gap = max(via[1]-box[3], box[1]-via[3], 0)
                horizontal = max(via[0]-box[2], box[0]-via[2], 0)
                # A spacing marker can also join diagonally separated corners.
                # The native marker establishes the violation; this bounds the trial.
                if gap <= 0 or horizontal**2 + gap**2 >= spacing**2:
                    continue
                right = (via[2]-box[0]+spacing+pitch-1)//pitch
                # Choose the smallest whole-site movement that opens a horizontal gap.
                left = -((box[2]-via[0]+spacing+pitch-1)//pitch)
                sites = min([left, right], key=abs)
                proposals.append(dict(layer=layer, marker=marker, rail=rail, railBox=box,
                                      viaBox=via, verticalGap=gap, horizontalGap=horizontal, nominalSpacing=spacing,
                                      sites=sites, dx=sites*pitch))
    return dict(instance=inst.getName(), pin=term.getMTerm().getName(), net=term.getNet().getName(),
                sitePitch=pitch, proposals=proposals)


def check_placement_trial(design, receivers):
    """Check the combined candidate positions in memory on the inspected database."""
    offsets = defaultdict(set)
    for receiver in receivers:
        offsets[receiver['instance']].update(p['dx'] for p in receiver['proposals'])
    moves = []
    skipped = {}
    for name, values in sorted(offsets.items()):
        inst = design.getBlock().findInst(name)
        if inst.getPlacementStatus() != 'PLACED':
            skipped[name] = 'instance is not movable'
            continue
        if min(values) <= 0 <= max(values):
            skipped[name] = 'markers require incompatible horizontal shifts'
            continue
        dx = max(values,key=abs)
        x,y = inst.getLocation()
        moves.append(dict(instance=name,master=inst.getMaster().getName(),
                          fromDbu=[x,y],toDbu=[x+dx,y],dx=dx))
    trial = dict(moves=moves,skipped=skipped)
    if moves:
        def check():
            code = design.evalTclString('catch {check_placement} m02_clearance_status')
            return dict(legal=str(code)=='0',message=str(design.evalTclString('set m02_clearance_status')))
        trial['originalPlacement'] = check()
        for move in moves:
            design.getBlock().findInst(move['instance']).setLocation(*move['toDbu'])
        trial['candidatePlacement'] = check()
    return trial


def propose(receipt, name=None, pin=None):
    if bool(name) != bool(pin):
        raise ValueError('specify both instance and pin, or neither to inspect all receivers')
    record = json.loads(receipt.read_text())
    row = record.get('finalRouteInspection', record)
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(verified(row['database'])))
    db = tech.getDB()
    block = design.getBlock()
    units = block.getDbUnitsPerMicron()
    grouped = spacing_by_net(verified(row['markers']).read_text(), units, row['routingViolations'])
    result = dict(database=row['database'], markers=row['markers'], dbuPerMicron=units)
    if name:
        inst = block.findInst(name)
        term = inst.findITerm(pin) if inst else None
        if not term or not term.getNet() or not term.getNet().getWire():
            raise ValueError('receiver pin lacks a routed net')
        net = term.getNet()
        result.update(candidates(db, term, grouped.get(net.getName(), []), list(via_boxes(net.getWire()))))
        return result
    receivers = []
    for net_name, markers in sorted(grouped.items()):
        net = block.findNet(net_name)
        if not net or not net.getWire() or net.getSigType() != 'SIGNAL':
            continue
        vias = list(via_boxes(net.getWire()))
        for term in net.getITerms():
            if term.getMTerm().getIoType() != 'INPUT' or not term.getInst().getMaster().getSite():
                continue
            match = candidates(db, term, markers, vias)
            if match['proposals']:
                receivers.append(match)
    result['receivers'] = receivers
    result['placementTrial'] = check_placement_trial(design, receivers)
    return result


if __name__ == '__main__':
    result = propose(Path(os.environ['M02_ROUTE_RECEIPT']), os.getenv('M02_INSTANCE'), os.getenv('M02_PIN'))
    Path(os.environ['M02_CLEARANCE_OUTPUT']).write_text(json.dumps(result, indent=2)+'\n')
