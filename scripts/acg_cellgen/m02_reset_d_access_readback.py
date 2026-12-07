"""Read the reset D terminal's preferred routing contacts from a native Ibex database."""
from collections import Counter
import json
import os
from pathlib import Path

import openroad


def contacts(database):
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(database))
    result = {}
    for inst in design.getBlock().getInsts():
        master = inst.getMaster()
        if master.getName() != 'research_nand_dff_reset_v1':
            continue
        pin = inst.findITerm('D')
        net = pin.getNet()
        points = []
        for access in pin.getPrefAccessPoints():
            layer = access.getLayer().getName()
            x, y = access.getPoint()
            physical_pin = access.getMPin()
            if physical_pin is None or physical_pin.getMTerm() != pin.getMTerm():
                raise ValueError('Preferred contact belongs to another terminal on '+inst.getName())
            inside = any(box.getTechLayer().getName() == layer and box.xMin() <= x <= box.xMax()
                         and box.yMin() <= y <= box.yMax() for box in physical_pin.getGeometry())
            points.append(dict(layer=layer,x=x,y=y,inside=inside))
        result[inst.getName()] = dict(net=net.getName() if net is not None else None,points=points)
    if not result:
        raise ValueError('No reset D terminals found')
    return result


def verify_substitution(before, after):
    if {inst:row['net'] for inst,row in before.items()} != {inst:row['net'] for inst,row in after.items()}:
        raise ValueError('Reset D connectivity differs after substitution')
    if any(row['points'] for row in after.values()):
        raise ValueError('A stale preferred routing contact remains on reset D')


if __name__ == '__main__':
    from m02_7t_dff_catalog import ref
    path = Path(os.environ['M02_DB']).resolve(strict=True)
    rows = contacts(path)
    connected = [row for row in rows.values() if row['net'] is not None]
    layers = Counter(p['layer'] for row in connected for p in row['points'])
    missing = sum(not row['points'] for row in connected)
    outside = sum(not p['inside'] for row in rows.values() for p in row['points'])
    report = dict(database=ref(path),instances=len(rows),connected=len(connected),withoutPreferredContact=missing,
                  pointsOutsidePin=outside,pointsByLayer=dict(layers),terminals=rows)
    output = Path(os.environ['M02_ACCESS_REPORT'])
    from tempfile import NamedTemporaryFile
    with NamedTemporaryFile(mode='w',dir=output.parent,delete=False) as pending:
        json.dump(report,pending,indent=2)
        pending.write('\n')
    Path(pending.name).replace(output)
