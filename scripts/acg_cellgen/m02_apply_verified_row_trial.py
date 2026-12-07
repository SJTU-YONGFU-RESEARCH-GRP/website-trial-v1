"""Prepare a full-chip VDD candidate from a verified local spacing repair."""
import json
import os
import re
import sys
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import odb
import openroad
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m02_compare_ground_trial import compare, markers
from m02_ibex_finish_from_floorplan import checked, ref, save
from m02_placed_rail_contacts import bounds
from m02_trial_row_ground_width import inspect, narrow_row_rails


def row_rectangles(block, rail):
    return Counter(bounds(box) for wire in block.findNet(rail).getSWires() for box in wire.getWires()
                   if not box.isVia() and box.getTechLayer().getName()=='met1')


def reread_rows(path, rail):
    db = odb.dbDatabase.create()
    try:
        block = odb.read_db(db, str(path)).getChip().getBlock()
        return row_rectangles(block, rail)
    finally:
        odb.dbDatabase.destroy(db)


def prepare(trial, output):
    proof = compare(trial)
    if not proof['localTargetFixVerified']:
        raise ValueError('Local routing did not verify this repair')
    extraction = json.loads(checked(json.loads(trial.read_text())['extraction']).read_text())
    source = json.loads(checked(extraction['source']).read_text())
    if source['inspectedDatabase'] != extraction['database']:
        raise ValueError('Local input database differs from marker selection')
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(checked(extraction['database'])))
    block = design.getBlock()
    units = block.getDbUnitsPerMicron()
    layer = tech.getDB().getTech().findLayer('met1')
    rows = row_rectangles(block,'VDD')
    archive = markers(proof['sourceReport'])
    selected = set()
    for number in proof['targetMarkerNumbers']:
        rule, nets, shape = archive[number-1]
        match = re.fullmatch(r'bbox = \(([^,]+), ([^)]+)\) - \(([^,]+), ([^)]+)\) on Layer met1', shape)
        if rule!='Metal Spacing' or 'net:VDD' not in nets or not match:
            raise ValueError('Expected a met1 VDD spacing marker')
        x,y,X,Y = [Decimal(v)*units for v in match.groups()]
        if layer.getSpacing()-(Y-y)!=20:
            raise ValueError('Marker clearance differs from the verified 20 DBU row inset')
        row, = [r for r in rows if r[0]<=x<X<=r[2] and r[3]-r[1]==480 and (r[1]==Y or r[3]==y)]
        selected.add(row)
    baseline_local = reread_rows(checked(extraction['baseline']), 'VDD')
    candidate_local = reread_rows(checked(extraction['candidate']), 'VDD')
    expected = rows.copy()
    for row in selected:
        a,b,c,d = row
        narrowed = (a,b+20,c,d-20)
        if (baseline_local[row], candidate_local[row], baseline_local[narrowed], candidate_local[narrowed]) != (1,0,0,1):
            raise ValueError('Local trial did not apply the selected width at the marker')
        expected.subtract([row])
        expected.update([narrowed])
    hook = Path(__file__).with_name('m02_route_supply_completion.tcl').resolve()
    design.evalTclString('source {'+str(hook)+'}')
    with TemporaryDirectory(dir=output.parent) as work:
        stage = Path(work)/'candidate'
        stage.mkdir()
        changed = narrow_row_rails(block,'VDD',20,selected=selected)
        audit = inspect(design,stage)
        if not audit['contacts']['passed'] or not all(v['passed'] for v in audit['grids'].values()):
            raise ValueError('Full-chip supply connectivity failed')
        snapshot = stage/'input.odb'
        design.writeDb(str(snapshot))
        if reread_rows(snapshot, 'VDD') != +expected or reread_rows(snapshot, 'VSS') != row_rectangles(block, 'VSS'):
            raise ValueError('Exported candidate supply rows differ from the selected geometry')
        binding = dict(ref(snapshot),path=str(output/'input.odb'))
        save(stage/'receipt.json',dict(localComparison=proof,inputDatabase=extraction['database'],
             changedVddRows=changed,targetMarkers=proof['targetMarkerNumbers'],connectionHook=ref(hook),
             insetDbu=20,candidate=binding,**audit))
        stage.rename(output)


if __name__=='__main__':
    prepare(Path(os.environ['M02_LOCAL_COMPARISON']).resolve(),Path(os.environ['M02_FULL_CANDIDATE']).resolve())
