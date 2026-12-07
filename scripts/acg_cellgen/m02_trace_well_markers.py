"""Run with KLayout -b -r; trace failed SKY130HD pwell markers to the pinned distributor views."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from fractions import Fraction

import pya

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_7t_dff_catalog import read, ref, save
from m02_bind_official_characterization import COMMIT, ORIGIN
from m02_ibex_finish_from_floorplan import checked
from support_role_resolver import lef_blocks


def inspect_views(repository,report,output):
    root=Path(repository).resolve()
    git=['git','--no-replace-objects','-C',str(root)]
    if subprocess.check_output(git+['remote','get-url','origin'],text=True).strip()!=ORIGIN:
        raise ValueError('Unexpected reference library distributor')
    raw={}
    for name,suffix in [('gds','gds/sky130_fd_sc_hd.gds'),('lef','lef/sky130_fd_sc_hd_merged.lef'),('tech','lef/sky130_fd_sc_hd.tlef')]:
        rel='flow/platforms/sky130hd/'+suffix
        data=subprocess.check_output(git+['cat-file','blob',COMMIT+':'+rel])
        binding=ref(root/rel)
        if hashlib.sha256(data).hexdigest()!=binding['sha256']:
            raise ValueError('Unpinned working copy: '+rel)
        raw[name]=binding
    inventory=read(report)
    grid,=re.findall(r'(?m)^\s*MANUFACTURINGGRID\s+([\d.]+)\s*;',checked(raw['tech']).read_text())
    grid=Fraction(grid)
    macros=lef_blocks(checked(raw['lef']).read_text(),'MACRO')
    inputs=read(checked(inventory['fixtureRequest']))['inputs']
    selected_macros=lef_blocks(checked(inputs['lef']).read_text(),'MACRO')
    source=pya.Layout()
    source.read(raw['gds']['path'])
    candidate=pya.Layout()
    candidate.read(str(checked(inventory['commonGds'])))
    def markers(layout,master):
        cell=layout.cell(master)
        layer=layout.find_layer(122,16)
        if cell is None or layer is None:
            raise ValueError('Missing cell or substrate access layer')
        region=pya.Region(cell.begin_shapes_rec(layer)).merged()
        # GDS REAL8 units can decode a 1 nm DBU as 0.0009999999999999998 um.
        scale=Fraction(round(layout.dbu*1_000_000),1_000_000)
        if scale<=0 or abs(float(scale)-layout.dbu)>1e-15:
            raise ValueError('Unsupported GDS database unit')
        boxes=[]
        for polygon in region.each():
            if not polygon.is_box():
                raise ValueError('Expected rectangular well access')
            b=polygon.bbox()
            boxes.append(tuple(v*scale for v in (b.left,b.bottom,b.right,b.top)))
        return sorted(boxes)
    results={}
    for name,row in inventory['masters'].items():
        if 'error' not in row:
            continue
        if row['pwell']['pin']!='VNB':
            raise ValueError('Unexpected access failure')
        original=markers(source,name)
        if original!=markers(candidate,name):
            raise ValueError(f'{name}: source {original}, candidate {markers(candidate,name)}')
        def lef_markers(views):
            pin=lef_blocks(views[name],'PIN')['VNB']
            rectangles=re.findall(r'LAYER\s+pwell\s*;\s*RECT\s+([-+.\d ]+)\s*;',pin)
            return sorted(tuple(map(Fraction,line.split())) for line in rectangles)
        abstract=lef_markers(macros)
        if abstract!=lef_markers(selected_macros):
            raise ValueError('Selected LEF differs from the distributor well pin')
        snapped=sorted(tuple(round(v/grid)*grid for v in box) for box in original)
        if not original or original==abstract or snapped!=abstract:
            raise ValueError('Upstream difference is not reproduced by the manufacturing grid')
        results[name]=dict(sourceGdsUm=[[float(v) for v in b] for b in original],sourceLefUm=[[float(v) for v in b] for b in abstract],
            maximumOffsetNm=float(1000*max(abs(a-b) for x,y in zip(original,abstract) for a,b in zip(x,y))))
    if not results:
        raise ValueError('No failed pins to trace')
    return save(Path(output).resolve(),dict(commit=COMMIT,distributor=ORIGIN,source=raw,measuredCandidate=ref(report),
        checker=ref(Path(__file__).resolve()),selectedLef=inputs['lef'],selectedGds=inventory['commonGds'],
        manufacturingGridNm=float(1000*grid),masters=results,scope='Upstream marker comparison only. Physical containment remains unresolved.'))


print(inspect_views(repository,Path(report).resolve(),output))
