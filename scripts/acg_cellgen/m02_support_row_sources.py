"""Reconstruct the flattened M02 R0 fixtures from exact source GDS elements."""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct

from common_gds_assembly import parse, records
from research_admission import checked, read_json


def elements(ref, dx=0, rename=None):
    _, cells, grid, _ = parse(checked(ref).read_bytes())
    if len(cells) != 1 or str(grid) != '0.00025':
        raise ValueError('Expected one flat SKY130 structure on the retained grid')
    name, body = next(iter(cells.items()))
    inventory = Counter()
    element = None
    for kind, dtype, raw in records(body):
        if kind in (5, 6, 7) and element is None:
            continue
        if kind in (8, 9, 12):
            if element is not None:
                raise ValueError('Nested element')
            element = []
        if element is None:
            raise ValueError('Unsupported flat element or hierarchy')
        if kind == 16:
            points = struct.iter_unpack('>ii', raw[4:])
            raw = raw[:4] + b''.join(struct.pack('>ii', x+dx, y) for x,y in points)
        if kind == 25 and rename:
            label = raw[4:].rstrip(b'\0').decode('ascii')
            label = rename.get(label, label).encode('ascii')
            label += b'\0' * (len(label) % 2)
            raw = struct.pack('>HBB', len(label)+4, kind, dtype) + label
        element.append(raw)
        if kind == 17:
            inventory[b''.join(element)] += 1
            element = None
    if element is not None or not inventory:
        raise ValueError('Incomplete GDS elements')
    return name, inventory


def verify_row(row, placements, selected):
    top, actual = elements(row['gds'])
    if top != row['top']:
        raise ValueError('Tested row top differs')
    expected = Counter()
    included = []
    for ref, offset, labels, role in placements:
        name, shapes = elements(ref, offset, labels)
        if role:
            if name not in selected or selected[name]['role'] != role or selected[name]['gds']['sha256'] != ref['sha256']:
                raise ValueError('Row support differs from selected source: ' + name)
            included.append(name)
        expected.update(shapes)
    if expected != actual:
        raise ValueError(f'{top}: {sum((expected-actual).values())} missing and {sum((actual-expected).values())} extra GDS elements')
    return dict(top=top, gds=row['gds'], elements=sum(actual.values()), supports=included)


def verify_rows(membership, rows):
    bundle = read_json(membership['inputs']['bundle'])
    context = read_json(bundle['context'])
    selected = membership['masters']
    proofs = []
    if 'bindings' in context:
        row, = rows
        # Retained 7T fixture: INV, six fillers, tap, INV.
        assembly = read_json(bundle['source'])
        neighbor, = [c for c in assembly['selection']['cells'] if c['masterName']=='sky130_inverter_w2_0']
        lef = checked(neighbor['lef']).read_text()
        from support_role_resolver import lef_blocks
        import re
        from decimal import Decimal
        width, = re.findall(r'\bSIZE\s+([.0-9]+)\s+BY\s+[.0-9]+\s*;', lef_blocks(lef,'MACRO')[neighbor['masterName']])
        x = Decimal(width)*4000
        if int(x)!=x:
            raise ValueError('Nonintegral neighbor width')
        placements = [(neighbor['gds'],0,{'A':'A1','Y':'Y1'},None)]
        for item in sorted(context['bindings'],key=lambda i:i['widthNm']):
            placements.append((item['gds'],int(x),{},item['role']))
            x += item['widthNm']*4
        placements.append((neighbor['gds'],int(x),{'A':'A2','Y':'Y2'},None))
        proofs.append(verify_row(row,placements,selected))
    else:
        repair = read_json(context['supportGeometryRepair'])
        cases = read_json(repair['contextProof'])['cases']
        for row in rows:
            case, = [c for c in cases if c['top']==row['top']]
            if case['gds']['sha256'] != row['gds']['sha256']:
                raise ValueError('Tested row differs from placement receipt')
            placements=[]
            x=0
            for i,p in enumerate(case['placements']):
                if p['id']!=f'c{i}' or p['originNm']!=[x,0] or p['widthNm']<=0:
                    raise ValueError('Invalid R0 adjacency')
                labels={n:f'c{i}_{n}' for n in {'inv':['A','Y'],'nand':['A','B','Y','net_1'],'tap':[],'fill':[]}[p['kind']]}
                role={'fill':'filler','tap':'well_tap'}.get(p['kind'])
                placements.append((p['source'],4*x,labels,role))
                x+=p['widthNm']
            proofs.append(verify_row(row,placements,selected))
    expected=Counter(name for name,item in selected.items() if item['role'] in ('filler','well_tap'))
    if len(expected)!=7 or Counter(n for p in proofs for n in p['supports'])!=expected:
        raise ValueError('Incomplete tap and filler inventory')
    return proofs


def verify_selected_reports(report_ref, plan, parsers):
    import subprocess
    import m02_support_candidate_membership as membership_parser
    here = Path(__file__).resolve()
    reader = here.with_name('m02_support_report_readback.py')
    if (checked(parsers['supportRows']) != here or checked(parsers['supportReader']) != reader or
            checked(parsers['supportMembership']) != Path(membership_parser.__file__).resolve() or
            Path(membership_parser.__file__).resolve() != here.with_name('m02_support_candidate_membership.py')):
        raise ValueError('Different installed support parser')
    receipt = read_json(report_ref)
    membership = read_json(receipt['membership'])
    bundle = read_json(membership['inputs']['bundle'])
    antenna = read_json(membership['inputs']['antenna'])
    selected = membership_parser.check(plan,bundle,antenna)
    if (membership['masters'] != selected or receipt['context'] != bundle['context'] or
            receipt['antenna']['gds'] != antenna['gds'] or receipt['antenna']['lvs'] != antenna['extraction'] or
            [r['report'] for r in receipt['antenna']['drc']] != antenna['drc']):
        raise ValueError('Support report does not bind selected geometry')
    rows = verify_rows(membership,receipt['rows'])
    executable = checked(dict(path='/usr/bin/klayout',sha256='db14457010e8dc863945cb59388b4bfe2d71189f502f51b7e20a609ba148b319'))
    result = subprocess.run([str(executable),'-b','-r',str(reader),'-rd','checked_report_path='+report_ref['path'],
                             '-rd','checked_report_sha='+report_ref['sha256']],capture_output=True,text=True,timeout=30)
    if result.returncode or 'M02_SUPPORT_NATIVE_REPLAY_OK' not in result.stdout.splitlines():
        raise ValueError('Native support report readback failed: '+result.stderr[-500:])
    return dict(masters=sorted(selected),rows=rows,antenna=receipt['antenna'],report=report_ref,
                scope='Selected masters in retained row fixtures and standalone antenna only')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('report',type=Path)
    report=json.loads(ap.parse_args().report.read_text())
    print(json.dumps(verify_rows(read_json(report['membership']),report['rows']),indent=2))
