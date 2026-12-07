"""Run in OpenROAD -python to resolve detailed-route markers to master-local geometry."""
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import odb
import openroad


def verified(reference):
    path = Path(reference['path'])
    if hashlib.sha256(path.read_bytes()).hexdigest() != reference['sha256']:
        raise ValueError(f'File differs from recorded input: {path}')
    return path


def local_box(inst, box):
    transform = inst.getTransform()
    origin, unit_x, unit_y = (odb.Point(*p) for p in [(0, 0), (1, 0), (0, 1)])
    for p in (origin, unit_x, unit_y):
        transform.apply(p)
    def inverse(x, y, unit):
        return (x-origin.getX())*(unit.getX()-origin.getX()) + (y-origin.getY())*(unit.getY()-origin.getY())
    x0, y0, x1, y1 = box
    xs = sorted((inverse(x0, y0, unit_x), inverse(x1, y1, unit_x)))
    ys = sorted((inverse(x0, y0, unit_y), inverse(x1, y1, unit_y)))
    return xs[0], ys[0], xs[1], ys[1]


def shapes(master):
    result = defaultdict(list)
    def add(box, label):
        layer = box.getTechLayer()
        if layer:
            result[layer.getName()].append((label, (box.xMin(), box.yMin(), box.xMax(), box.yMax())))
    for box in master.getObstructions():
        add(box, 'OBS')
    for term in master.getMTerms():
        for pin in term.getMPins():
            for box in pin.getGeometry():
                add(box, term.getName())
    return result


def analyze(source, master_name):
    receipt = json.loads(source.read_text())
    db = verified(receipt['database'])
    report = verified(receipt['report'])
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(db))
    block = design.getBlock()
    instances = {i.getName(): i for i in block.getInsts() if i.getMaster().getName() == master_name}
    inventory = shapes(next(iter(instances.values())).getMaster())
    units = block.getDbUnitsPerMicron()
    lines = report.read_text().splitlines()
    hits, rules = Counter(), Counter()
    examples = {}
    pin_counts = defaultdict(Counter)
    locations = defaultdict(set)
    for rule, sources, bbox in zip(lines[::3], lines[1::3], lines[2::3]):
        ids = {s[5:] for s in sources.split() if s.startswith('inst:') and s[5:] in instances}
        if not ids:
            continue
        match = re.fullmatch(r'\s*bbox = \(([-.\d]+), ([-.\d]+)\) - \(([-.\d]+), ([-.\d]+)\) on Layer (\S+)', bbox)
        coords = [Decimal(s)*units for s in match.groups()[:4]]
        if any(int(c) != c for c in coords):
            raise ValueError('Marker off database grid')
        layer = match[5]
        for name in sorted(ids):
            left, bottom, right, top = local_box(instances[name], list(map(int, coords)))
            nets = {s[4:] for s in sources.split() if s.startswith('net:')}
            pins = sorted(t.getMTerm().getName() for t in instances[name].getITerms()
                          if t.getNet() and t.getNet().getName() in nets)
            matches = [(label, box) for label, box in inventory[layer]
                       if box[0]<=right and left<=box[2] and box[1]<=top and bottom<=box[3]]
            labels = '+'.join(sorted({label for label, box in matches})) or 'no intersection'
            group = (rule.split(': ', 1)[1], layer, labels)
            rules[group] += 1
            for label, box in set(matches):
                key = (layer, label, box)
                hits[key] += 1
                locations[key].add(name)
                pin_counts[key]['+'.join(pins) or 'external net'] += 1
                examples.setdefault(key, dict(instance=name, orientation=instances[name].getOrient(),
                                              localMarker=[left,bottom,right,top], sourceLine=sources.strip(), chipMarker=bbox.strip()))
    expected, = [r for r in receipt['masters'] if r['master']==master_name]
    return dict(master=master_name, placed=len(instances), listedMasterMarkers=expected['markers'],
                instanceMarkerAssociations=sum(rules.values()), dbuPerMicron=units, database=receipt['database'],
                report=receipt['report'], groups=[dict(rule=r, layer=l, intersectingLabels=k, count=n)
                for (r,l,k),n in rules.most_common()], topShapes=[dict(layer=l, label=k, localBox=b,
                associations=n, instances=len(locations[l,k,b]), sourceNetPins=dict(pin_counts[l,k,b]), example=examples[l,k,b])
                for (l,k,b),n in hits.most_common(15)])


