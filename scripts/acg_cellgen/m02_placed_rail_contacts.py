"""Check direct met1 supply contacts on the placed SKY130HD Ibex checkpoint."""
from collections import Counter, defaultdict

import odb


def bounds(box):
    return box.xMin(), box.yMin(), box.xMax(), box.yMax()


def transformed(rect, transform):
    a, b = odb.Point(*rect[:2]), odb.Point(*rect[2:])
    transform.apply(a)
    transform.apply(b)
    return (min(a.getX(), b.getX()), min(a.getY(), b.getY()),
            max(a.getX(), b.getX()), max(a.getY(), b.getY()))


def overlaps(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def measure(block, *, research=False):
    bucket = block.getDbUnitsPerMicron()
    stripes = defaultdict(list)
    stripe_counts = Counter()
    for name, kind in [('VDD', 'POWER'), ('VSS', 'GROUND')]:
        net = block.findNet(name)
        if not net or net.getSigType() != kind:
            raise ValueError('Missing typed supply ' + name)
        for wire in net.getSWires():
            for box in wire.getWires():
                if box.isVia() or box.getTechLayer().getName() != 'met1':
                    continue
                rect = bounds(box)
                stripe_counts[name] += 1
                for row in range(rect[1] // bucket, (rect[3] - 1) // bucket + 1):
                    stripes[row].append((name, rect))
    local = {}
    verified = Counter()
    errors = []
    total = 0
    pins = [('VDD','VDD'),('VSS','VSS')] if research else [('VPWR','VDD'),('VGND','VSS')]
    for inst in block.getInsts():
        master = inst.getMaster()
        transform = inst.getTransform()
        for pin, expected in pins:
            key = master.getName(), pin
            if key not in local:
                term = master.findMTerm(pin)
                local[key] = [bounds(box) for mpin in term.getMPins() for box in mpin.getGeometry()
                              if not box.isVia() and box.getTechLayer().getName() == 'met1'] if term else []
            iterm = inst.findITerm(pin)
            net = iterm.getNet() if iterm else None
            hits = set()
            for rect in local[key]:
                placed = transformed(rect, transform)
                for row in range(placed[1] // bucket, (placed[3] - 1) // bucket + 1):
                    hits.update(name for name, stripe in stripes[row] if overlaps(placed, stripe))
            total += 1
            if net and net.getName() == expected and hits == {expected}:
                verified[inst.getOrient()] += 1
            else:
                errors.append(dict(instance=inst.getName(), master=master.getName(), orientation=inst.getOrient(),
                                   pin=pin, connected=net.getName() if net else None, touching=sorted(hits)))
    return dict(layer='met1', stripeCounts=dict(stripe_counts), checkedPins=total,
                verifiedByOrientation=dict(verified), failures=errors, passed=bool(total) and not errors)
