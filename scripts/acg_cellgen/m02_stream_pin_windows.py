"""Reopen the M02 library stream in KLayout and check the LEF signal windows against Sky130 met1."""
import hashlib
import json
from pathlib import Path

import pya

from tempfile import NamedTemporaryFile

root = Path(directory).resolve(strict=True)
stream = Path(placed_stream) if 'placed_stream' in globals() else root/'export/common.gds'
readback = root/'merged-pin-readback.json'
windows = json.loads(readback.read_bytes())
def reference(path):
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())

if windows['export'] != reference(root/'export/merged.lef') or windows['receipt'] != reference(root/'receipt.json'):
    raise ValueError('Pin readback differs from selected library')
manifest = json.loads((root/'export/library-manifest.json').read_bytes())
gds = reference(stream)
if (('placed_stream' not in globals() and manifest['outputs']['commonGds']['sha256'] != gds['sha256'])
        or set(manifest['requiredMasters']) != set(windows['cells'])):
    raise ValueError('GDS or master set differs from selected library')
layout = pya.Layout()
layout.read(str(stream))
layer = layout.find_layer(68, 20)
if layer is None:
    raise ValueError('Sky130 met1 drawing layer is missing')
cells = {}
for name, cell in windows['cells'].items():
    master = layout.cell(name)
    if master is None:
        raise ValueError('Missing GDS master: '+name)
    metal = pya.Region(master.begin_shapes_rec(layer))
    failed = []
    for pin, boxes in cell['windows'].items():
        for box in boxes:
            coords = [value/(1000*layout.dbu) for value in box]
            if any(abs(x-round(x))>1e-6 for x in coords):
                raise ValueError('LEF window does not lie on the stream grid')
            required = pya.Region(pya.Box(*[round(x) for x in coords]))
            if not (required-metal).is_empty():
                failed.append(dict(pin=pin, windowNm=box))
    cells[name] = dict(windowCount=sum(map(len,cell['windows'].values())), uncovered=failed)
passed = all(not cell['uncovered'] for cell in cells.values())
report = dict(point=windows['point'], stream=gds, pinReadback=reference(readback), layer=[68,20],
              check='full metal coverage in master-local coordinates', passed=passed, cells=cells)
target = Path(output_report) if 'output_report' in globals() else root/'stream-pin-window-readback.json'
with NamedTemporaryFile(mode='w', dir=target.parent, delete=False) as temporary:
    json.dump(report,temporary,indent=2)
    temporary.write('\n')
Path(temporary.name).replace(target)
if not passed:
    raise ValueError('Merged GDS does not cover all published met1 pin windows')