def supply_spacing_geometry(source, recurring=False):
    receipt = json.loads(source.read_bytes())
    signal = receipt['pinOverlap']['net']
    selected = {}
    if recurring:
        for group in receipt['recurringSpacingCandidates']:
            for hit in group['connectedPinHits']:
                selected[hit['marker']] = ('net:'+group['net'], 'net:'+group['rail'], group['layer'])
    database = receipt['inspectedDatabase'] if recurring else receipt['globalDatabase']
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(verified(database)))
    block = design.getBlock()
    units = block.getDbUnitsPerMicron()
    lines = verified(receipt['report']).read_text().splitlines()
    markers = []
    for i in range(0,len(lines),3):
        if recurring and i//3+1 not in selected:
            continue
        nets = set(lines[i+1].split()[1:])
        if recurring:
            signal, supply, layer_name = selected[i//3+1]
            if nets != {signal,supply}:
                raise ValueError('Recurring marker sources differ from the native report')
        rails = nets & {'net:VSS','net:VDD'}
        if lines[i] != 'violation type: Metal Spacing' or signal not in nets or len(nets)!=2 or len(rails)!=1:
            continue
        match = re.fullmatch(r'\s*bbox = \(([-.\d]+), ([-.\d]+)\) - \(([-.\d]+), ([-.\d]+)\) on Layer (\S+)',lines[i+2])
        if recurring and match[5] != layer_name:
            raise ValueError('Recurring marker layer differs from the native report')
        coords = [Decimal(v)*units for v in match.groups()[:4]]
        if any(int(v)!=v for v in coords):
            raise ValueError('Marker off database grid')
        markers.append(dict(marker=i//3+1, rail=next(iter(rails))[4:], layer=match[5],
                            bounds=list(map(int,coords)), signal=signal, specialWireBoxes=[],cellPins=[]))
    if recurring and len(markers) != len(selected):
        raise ValueError('Incomplete recurring marker selection')
    def overlaps(box, coords):
        l,b,r,t = coords
        return box.xMin()<=r and l<=box.xMax() and box.yMin()<=t and b<=box.yMax()
    for rail in {m['rail'] for m in markers}:
        net = block.findNet(rail)
        for wire in net.getSWires():
            for box in wire.getWires():
                layer = box.getTechLayer()
                if not layer:
                    continue
                for m in markers:
                    if rail==m['rail'] and layer.getName()==m['layer'] and overlaps(box,m['bounds']):
                        m['specialWireBoxes'].append([box.xMin(),box.yMin(),box.xMax(),box.yMax()])
        for term in net.getITerms():
            inst = term.getInst()
            for m in markers:
                if rail!=m['rail']:
                    continue
                coords = local_box(inst,m['bounds'])
                for pin in term.getMTerm().getMPins():
                    for box in pin.getGeometry():
                        layer = box.getTechLayer()
                        if layer and layer.getName()==m['layer'] and overlaps(box,coords):
                            m['cellPins'].append(dict(instance=inst.getName(),master=inst.getMaster().getName(),
                                                      pin=term.getMTerm().getName(),localBox=[box.xMin(),box.yMin(),box.xMax(),box.yMax()]))
    return dict(**({'selection':'recurring-connected-pin-hits'} if recurring else {'net':signal}), database=database,report=receipt['report'],
                dbuPerMicron=units,markers=markers)


if __name__ == '__main__':
    source = Path(os.environ['M02_MARKER_RECEIPT'])
    mode = os.getenv('M02_MARKER_MODE')
    result = (supply_spacing_geometry(source, mode=='recurring-supply') if mode in ('supply-spacing','recurring-supply')
              else analyze(source, os.environ['M02_MARKER_MASTER']))
    Path(os.environ['M02_MARKER_OUTPUT']).write_text(json.dumps(result, indent=2)+'\n')
