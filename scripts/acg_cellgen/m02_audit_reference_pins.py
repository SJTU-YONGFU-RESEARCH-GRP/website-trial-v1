"""Audit all selected official PG interfaces and record exact substrate access differences."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
try:
    import klayout.db as db
except ModuleNotFoundError:
    import pya as db

import research_site_pdn_geometry_v1 as geometry
import research_site_pdn_measure_v1 as measure
from site_pdn_selected_measure_v1 import sky130hd_supplies


def audit(fixture_request, gds_request, output):
    fixture = json.loads(fixture_request.read_bytes())['inputs']
    common = json.loads(gds_request.read_bytes())['commonGds']
    names = json.loads(geometry.checked(fixture['catalog']))['candidateMasters']
    derived = geometry.derive(geometry.checked(fixture['tech']).decode(),
                              geometry.checked(fixture['lef']).decode(), names)
    geometry.hash_large(common)
    layout = db.Layout()
    layout.read(common['path'])
    rows = {}
    for master in derived['masters']:
        name = master['name']
        cell = layout.cell(name)
        cell.flatten(-1, False)
        regions, texts = measure.geometry(layout, cell, db)
        row = rows[name] = {}
        try:
            row['measurement'] = sky130hd_supplies(master,derived['dbuPerUm'],regions,texts,measure,db)
        except ValueError as error:
            row['error'] = str(error)
        if 'bodyContactExtraction' in row.get('measurement', {}):
            # Mutate isolated copies of the measured conductors, leaving the input GDS intact.
            metal_bounds = regions[(68, 20)].bbox()
            controls = {}
            for label, layer, replacement, expected in (
                ('openLicon', (66, 44), db.Region(), 'disconnected body contact'),
                ('openMcon', (67, 44), db.Region(), 'disconnected body contact'),
                ('shortRails', (68, 20), db.Region(metal_bounds), 'shorted body contacts'),
            ):
                corrupted = dict(regions)
                corrupted[layer] = replacement
                try:
                    sky130hd_supplies(master, derived['dbuPerUm'], corrupted, texts, measure, db)
                except ValueError as error:
                    if expected not in str(error):
                        raise
                    controls[label] = str(error)
                else:
                    raise AssertionError(f'{name}: accepted {label}')
            row['faultControls'] = controls
        # Record the metal-rail result independently of the substrate access result.
        rails = [dict(p,rectangles=[r for r in p['rectangles'] if r[0] not in ('pwell','nwell')])
                 for p in master['pg'] if p['name'] in ('VPWR','VGND')]
        row['railMeasurement'] = sky130hd_supplies(dict(master,pg=rails),derived['dbuPerUm'],regions,texts,measure,db)
        if 'error' not in row:
            continue
        from fractions import Fraction
        scale = measure.exact_integer(Fraction(1,derived['dbuPerUm']) / measure.QUANTUM)
        for pin in master['pg']:
            substrate = db.Region()
            for layer,*coordinates in pin['rectangles']:
                if layer == 'pwell':
                    substrate.insert(db.Box(*(v*scale for v in coordinates)))
            if substrate.is_empty():
                continue
            physical = regions.get((122,16),db.Region())
            missing = substrate - physical
            if not missing.is_empty():
                row['pwell'] = dict(pin=pin['name'],lef=str(substrate),gdsAccess=str(physical),
                    outsideAreaUm2=float(missing.area()*measure.QUANTUM**2),
                    sharedAreaUm2=float((substrate & physical).area()*measure.QUANTUM**2))
    geometry.hash_large(common)
    result = dict(fixtureRequest=geometry.reference(fixture_request),candidateRequest=geometry.reference(gds_request),
        checker=geometry.reference(Path(__file__).with_name('site_pdn_selected_measure_v1.py')),commonGds=common,
        quantumUm=float(measure.QUANTUM),masters=rows)
    output.write_text(json.dumps(result,indent=2)+'\n')
    print(len(rows),'checked;',sum('error' in r for r in rows.values()),'strict failures')
    for name,row in rows.items():
        if 'error' in row:
            print(name,row['error'],row.get('pwell',{}))


if 'fixture_file' in globals():
    audit(Path(fixture_file),Path(candidate_file),Path(output_file))
elif __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('fixture','candidate','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    audit(args.fixture,args.candidate,args.output)
