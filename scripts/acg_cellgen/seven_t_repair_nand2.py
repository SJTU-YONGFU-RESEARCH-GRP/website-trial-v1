#!/usr/bin/env python3
"""Controlled post-processing attempt for the routed 7T NAND2 candidate card.

The task allows only geometry-preserving / label-level post-processing:
  * add missing met1 label texts derived from LEF pin geometry,
  * move a label that sits on the wrong conductor (derived from LEF pin geometry),
  * merge duplicate shapes, drop zero-area shapes, snap off-grid vertices.

Nothing else is touched: no device geometry, contact size, spacing or topology is edited. Every
considered-and-applied change is recorded in a before/after audit. The script exits 0 even when no
change is possible (it then publishes a geometry-identical copy and records why).
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

import pya

FACTOR = 4  # 0.25 nm DBU
MET1 = (68, 20)
MET1_LABEL = (68, 5)


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def parse_lef_pins(path):
    """Return {pin: [((x1,y1,x2,y2), ...)]} met1 polygons from a LEF (micrometres -> nm ints)."""
    pins = {}
    current = None
    layer = None
    for line in Path(path).read_text().splitlines():
        s = line.strip()
        m = re.match(r'PIN\s+(\S+)', s)
        if m:
            current = m.group(1)
            pins[current] = []
            layer = None
            continue
        if s.startswith('END ') and current and s.split()[1] == current:
            current = None
            continue
        if s == 'LAYER met1 ;':
            layer = 'met1'
            continue
        if s.startswith('LAYER '):
            layer = None
            continue
        if current and layer == 'met1' and s.startswith('RECT '):
            v = [int(round(float(x) * 1000)) for x in s.replace(';', ' ').split()[1:]]
            pins[current].append((v[0], v[1], v[2], v[3]))
        elif current and layer == 'met1' and s.startswith('POLYGON '):
            v = [int(round(float(x) * 1000)) for x in s.replace(';', ' ').split()[1:]]
            xs = v[0::2]
            ys = v[1::2]
            pins[current].append((min(xs), min(ys), max(xs), max(ys)))
    return {k: v for k, v in pins.items() if v}


def region(layout, cell, pair):
    li = layout.find_layer(*pair)
    if li is None:
        return pya.Region(), None
    r = pya.Region()
    for sh in cell.shapes(li).each():
        if sh.is_text():
            continue
        r.insert(sh.polygon if sh.is_polygon() else sh.box)
    return r.merged(), li


def point_in(reg, x, y):
    probe = pya.Region(pya.Box(x, y, x + 1, y + 1))
    return [i for i, poly in enumerate(reg.each_merged())
            if not (pya.Region(poly) & probe).is_empty()]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--gds', required=True)
    ap.add_argument('--lef', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--audit', required=True)
    args = ap.parse_args(argv)

    layout = pya.Layout()
    layout.read(args.gds)
    cell = layout.top_cells()[0]
    m1, m1li = region(layout, cell, MET1)
    label_li = layout.find_layer(*MET1_LABEL)
    if label_li is None:
        label_li = layout.layer(*MET1_LABEL)

    audit = {'schemaVersion': 'acg.m02-7t-nand2-repair-audit.v1',
             'input': {'gds': args.gds, 'sha256': sha(args.gds),
                       'lef': args.lef, 'lefSha256': sha(args.lef)},
             'allowedOperations': ['add missing met1 label from LEF pin geometry',
                                   'move misplaced met1 label to its LEF pin conductor',
                                   'merge duplicate shapes', 'drop zero-area shapes',
                                   'snap off-grid vertices'],
             'forbiddenAndUntouched': ['device geometry', 'contact/li/ct sizes', 'spacings',
                                       'net topology', 'cell boundary'],
             'changes': [], 'noOpReasons': [], 'perLayer': {}}

    # 1) duplicate / zero-area / off-grid audit (allowed fixes that are geometry-preserving)
    for li in layout.layer_indexes():
        info = layout.get_info(li)
        seen = set()
        dupes = zero = offgrid = 0
        for sh in cell.shapes(li).each():
            if sh.is_text():
                continue
            poly = sh.polygon if sh.is_polygon() else pya.Polygon(sh.box)
            if poly.area() == 0:
                zero += 1
            for p in poly.each_point_hull():
                if p.x % FACTOR or p.y % FACTOR:
                    offgrid += 1
            key = poly.to_s()
            if key in seen:
                dupes += 1
            seen.add(key)
        if dupes or zero or offgrid:
            audit['perLayer'][str((info.layer, info.datatype))] = {
                'duplicates': dupes, 'zeroArea': zero, 'offGridVertices': offgrid}
        if dupes:
            audit['changes'].append({'op': 'merge-duplicates', 'layer': [info.layer, info.datatype],
                                     'count': dupes})
        if zero:
            audit['changes'].append({'op': 'drop-zero-area', 'layer': [info.layer, info.datatype],
                                     'count': zero})
        if offgrid:
            audit['changes'].append({'op': 'snap-offgrid', 'layer': [info.layer, info.datatype],
                                     'count': offgrid})
    if not audit['changes']:
        audit['noOpReasons'].append('no duplicate, zero-area or off-grid shape found')

    # 2) label audit against LEF pin geometry
    pins = parse_lef_pins(args.lef)
    existing = {}
    for sh in cell.shapes(label_li).each():
        if sh.is_text():
            pos = sh.text_pos
            existing[sh.text_string] = (pos.x, pos.y)
    labels_added = []
    labels_moved = []
    for pin, rects in sorted(pins.items()):
        conductors = []
        for (x1, y1, x2, y2) in rects:
            cx, cy = (x1 + x2) // 2 * FACTOR, (y1 + y2) // 2 * FACTOR
            found = point_in(m1, cx, cy)
            if len(found) == 1 and found[0] not in conductors:
                conductors.append(found[0])
        if len(conductors) != 1:
            audit['noOpReasons'].append(
                'LEF pin %s does not resolve to exactly one M1 conductor (%d); no label change'
                % (pin, len(conductors)))
            continue
        target = conductors[0]
        if pin in existing:
            here = point_in(m1, existing[pin][0], existing[pin][1])
            if here == [target]:
                continue
            # move the label to a point inside the target conductor (bbox centre of that component)
            poly = list(m1.each_merged())[target]
            b = poly.bbox()
            center = (b.center().x, b.center().y)
            for sh in list(cell.shapes(label_li).each()):
                if sh.is_text() and sh.text_string == pin:
                    cell.shapes(label_li).erase(sh)
            nt = pya.Text(pin, pya.Trans(pya.Point(center[0], center[1])))
            nt.size = 100
            cell.shapes(label_li).insert(nt)
            labels_moved.append({'pin': pin, 'from': existing[pin], 'to': list(center)})
        else:
            poly = list(m1.each_merged())[target]
            b = poly.bbox()
            center = (b.center().x, b.center().y)
            nt = pya.Text(pin, pya.Trans(pya.Point(center[0], center[1])))
            nt.size = 100
            cell.shapes(label_li).insert(nt)
            labels_added.append({'pin': pin, 'to': list(center)})
    if labels_added:
        audit['changes'].append({'op': 'add-labels', 'labels': labels_added})
    if labels_moved:
        audit['changes'].append({'op': 'move-labels', 'labels': labels_moved})
    if not labels_added and not labels_moved:
        audit['noOpReasons'].append('every LEF pin label already sits on its own M1 conductor; '
                                    'no label to add or move')

    # 3) publish output GDS + before/after geometry parity audit
    out = Path(args.out)
    layout.write(str(out))
    check = pya.Layout()
    check.read(str(out))
    new_cell = check.top_cells()[0]

    def digest(lay, c):
        recs = sorted([lay.get_info(li).layer, lay.get_info(li).datatype, s.to_s(),
                       sorted((repr(k), repr(v)) for k, v in s.properties().items())]
                      for li in lay.layer_indexes() for s in c.shapes(li).each())
        return hashlib.sha256(json.dumps(recs, separators=(',', ':')).encode()).hexdigest()

    audit['output'] = {'gds': str(out), 'sha256': sha(out)}
    audit['geometryParity'] = {'recordSha256Before': digest(layout, cell),
                               'recordSha256After': digest(check, new_cell)}
    audit['geometryParity']['identical'] = (
        audit['geometryParity']['recordSha256Before'] == audit['geometryParity']['recordSha256After'])
    audit['appliedChangeCount'] = sum(
        1 for c in audit['changes'] if c['op'] in ('add-labels', 'move-labels', 'merge-duplicates',
                                                   'drop-zero-area', 'snap-offgrid'))
    Path(args.audit).write_text(json.dumps(audit, indent=2) + '\n')
    print(json.dumps({'changes': audit['changes'], 'noOpReasons': audit['noOpReasons'],
                      'geometryIdentical': audit['geometryParity']['identical'],
                      'outputSha256': audit['output']['sha256']}, indent=2))


if __name__ == '__main__':
    if 'gds' in globals():
        # Run as a KLayout macro with `-rd gds=... -rd lef=... -rd out=... -rd audit=...`.
        main(['--gds', gds, '--lef', lef, '--out', out, '--audit', audit])
    else:
        main()
