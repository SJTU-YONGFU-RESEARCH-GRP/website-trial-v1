"""Build the M02 two-inverter 7T buffer. Run with KLayout -b -r and -rd output=... ."""
import json
import sys
from pathlib import Path

import pya
sys.path.insert(0, str(Path(__file__).resolve().parent))
from buffer_compose import reference
from m02_7t_latch_assembly_v1 import INV, INV_SP, PINNED, check_refs, put, ref

work = Path(output).resolve()
work.mkdir()
check_refs({str(p): PINNED[str(p)] for p in (INV, INV_SP)})
source = pya.Layout()
source.read(str(INV))
parent = source.top_cell()
assert source.dbu == .00025 and not list(parent.each_inst())
layout = pya.Layout()
layout.dbu = source.dbu
top = layout.create_cell('research_buf_2inv_v1')
width, height, gap = 6780, 2100, 1350
pitch = width + gap
boundary = source.layer(81, 12)
assert [s.box for s in parent.shapes(boundary).each()] == [pya.Box(0, 0, width*4, height*4)]
for index, origin in enumerate((0, pitch)):
    shift = pya.Trans(origin*4, 0)
    for layer in source.layer_indexes():
        if layer == boundary:
            continue
        shapes = top.shapes(layout.layer(source.get_info(layer)))
        for shape in parent.shapes(layer).each():
            if shape.is_text() and shape.text.string in ('A', 'Y', 'VDD', 'VSS'):
                if shape.text.string not in ({'A', 'VDD', 'VSS'} if index == 0 else {'Y'}):
                    continue
            shapes.insert(shape).transform(shift)

def box(layer, datatype, left, bottom, right, upper):
    top.shapes(layout.layer(layer, datatype)).insert(pya.Box(left*4, bottom*4, right*4, upper*4))

box(81, 12, 0, 0, pitch+width, height)
for y in (0, height):
    box(68, 20, width, y-70, pitch, y+70)
# M2/M3 landing dimensions from the SKY130 HD technology LEF M2M3_PR.
first, second = (3515, 1500), (pitch+515, 1200)
for x, y in (first, second):
    box(69, 20, x-140, y-185, x+140, y+185)
    box(69, 44, x-100, y-100, x+100, y+100)
    box(70, 20, x-165, y-165, x+165, y+165)
box(70, 20, first[0], first[1]-165, second[0]+165, first[1]+165)
box(70, 20, second[0]-165, second[1], second[0]+165, first[1])
layout.write(str(work/'candidate.gds'))
spice, devices = reference(INV_SP.read_text())
(work/'reference.sp').write_text(spice)
put(work/'assembly.json', {'master':top.name, 'frameNm':[pitch+width,height],
    'originsNm':[[0,0],[pitch,0]], 'devices':devices, 'parent':ref(INV),
    'parentNetlist':ref(INV_SP), 'gds':ref(work/'candidate.gds'), 'reference':ref(work/'reference.sp')})
