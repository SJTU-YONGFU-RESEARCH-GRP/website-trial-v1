"""KLayout macro: connect an interdigit buffer input to a rail on metal 1."""
import json
import os
from pathlib import Path
import pya

root = Path(os.environ['M02_TIE_TRIAL'])
plan = json.loads((root/'strap-request.json').read_text())
layout = pya.Layout()
layout.read(plan['gds'])
cell = layout.top_cell()
assert cell.name == plan['master'] and cell.child_instances() == 0
label_layer = layout.layer(68, 5)
labels = {s.text.string:s.text.trans.disp for s in cell.shapes(label_layer).each() if s.is_text()}
tied = plan.get('tiedInput','A')
assert set(labels) == {'A', 'Y', 'VSS', 'VDD'} | {tied}
metal_layer = layout.layer(68, 20)
metal = pya.Region(cell.shapes(metal_layer)).merged()
rail = plan['rail']
rail_y = labels[rail].y
half = round(0.070/layout.dbu)
centers = [pya.Box(*rect).center() for rect in plan['windows']]
candidates = []
for point in centers:
    conductor, = [p for p in metal.each() if p.inside(point)]
    power, = [p for p in metal.each() if p.inside(pya.Point(point.x, rail_y))]
    others = metal - pya.Region(conductor) - pya.Region(power)
    strap = pya.Box(point.x-half,min(rail_y,point.y),point.x+half,max(rail_y,point.y))
    if (others & pya.Region(strap).sized(2*half)).is_empty():
        candidates.append(strap)
if not candidates:
    # A becomes internal after the strap. Other verified input contacts are usable as well.
    anchors = [pya.Point(round(x/layout.dbu),round(y/layout.dbu)) for x,y in plan['anchorsUm']]
    step = round(0.005/layout.dbu)
    rail_point = pya.Point(labels[rail].x,rail_y)
    power, = [p for p in metal.each() if p.inside(rail_point)]
    for anchor in [*anchors,*centers,pya.Point(labels[tied].x,labels[tied].y)]:
        for conductor in [p for p in metal.each() if p.inside(anchor)]:
            others = metal - pya.Region(conductor) - pya.Region(power)
            bounds = conductor.bbox()
            for x in range(bounds.left+half,bounds.right-half+1,step):
                landing = pya.Box(x-half,anchor.y-step,x+half,anchor.y+step)
                if not (pya.Region(landing)-pya.Region(conductor)).is_empty():
                    continue
                wire = pya.Box(x-half,min(rail_y,anchor.y),x+half,max(rail_y,anchor.y))
                if (others & pya.Region(wire).sized(2*half)).is_empty():
                    candidates.append(wire)
if not candidates:
    raise ValueError('No clear vertical met1 connection from an input window to the rail')
strap = min(candidates,key=lambda b:b.height())
cell.shapes(metal_layer).insert(strap)
# A rail contact can leave a sub-spacing notch beside the strap end.
# Fill only local notches in the connected supply conductor.
joined = (metal + pya.Region(strap)).merged()
supply, = [p for p in joined.each() if p.inside(pya.Point(strap.center().x,rail_y))]
region = pya.Region(supply)
closing = region.sized(half).sized(-half)-region
near_end = pya.Box(strap.left-2*half,rail_y-4*half,strap.right+2*half,rail_y+4*half)
for poly in (closing & pya.Region(near_end)).each():
    cell.shapes(metal_layer).insert(poly)
for layer in layout.layer_indices():
    for shape in list(cell.shapes(layer).each()):
        if shape.is_text() and shape.text.string in (tied,'Y'):
            text = shape.text
            if text.string == tied and layer == label_layer:
                shape.delete()
            else:
                text.string = rail if text.string=='A' else plan['pin']
                shape.text = text
cell.name = plan['target']
options = pya.SaveLayoutOptions()
options.gds2_write_timestamps = False
layout.write(str(root/'cell.gds'),options)
