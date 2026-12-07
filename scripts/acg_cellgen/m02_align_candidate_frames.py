"""Align selected flat SKY130 masters to the LEF writer's declared composite frame."""
import argparse
from decimal import Decimal
import re
import json
from pathlib import Path
import struct

from common_gds_assembly import parse, records, references, scale_structure
from m02_7t_dff_catalog import ref
from m02_archive_library_views import tokens
from m02_bind_official_characterization import publish
from m02_ibex_finish_from_floorplan import checked
from support_role_resolver import lef_blocks


def translate(data, dx, dy):
    result = []
    for kind, dtype, raw in records(data):
        if kind == 16:
            if dtype != 3 or len(raw) < 12 or (len(raw)-4) % 8:
                raise ValueError('Invalid GDS XY record')
            points = struct.iter_unpack('>ii', raw[4:])
            raw = raw[:4] + b''.join(struct.pack('>ii', x+dx, y+dy) for x,y in points)
        result.append(raw)
    return b''.join(result)


def verify_selected_frame(source, selected, grid, factor, evidence, macro, source_sha):
    """Accept only the declared translation of this standalone flat source structure."""
    frame = evidence.get('compositeBoundary') or {}
    if (frame.get('schemaVersion') != 'acg.lef.composite-boundary.v1'
            or frame.get('sourceGdsSha256') != source_sha or evidence.get('gdsSha256') != source_sha
            or evidence.get('dbuUm') != str(grid) or references(source)):
        raise ValueError('Unbound or nested source frame')
    origin, size = frame.get('sourceOriginDbu'), frame.get('sizeDbu')
    if (not isinstance(origin, list) or len(origin)!=2 or not isinstance(size, list) or len(size)!=2
            or any(type(v) is not int for v in origin+size) or min(size)<=0 or origin==[0,0]):
        raise ValueError('Invalid declared source frame')
    x,y = origin
    w,h = size
    sizes = re.findall(r'(?m)^\s*SIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;', macro)
    origins = re.findall(r'(?m)^\s*ORIGIN\s+(\S+)\s+(\S+)\s*;', macro)
    if (evidence.get('boundaryDbu') != [x,y,x+w,y+h] or len(sizes)!=1
            or tuple(map(Decimal,sizes[0])) != (w*grid,h*grid)
            or any(tuple(map(Decimal,p)) != (0,0) for p in origins)):
        raise ValueError('Declared frame differs from selected macro')
    scaled=scale_structure(source,factor)
    if translate(scaled,-x*factor,-y*factor)!=selected:
        raise ValueError('Selected GDS differs beyond declared source frame')
    return dict(originDbu=origin, sizeDbu=size, sourceGridUm=str(grid), scale=factor)


def align(assembly, common, lef, output):
    selection = json.loads(checked(assembly).read_text())['selection']
    head, cells, grid, _ = parse(checked(common).read_bytes())
    macros = lef_blocks(checked(lef).read_text(), 'MACRO')
    parents = set().union(*(references(data) for data in cells.values()))
    changes = {}
    for item in selection['cells']:
        evidence = item['evidence']['lefEvidence']
        producer = json.loads(checked(evidence).read_text())
        frame = producer.get('compositeBoundary')
        if not frame or frame['sourceOriginDbu'] == [0, 0]:
            continue
        name = item['masterName']
        if (producer['topcell'] != name or frame['sourceGdsSha256'] != item['gds']['sha256']
                or producer['gdsSha256'] != item['gds']['sha256'] or producer['lefSha256'] != item['lef']['sha256']
                or name in changes or name in parents or references(cells[name])):
            raise ValueError('Unbound or nested frame: '+name)
        source_macro = lef_blocks(checked(item['lef']).read_text(),'MACRO')[name]
        if tokens(macros[name]) != tokens(source_macro):
            raise ValueError('Changed placement abstract: '+name)
        _, source, source_grid, _ = parse(checked(item['gds']).read_bytes())
        factor = source_grid / grid
        if (str(source_grid) != producer['dbuUm'] or factor != int(factor) or set(source) != {name}
                or scale_structure(source[name], int(factor))[28:] != cells[name][28:]):
            raise ValueError('Source differs from selected GDS: '+name)
        x,y = frame['sourceOriginDbu']
        w,h = frame['sizeDbu']
        if not all(type(v) is int for v in (x,y,w,h)) or producer['boundaryDbu'] != [x,y,x+w,y+h]:
            raise ValueError('Inconsistent declared frame: '+name)
        dx,dy = -x*int(factor),-y*int(factor)
        moved = translate(cells[name],dx,dy)
        if translate(moved,-dx,-dy) != cells[name]:
            raise ValueError('Frame translation round trip differs: '+name)
        changes[name] = dict(originDbu=[x,y],sourceGridUm=str(source_grid),lefEvidence=evidence)
        cells[name] = moved
    if not changes:
        raise ValueError('No declared nonzero source frame')
    data = b''.join(head) + b''.join(cells.values()) + bytes.fromhex('00040400')
    if parse(data)[1] != cells:
        raise ValueError('GDS structure readback differs')
    output.mkdir(parents=True,exist_ok=True)
    dest = output/'common.gds'
    try:
        with dest.open('xb') as stream:
            stream.write(data)
    except FileExistsError:
        if dest.read_bytes()!=data:
            raise ValueError('Existing framed GDS differs')
    return publish(output,'frame-binding',dict(assembly=assembly,source=common,lef=lef,
                   commonGds=ref(dest),masters=changes,totalStructures=len(cells)))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    q=json.loads(args.request.read_text())
    print(json.dumps(align(q['assembly'],q['commonGds'],q['lef'],args.output.resolve())))
