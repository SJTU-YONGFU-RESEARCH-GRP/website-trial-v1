"""Verify matched physical views and compare measured leakage across both thresholds."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re

from common_gds_assembly import parse, records
from m02_7t_dff_catalog import read, ref
from m02_archive_library_views import archive, tokens
from support_role_resolver import lef_blocks, lib_groups


def threshold_view(library, point):
    receipt = read(library/'receipt.json')
    if receipt['coordinate'] != point or Decimal(str(receipt['settings']['scale'])) != Decimal(point[-3:])/100:
        raise ValueError('Incorrect threshold coordinate at '+point)
    archive(library)
    exports = library/'export'
    _, structures, grid, _ = parse((exports/'common.gds').read_bytes())
    # BGNSTR stores modification/access timestamps before the structure name.
    geometry = {name:b''.join(raw for kind,_,raw in records(data) if kind != 5)
                for name,data in structures.items()}
    masters = {i['function']:i['actualMaster'] for i in receipt['preparation']['items']}
    if len(masters) != 8:
        raise ValueError('Expected eight functions at '+point)
    return masters, grid, geometry, lef_blocks((exports/'merged.lef').read_text(),'MACRO'), lib_groups((exports/'merged.lib').read_text(),'cell')


def compare(root, height):
    points = [f'h{height}-v{tag}' for tag in ('095','105')]
    libraries = [(root/(p+'-library')).resolve(strict=True) for p in points]
    low, high = [threshold_view(lib,point) for lib,point in zip(libraries,points)]
    if low[:3] != high[:3]:
        raise ValueError('Masters, GDS grid or GDS geometry changed across thresholds')
    cells = {}
    for function, name in sorted(low[0].items()):
        if tokens(low[3][name]) != tokens(high[3][name]):
            raise ValueError('Physical abstract changed for '+name)
        # Compare numeric state leakage values independently of textual formatting or ordering.
        values = [sorted(Decimal(value) for value in re.findall(r'\bvalue\s*:\s*([-+.\deE]+)\s*;',view[4][name]))
                  for view in (low,high)]
        if not values[0] or len(values[0]) != len(values[1]):
            raise ValueError('Incomparable scalar leakage entries for '+name)
        cells[function] = dict(master=name,scalarValues=len(values[0]),changed=values[0]!=values[1],
                               ranges=[[str(v[0]),str(v[-1])] for v in values])
    return dict(points=points,receipts=[ref(lib/'receipt.json') for lib in libraries],sameGdsGeometry=True,
                sameCellLef=True,gridUm=str(low[1]),structures=len(low[2]),cells=cells)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    results = [compare(args.release,height) for height in (7,9)]
    args.output.write_text(json.dumps(results,indent=2)+'\n')
