"""Inspect both physical row edges of the selected GDS cells, using KLayout -b -r."""
import hashlib
import json
from pathlib import Path
import pya


def read_layout(item):
    source=Path(item['gds']['path'])
    if hashlib.sha256(source.read_bytes()).hexdigest()!=item['gds']['sha256']:
        raise ValueError('Unexpected GDS digest for '+item['masterName'])
    layout=pya.Layout()
    layout.read(str(source))
    cell=layout.cell(item['masterName'])
    if cell is None:
        raise ValueError('Missing selected master')
    return layout,cell


def region(layout,cell,layer):
    idx=layout.find_layer(*layer)
    return pya.Region() if idx is None else pya.Region(cell.begin_shapes_rec(idx)).merged()


def run(manifest,output):
    src=Path(manifest)
    selection=json.loads(src.read_text())['selection']['cells']
    records=[]
    for item in selection:
        layout,cell=read_layout(item)
        outline=region(layout,cell,(81,12))
        import re
        lef=Path(item['lef']['path']).read_bytes()
        if hashlib.sha256(lef).hexdigest()!=item['lef']['sha256']:
            raise ValueError('Unexpected LEF digest')
        macro=lef.decode().split('MACRO '+cell.name+'\n',1)[1].split('\nEND '+cell.name+'\n',1)[0]
        size=re.search(r'\bSIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;',macro)
        if not re.search(r'\bORIGIN\s+0(?:\.0+)?\s+0(?:\.0+)?\s*;',macro):
            raise ValueError('Nonzero or undefined LEF origin')
        evidence=item['evidence']['lefEvidence']
        data=Path(evidence['path']).read_bytes()
        if hashlib.sha256(data).hexdigest()!=evidence['sha256']:
            raise ValueError('Stale coordinate evidence')
        view=json.loads(data)
        if view['gdsSha256']!=item['gds']['sha256'] or view['lefSha256']!=item['lef']['sha256']:
            raise ValueError('Mismatched coordinate transform')
        box=pya.Box(*view['boundaryDbu'])
        if (box.width(),box.height())!=tuple(round(float(x)/layout.dbu) for x in size.groups()):
            raise ValueError('Layout frame and LEF size differ')
        unit=layout.dbu*1000
        record={'master':cell.name,'gds':item['gds'],'lef':item['lef'],'heightNm':round(box.height()*unit,6),
                'outlineMatchesLef':(outline ^ pya.Region(box)).is_empty(),'edges':{}}
        for side,x in [('left',box.left),('right',box.right-1)]:
            # One database unit inside the abutment edge, spanning well overhangs.
            clip=pya.Region(pya.Box(x,box.bottom-box.height(),x+1,box.top+box.height()))
            profile={}
            for name,layer in [('nwell',(64,20)),('met1',(68,20)),('diff',(65,20)),('tap',(65,44)),('li1',(67,20))]:
                stripes=(region(layout,cell,layer)&clip).merged()
                profile[name]=sorted([[round((b.bbox().bottom-box.bottom)*unit,6),
                                      round((b.bbox().top-box.bottom)*unit,6)] for b in stripes.each()])
            record['edges'][side]=profile
        records.append(record)
    Path(output).write_text(json.dumps({'manifestSha256':hashlib.sha256(src.read_bytes()).hexdigest(),
        'masters':records,'scope':'One-DBU cross sections inside each original GDS edge, geometry only.'},indent=2)+'\n')


if 'manifest' in globals():
    run(manifest,output)
