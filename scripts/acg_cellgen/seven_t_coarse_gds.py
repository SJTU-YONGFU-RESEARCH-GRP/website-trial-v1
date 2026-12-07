#!/usr/bin/env python3
"""Create a coarse-site GDS variant of one research cell.

Only the well (64/20) and boundary/outline layers are extended in x to the full new cell width; no
diffusion/poly/metal/via/device geometry is touched. Emits a full before/after audit.

KLayout macro usage:
  klayout -b -r seven_t_coarse_gds.py \
    -rd gds=in.gds -rd cell=NAME -rd out=out.gds -rd audit=audit.json \
    -rd origin_x_nm=0 -rd origin_y_nm=0 -rd new_width_nm=3220
"""
import hashlib
import json
import os
from pathlib import Path

import pya

NWELL = (64, 20)
BOUNDARY_LAYERS = [(81, 12), (235, 4)]


def get_args():
    if 'gds' in globals():
        return {'gds': gds, 'cell': cell, 'out': out, 'audit': audit,
                'origin_x_nm': int(origin_x_nm), 'origin_y_nm': int(origin_y_nm),
                'new_width_nm': int(new_width_nm)}
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--gds', required=True)
    ap.add_argument('--cell', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--audit', required=True)
    ap.add_argument('--origin-x-nm', type=int, required=True)
    ap.add_argument('--origin-y-nm', type=int, required=True)
    ap.add_argument('--new-width-nm', type=int, required=True)
    a = ap.parse_args()
    return {'gds': a.gds, 'cell': a.cell, 'out': a.out, 'audit': a.audit,
            'origin_x_nm': a.origin_x_nm, 'origin_y_nm': a.origin_y_nm,
            'new_width_nm': a.new_width_nm}


def region(cell, li):
    r = pya.Region()
    for sh in cell.shapes(li).each():
        if sh.is_text():
            continue
        r.insert(sh.polygon if sh.is_polygon() else sh.box)
    return r.merged()


def records(cell):
    out = {}
    for li in cell.layout().layer_indexes():
        info = cell.layout().get_info(li)
        out[str((info.layer, info.datatype))] = sorted(
            s.to_s() for s in cell.shapes(li).each())
    return out


def main():
    a = get_args()
    layout = pya.Layout()
    layout.read(a['gds'])
    cells = [c for c in layout.top_cells() if c.name == a['cell']]
    if len(cells) != 1:
        raise SystemExit('cell %s not found uniquely' % a['cell'])
    cell = cells[0]
    if cell.child_instances():
        cell.flatten(True)
    per_nm = 1.0 / (layout.dbu * 1000.0)
    if abs(per_nm - round(per_nm)) > 1e-9:
        raise SystemExit('dbu is not a whole number of DBU per nm')
    per_nm = int(round(per_nm))

    def dbu(nm):
        return int(round(nm * per_nm))

    ox = dbu(a['origin_x_nm'])
    new_right = ox + dbu(a['new_width_nm'])
    before = records(cell)
    audit = {'schemaVersion': 'acg.coarse-site.gds.v1',
             'input': {'gds': a['gds'], 'sha256': hashlib.sha256(Path(a['gds']).read_bytes()).hexdigest(),
                       'cell': a['cell'], 'dbuUm': layout.dbu},
             'frame': {'originXNm': a['origin_x_nm'], 'originYNm': a['origin_y_nm'],
                       'newWidthNm': a['new_width_nm']},
             'extendedLayers': {}, 'addedShapes': [],
             'untouchedLayerCount': 0}

    targets = [NWELL] + BOUNDARY_LAYERS
    for pair in targets:
        li = layout.find_layer(*pair)
        if li is None or li < 0:
            audit['extendedLayers'][str(pair)] = {'present': False}
            continue
        reg = region(cell, li)
        if reg.is_empty():
            audit['extendedLayers'][str(pair)] = {'present': True, 'empty': True}
            continue
        b = reg.bbox()
        x0, x1, y0, y1 = b.left, b.right, b.bottom, b.top
        added = []
        if x0 > ox:
            added.append(pya.Box(ox, y0, x0, y1))
        if x1 < new_right:
            added.append(pya.Box(x1, y0, new_right, y1))
        layer_shapes = cell.shapes(li)
        for box in added:
            layer_shapes.insert(box)
            audit['addedShapes'].append({'layer': list(pair), 'boxDbu': [box.left, box.bottom,
                                                                        box.right, box.top],
                                         'boxNm': [box.left / per_nm, box.bottom / per_nm,
                                                   box.right / per_nm, box.top / per_nm]})
        new_reg = region(cell, li)
        added_region = pya.Region()
        for box in added:
            added_region.insert(box)
        expect = (reg + added_region).merged()
        xor = new_reg ^ expect
        if not xor.is_empty():
            raise SystemExit('extension XOR mismatch on layer %r' % (pair,))
        audit['extendedLayers'][str(pair)] = {
            'present': True,
            'beforeBboxDbu': [b.left, b.bottom, b.right, b.top],
            'afterBboxDbu': [new_reg.bbox().left, new_reg.bbox().bottom,
                             new_reg.bbox().right, new_reg.bbox().top],
            'beforeAreaDbu2': reg.area(),
            'afterAreaDbu2': new_reg.area(),
            'addedAreaDbu2': new_reg.area() - reg.area(),
            'addedShapeCount': len(added),
        }

    after = records(cell)
    touched = {str(NWELL)} | {str(BOUNDARY_LAYERS[0])} | {str(BOUNDARY_LAYERS[1])}
    changed = []
    for layer in before:
        if layer in touched:
            continue
        if before[layer] != after.get(layer):
            changed.append(layer)
    audit['untouchedLayerCount'] = len([l for l in before if l not in touched])
    audit['untouchedLayersChanged'] = changed
    if changed:
        raise SystemExit('untouched layers changed: %r' % changed[:5])
    # Write only the target cell: the source library GDS may hold several top cells, and the
    # pinned PV single-top checker requires exactly one top cell in the cell GDS.
    try:
        options = pya.SaveLayoutOptions()
        options.add_cell(cell.cell_index())
        layout.write(a['out'], options)
    except Exception:  # noqa: BLE001 - explicit fallback for older pya APIs
        new_layout = pya.Layout()
        new_layout.dbu = layout.dbu
        new_cell = new_layout.create_cell(cell.name)
        for li in layout.layer_indexes():
            info = layout.get_info(li)
            dst_li = new_layout.layer(info.layer, info.datatype)
            for sh in cell.shapes(li).each():
                new_cell.shapes(dst_li).insert(sh)
        new_layout.write(a['out'])
    audit['output'] = {'gds': a['out'],
                       'sha256': hashlib.sha256(Path(a['out']).read_bytes()).hexdigest()}
    Path(a['audit']).write_text(json.dumps(audit, indent=2) + '\n')
    print(json.dumps({'cell': a['cell'], 'newWidthNm': a['new_width_nm'],
                      'extended': list(audit['extendedLayers']),
                      'addedShapes': len(audit['addedShapes']),
                      'untouchedLayersChanged': changed}))

if __name__ == '__main__':
    main()
