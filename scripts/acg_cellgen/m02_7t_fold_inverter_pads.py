"""Add the planned 7T inverter pads on their signal conductors."""
import os
import json
import hashlib
from pathlib import Path
import pya

layout = pya.Layout()
layout.read(os.environ['SOURCE_GDS'])
cell = layout.top_cell()
assert cell.name == os.environ['MASTER']
scale = 0.001 / layout.dbu
origin=json.loads(os.environ.get('M02_SOURCE_ORIGIN_DBU','[0,0]'))
def box(coords):
    return pya.Box(*(round(x * scale)+origin[i%2] for i,x in enumerate(coords)))
layer = layout.layer(68, 20)
before = pya.Region(cell.begin_shapes_rec(layer))
phase = int(os.environ.get('M02_PIN_PHASE','1'))
assert phase in (0,1)
plan_name = 'plan.json' if phase else 'plan-phase0.json'
plan=json.loads(Path(os.environ.get('M02_ACCESS_PLAN',Path(__file__).resolve().parent/plan_name)).read_text())
assert plan['master']==cell.name and plan['phase']==phase
assert hashlib.sha256(Path(os.environ['SOURCE_GDS']).read_bytes()).hexdigest()==plan['source']['gds']['sha256']
added=pya.Region()
tap=plan.get('outputTap')
if tap:
    upper=layout.layer(69,20)
    enclosure=pya.Region()
    for rect in tap['met2']: enclosure.insert(box(rect))
    assert not (pya.Region(cell.begin_shapes_rec(upper)) & enclosure).is_empty()
    for rect in tap['met2']: cell.shapes(upper).insert(box(rect))
    cell.shapes(layout.layer(68,44)).insert(box(tap['via']))
for pin, candidates in plan['selected'].items():
    assert len(candidates)==plan['count']
    for x,y,rectangles in candidates:
        path=pya.Region()
        for rectangle in rectangles:
            landing=box(rectangle)
            path.insert(landing)
            cell.shapes(layer).insert(landing)
            added.insert(landing)
        if tap and pin==tap['pin'] and [x,y]==tap['window']:
            assert (pya.Region(box(tap['via']))-path).is_empty()
        else:
            assert not (before & path).is_empty()
if os.environ.get('M02_PAD_REPAIR')=='1':
    metal=pya.Region(cell.begin_shapes_rec(layer)).merged()
    radius=round(0.07/layout.dbu)
    fill=(metal.sized(radius).sized(-radius)-metal) & added.sized(2*radius)
    markers=pya.Region()
    for coords in json.loads(os.environ["M02_REPAIR_BOXES"]):
        # DRC markers are already expressed in the absolute GDS coordinate frame.
        left,bottom,right,top=coords
        snapped=[5*(left//5),5*(bottom//5),-5*(-right//5),-5*(-top//5)]
        markers.insert(pya.Box(*(round(v*scale) for v in snapped)))
    fill &= markers.sized(round(0.075/layout.dbu))
    for polygon in fill.each():
        cell.shapes(layer).insert(polygon)
options = pya.SaveLayoutOptions()
options.gds2_write_timestamps = False
layout.write(os.environ['OUTPUT_GDS'], options)
