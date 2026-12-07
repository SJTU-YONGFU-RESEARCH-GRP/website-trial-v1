"""KLayout check of all signal port polygons against the selected Sky130 GDS."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support_role_resolver import lef_blocks

layers = {'met1': (68,20), 'via': (68,44), 'met2': (69,20), 'via2': (69,44),
          'met3': (70,20), 'via3': (70,44), 'met4': (71,20), 'via4': (71,44), 'met5': (72,20)}
root = Path(directory)
stream = Path(placed_stream)
lef = root/'export/merged.lef'
def binding(path):
    return dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())

manifest = json.loads((root/'export/library-manifest.json').read_bytes())
if binding(lef)['sha256'] != manifest['outputs']['lef']['sha256']:
    raise ValueError('Library LEF differs from export')
layout = pya.Layout()
layout.read(str(stream))
grid = Decimal(str(layout.dbu))
macros = lef_blocks(lef.read_text(),'MACRO')
if set(macros) != set(manifest['requiredMasters']):
    raise ValueError('Library master set differs')
cells = {}
shared_metal = {}
for name,body in macros.items():
    master = layout.cell(name)
    if master is None:
        raise ValueError('Missing stream master '+name)
    metals = {}
    ports = {}
    metal_ports = {}
    for pin,description in lef_blocks(body,'PIN').items():
        if 'include_supplies' not in globals() and ('USE POWER ;' in description or 'USE GROUND ;' in description):
            continue
        current = None
        shapes = {}
        for line in description.splitlines():
            tokens = line.strip().split()
            if not tokens or tokens[0] in ('DIRECTION','USE','PORT','END'):
                continue
            if tokens[0]=='LAYER' and len(tokens)==3 and tokens[1] in layers:
                current = tokens[1]
                continue
            if current is None or tokens[-1]!=';' or tokens[0] not in ('POLYGON','RECT'):
                raise ValueError(f'Unexpected port geometry in {name}/{pin}: {line}')
            coords = [Decimal(v)/grid for v in tokens[1:-1]]
            if len(coords)%2 or any(v!=int(v) for v in coords):
                raise ValueError('Off-grid port polygon')
            pts = [pya.Point(int(x),int(y)) for x,y in zip(coords[::2],coords[1::2])]
            shape = pya.Box(*pts) if tokens[0]=='RECT' else pya.Polygon(pts)
            shapes.setdefault(current,pya.Region()).insert(shape)
        if not shapes:
            raise ValueError(f'Missing LEF port geometry: {name}/{pin}')
        uncovered = []
        for layer,geometry in shapes.items():
            if layer not in metals:
                idx = layout.find_layer(*layers[layer])
                metals[layer] = pya.Region(master.begin_shapes_rec(idx)) if idx is not None else pya.Region()
            if layer.startswith('met'):
                metal_ports.setdefault(layer,{})[pin] = geometry
            if not (geometry-metals[layer]).is_empty():
                uncovered.append(layer)
        ports[pin] = dict(layers=sorted(shapes),uncovered=sorted(uncovered))
    if not ports:
        raise ValueError('No signal ports on '+name)
    if 'include_supplies' in globals() and not {'VDD','VSS'} <= ports.keys():
        raise ValueError('Missing supply ports on '+name)
    if 'check_isolation' in globals():
        shared_metal[name] = []
        for layer,pins in metal_ports.items():
            for polygon in metals[layer].merged().each():
                island = pya.Region(polygon)
                touching = sorted(pin for pin,geometry in pins.items() if not (geometry & island).is_empty())
                if len(touching)>1:
                    shared_metal[name].append(dict(layer=layer,pins=touching,boundsDbu=str(polygon.bbox())))
    cells[name] = ports
passed = all(not p['uncovered'] for ports in cells.values() for p in ports.values())
passed = passed and not any(shared_metal.values())
Path(output_report).write_text(json.dumps(dict(stream=binding(stream),lef=binding(lef),passed=passed,
    check=('all LEF signal and supply port polygons on metal and via drawing layers' if 'include_supplies' in globals()
           else 'all LEF signal port polygons on metal and via drawing layers'),cells=cells,**(dict(sharedMetal=shared_metal) if 'check_isolation' in globals() else {})),indent=2)+'\n')
if not passed:
    gaps = [f"{name}/{pin} ({', '.join(port['uncovered'])})"
            for name, ports in cells.items() for pin, port in ports.items() if port['uncovered']]
    if gaps:
        raise ValueError('Missing GDS coverage for LEF ports: '+', '.join(gaps))
    raise ValueError('Different LEF pins share connected GDS metal: '+str({n:v for n,v in shared_metal.items() if v}))
