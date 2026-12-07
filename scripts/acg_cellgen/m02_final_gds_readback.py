"""KLayout batch macro for the two M02 Sky130 Ibex backend flows."""
from collections import Counter
import json
import math
from pathlib import Path
import pya

layout = pya.Layout()
layout.read(stream)
top, = layout.top_cells()
orientations = {'R0':0,'R90':1,'R180':2,'R270':3,'MX':4,'MY':6,
                'MXR90':5,'MYR90':7}
expected = Counter()
with Path(inventory).open() as source:
    block, units = source.readline().split()
    if top.name != block:
        raise ValueError('GDS top and physical database block differ')
    for line in source:
        master, x, y, orientation = line.split()
        expected[(master,int(x),int(y),orientations[orientation])] += 1
masters = {key[0] for key in expected}
actual = Counter()
scale = layout.dbu * int(units)
for instance in top.each_inst():
    name = instance.cell.name
    if name not in masters:
        if name.startswith('VIA_'):
            continue
        raise ValueError('Unexpected top-level GDS instance: '+name)
    for transform in instance.cell_inst.each_cplx_trans():
        if not math.isclose(transform.mag,1.0) or not transform.is_ortho():
            raise ValueError('Unsupported transformation: '+name)
        orient = round(transform.angle/90)%4 + 4*int(transform.is_mirror())
        xy = [i * scale for i in (transform.disp.x,transform.disp.y)]
        if any(abs(i-round(i))>1e-5 for i in xy):
            raise ValueError('GDS instance outside database grid: '+name)
        actual[(name,round(xy[0]),round(xy[1]),orient)] += 1
if not expected or actual != expected:
    raise ValueError('GDS placement differs; missing '+str((expected-actual).most_common(3))+
                     ', extra '+str((actual-expected).most_common(3)))
for master in masters:
    cell = layout.cell(master)
    if cell.is_ghost_cell() or cell.is_empty():
        raise ValueError('GDS has empty master '+master)
routing = {}
for layer in range(68,73):
    index = layout.find_layer(layer,20)
    if index is not None:
        count = sum(1 for shape in top.shapes(index).each() if shape.is_box() or shape.is_path() or shape.is_polygon())
        if count:
            routing[str(layer)+'/20'] = count
if not routing:
    raise ValueError('No top-level Sky130 metal routing in final GDS')
Path(output).write_text(json.dumps(dict(top=top.name,instances=sum(actual.values()),masters=len(masters),
    placementMatchesDatabase=True,topLevelMetalShapes=routing),indent=2)+'\n')
