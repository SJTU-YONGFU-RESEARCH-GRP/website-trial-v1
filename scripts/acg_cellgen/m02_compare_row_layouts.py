"""Run with klayout -b -r compare-layouts.py -rd source_gds=... -rd published_gds=... -rd output=..."""
import hashlib
import json
from pathlib import Path
import pya


def verified(ref):
    path = Path(ref['path'])
    if hashlib.sha256(path.read_bytes()).hexdigest() != ref['sha256']:
        raise ValueError(path)
    return path


def shapes(layout, top, index, factor):
    region = pya.Region(top.begin_shapes_rec(index)).transformed(pya.ICplxTrans(factor, 0, False, 0, 0))
    labels = []
    it = top.begin_shapes_rec(index)
    while not it.at_end():
        s = it.shape()
        if s.is_text():
            t = s.text
            anchor = it.trans() * pya.Point(t.x, t.y)
            labels.append((t.string, anchor.x * factor, anchor.y * factor))
        it.next()
    return region, labels


refs = [dict(path=p, sha256=hashlib.sha256(Path(p).read_bytes()).hexdigest()) for p in (source_gds, published_gds)]
layouts = [pya.Layout(), pya.Layout()]
for layout, ref in zip(layouts, refs):
    layout.read(str(verified(ref)))
grid = min(l.dbu for l in layouts)
layers = []
for index, layout in enumerate(layouts):
    factor = round(layout.dbu / grid)
    if abs(layout.dbu - grid * factor) > 1e-12:
        raise ValueError('Noninteger grid scale')
    name = globals().get('master')
    if index == 1:
        name = globals().get('published_master', name)
    top = layout.cell(name) if name else layout.top_cell()
    if top is None or top.is_ghost_cell():
        raise ValueError('Missing requested cell definition')
    layers.append({str(layout.get_info(i)): shapes(layout, top, i, factor) for i in layout.layer_indices()})
a, b = layers
origin = [x['64/20'][0].bbox().p1 for x in layers]
delta = origin[1] - origin[0]
rows = {}
for layer in sorted(a.keys() | b.keys()):
    r1, t1 = a.get(layer, (pya.Region(), []))
    r2, t2 = b.get(layer, (pya.Region(), []))
    diff = r1.moved(delta.x, delta.y) ^ r2
    labels = sorted((s, x + delta.x, y + delta.y) for s,x,y in t1) == sorted(t2)
    rows[layer] = dict(xorArea=diff.area(), xorEmpty=diff.is_empty(), labelsMatch=labels, labels=[len(t1),len(t2)])
    if not labels and 'diagnostic' in globals():
        rows[layer]['sourceLabels'] = sorted((s,x+delta.x,y+delta.y) for s,x,y in t1)
        rows[layer]['publishedLabels'] = sorted(t2)
if 'diagnostic' in globals():
    Path(diagnostic).write_text(json.dumps(dict(source=refs[0], published=refs[1], gridUm=grid,
                                                translation=[delta.x,delta.y], layers=rows),indent=2)+'\n')
if not all(row['labelsMatch'] and (row['xorEmpty'] or layer == '235/4') for layer, row in rows.items()):
    raise ValueError('Translated geometries or labels differ')
if not {'64/20','65/20','66/20','68/20'}.issubset(rows) or ('235/4' in b and not b['235/4'][0].is_empty() and not rows['235/4']['xorEmpty']):
    raise ValueError('Expected SKY130 layers or removed assembly outline differ')
result = dict(schemaVersion='acg.sky130-row-geometry-equivalence.v1', source=refs[0], published=refs[1], gridUm=grid, translation=[delta.x,delta.y], layers=rows)
Path(output).write_text(json.dumps(result,indent=2)+'\n')
