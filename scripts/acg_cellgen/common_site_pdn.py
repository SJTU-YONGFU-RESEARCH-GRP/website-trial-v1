#!/usr/bin/env python3
"""Bounded common selected-master site/edge-rail adapter. Geometry diagnostic only.

Import derive_geometry in ordinary Python; run native fixture with OpenROAD -python.
No library-name recipes, support-cell fallback, flow eligibility or signoff claim.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path


def derive_geometry(masters, layers):
    if not masters:
        raise ValueError("no selected masters")
    sites = {(m['site'], m['siteWidth'], m['siteHeight']) for m in masters}
    if len(sites) != 1:
        raise ValueError("selected masters require different sites")
    site, sw, height = sites.pop()
    if min(sw, height) <= 0:
        raise ValueError("invalid site dimensions")
    candidates = None
    per_master = {}
    for m in masters:
        if m['height'] not in (height, 2*height) or m['width'] <= 0 or m['width'] % sw:
            raise ValueError(m['name'] + ': unsupported single/double-height site geometry')
        if m.get('origin', [0, 0]) != [0, 0]:
            raise ValueError(m['name'] + ': unsupported nonzero master origin')
        pins = {}
        for pin in m['pg']:
            kind = pin['kind']
            options = {}
            for layer, x0, y0, x1, y1 in pin['rectangles']:
                if layer not in layers or layers[layer]['direction'] != 'HORIZONTAL':
                    continue
                for edge in range(0, m['height']+1, height):
                    if x0 < x1 and y0 < edge < y1:
                        options.setdefault((layer, edge), []).append([x0, y0, x1, y1])
            if not options:
                # Well/body pins without a horizontal row-edge rail are not followpins.
                continue
            if kind in pins:
                raise ValueError(m['name'] + ': ambiguous supply pins')
            pins[kind] = {'name': pin['name'], 'options': options}
        if set(pins) != {'POWER', 'GROUND'}:
            raise ValueError(m['name'] + ': missing power/ground row-edge rails')
        # A double-height R0 cell can use the upper ground stripe at 2H.
        # Accept a layer only if every edge for each supply has the same polarity.
        choices = set()
        for layer in layers:
            phases = [{edge % (2*height) for metal, edge in pins[kind]['options'] if metal == layer}
                      for kind in ('POWER', 'GROUND')]
            if len(phases[0]) == len(phases[1]) == 1 and phases[0] != phases[1]:
                choices.add((layer, next(iter(phases[0])), next(iter(phases[1]))))
        candidates = choices if candidates is None else candidates & choices
        per_master[m['name']] = pins
    if not candidates:
        raise ValueError('no common layer/edge/polarity rail interface')
    # Highest routing level is a common, name-independent policy. Ties fail closed.
    rank = max(layers[x[0]]['level'] for x in candidates)
    best = [x for x in candidates if layers[x[0]]['level'] == rank]
    if len(best) != 1:
        raise ValueError('ambiguous common rail interface')
    layer, power_edge, ground_edge = best[0]
    widths, evidence = [], {}
    for m in masters:
        pins = per_master[m['name']]
        evidence[m['name']] = {}
        for kind, edge in [('POWER', power_edge), ('GROUND', ground_edge)]:
            all_rects = []
            edge_rows = []
            for (metal, physical_edge), rects in sorted(pins[kind]['options'].items()):
                if metal != layer or physical_edge % (2*height) != edge:
                    continue
                all_rects.extend(rects)
                widths.extend(2*min(physical_edge-r[1], r[3]-physical_edge) for r in rects)
                intervals = sorted((max(0,r[0]),min(m['width'],r[2])) for r in rects
                                   if r[2]>0 and r[0]<m['width'])
                gaps, cursor = [], 0
                for left,right in intervals:
                    if left>cursor:
                        gaps.append([cursor,left])
                    cursor=max(cursor,right)
                if cursor<m['width']:
                    gaps.append([cursor,m['width']])
                edge_rows.append({'edge':physical_edge, 'uncoveredXIntervalsDbu':gaps})
            record = {'pin':pins[kind]['name'], 'rectangles':all_rects}
            if len(edge_rows) == 1:
                record.update(edge_rows[0])
            else:
                record['edges'] = edge_rows
            evidence[m['name']][kind] = record
    grid = layers[layer]['grid']
    # Even manufacturing-grid width keeps both stripe edges on grid.
    width = min(widths) // (2 * grid) * (2 * grid)
    if width < layers[layer]['minWidth']:
        raise ValueError('common centered rail band below technology minimum width')
    return {'schemaVersion': 'acg.common-site-pdn.v1', 'diagnosticOnly': True,
            'eligibleForFlow': False, 'site': {'name': site, 'widthDbu': sw, 'heightDbu': height},
            'rail': {'layer': layer, 'widthDbu': width, 'powerEdgeDbu': power_edge,
                     'groundEdgeDbu': ground_edge, 'sameNetPitchDbu': 2*height},
            'masters': masters, 'edgeRailEvidence': evidence,
            'unverifiedGates': ['row abutment and well continuity', 'pin access',
                'support closure', 'electrical qualification', 'GDS/LEF identity',
                'PDN connectivity/IR and signoff rules']}


def snapshot(db, names):
    masters = []
    for name in names:
        found = [m for lib in db.getLibs() for m in lib.getMasters() if m.getName() == name]
        if len(found) != 1:
            raise ValueError('missing/ambiguous selected master: ' + name)
        m = found[0]
        site = m.getSite()
        if site is None:
            raise ValueError(name + ': no site')
        pg = []
        for term in m.getMTerms():
            if term.getSigType() not in ('POWER', 'GROUND'):
                continue
            rects = []
            for pin in term.getMPins():
                for box in pin.getGeometry():
                    layer = box.getTechLayer()
                    if layer and layer.getRoutingLevel() > 0:
                        rects.append([layer.getName(), box.xMin(), box.yMin(), box.xMax(), box.yMax()])
            pg.append({'name': term.getName(), 'kind': term.getSigType(), 'rectangles': rects})
        masters.append({'name': name, 'width': m.getWidth(), 'height': m.getHeight(),
            'origin': list(m.getOrigin()), 'site': site.getName(), 'siteWidth': site.getWidth(),
            'siteHeight': site.getHeight(), 'symmetryX': m.getSymmetryX(),
            'symmetryY': m.getSymmetryY(), 'pg': pg})
    tech = db.getTech()
    layers = {l.getName(): {'level': l.getRoutingLevel(), 'direction': l.getDirection(),
        'minWidth': l.getWidth(), 'grid': tech.getManufacturingGrid()} for l in tech.getLayers()
        if l.getRoutingLevel() > 0}
    return masters, layers


def derive_loaded_design(db, support_masters=()):
    """Derive actual mapped plus already resolved support masters; never scan unrelated cells."""
    chip = db.getChip()
    if chip is None or chip.getBlock() is None:
        raise ValueError('no linked design')
    names = sorted({i.getMaster().getName() for i in chip.getBlock().getInsts()} | set(support_masters))
    return derive_geometry(*snapshot(db, names))


def tcl(design, command):
    value = design.evalTclString(command)
    if value.startswith('Error:'):
        raise ValueError(value)
    return value


def selected_master_names(available, requested):
    """Require every requested master; never silently intersect inventories."""
    if not isinstance(requested, list) or not requested or any(not isinstance(n, str) or not n for n in requested) or len(set(requested)) != len(requested):
        raise ValueError('invalid common candidate names')
    missing = set(requested) - set(available)
    if missing:
        raise ValueError('selected masters missing: ' + ', '.join(sorted(missing)))
    return sorted(requested)


def native_fixture(args):
    from openroad import Tech, Design
    import odb
    output = Path(args.output)
    if any(c in str(output) for c in '{}\n\r'):
        raise ValueError('unsupported Tcl output path')
    output.mkdir(parents=True, exist_ok=False)
    paths = {'tech': Path(args.tech), 'lef': Path(args.lef), 'liberty': Path(args.liberty),
             'catalog': Path(args.catalog), 'adapter': Path(__file__).resolve()}
    for path in paths.values():
        if any(c in str(path) for c in '{}\n\r'):
            raise ValueError('unsupported Tcl input path')
    raw = {k: p.read_bytes() for k, p in paths.items()}
    catalog = json.loads(raw['catalog'])
    if set(catalog) != {'schemaVersion', 'candidateMasters'} or catalog['schemaVersion'] != 'acg.geometry-catalog.v1':
        raise ValueError('invalid common geometry catalog')
    if not isinstance(catalog['candidateMasters'], list) or not catalog['candidateMasters'] or any(not isinstance(n,str) for n in catalog['candidateMasters']) or len(set(catalog['candidateMasters'])) != len(catalog['candidateMasters']):
        raise ValueError('invalid common candidate names')
    tech = Tech()
    tech.readLef(str(paths['tech']))
    tech.readLef(str(paths['lef']))
    design = Design(tech)
    db = tech.getDB()
    available = {m.getName() for lib in db.getLibs() for m in lib.getMasters()}
    names = selected_master_names(available, catalog['candidateMasters'])
    masters, layers = snapshot(db, names)
    report = derive_geometry(masters, layers)
    report['inputSha256'] = {k: hashlib.sha256(v).hexdigest() for k, v in raw.items()}
    report['sourcePaths'] = {k: str(p.resolve()) for k, p in paths.items()}
    report['libertyUsedForTiming'] = False
    report['scope'] = 'Empty linked geometry fixture; selected candidate master instances, four rows and followpin stripes only. No synthesis, CTS, route, GDS or library qualification.'
    dbu = db.getTech().getDbUnitsPerMicron()
    sw, h = report['site']['widthDbu'], report['site']['heightDbu']
    core_width = math.ceil(2*sum(m['width'] for m in masters)/sw)*sw
    x, y = 2*sw, 2*h
    top = output/'empty.v'
    top.write_text('module common_geometry_fixture(); endmodule\n')
    # Tcl brace quoting with fixed values and paths validated by pathlib below.
    for path in paths.values():
        if any(c in str(path) for c in '{}\n\r'):
            raise ValueError('unsupported Tcl input path')
    tcl(design, 'read_verilog {' + str(top) + '}')
    tcl(design, 'link_design common_geometry_fixture')
    fmt = lambda values: ' '.join(str(v/dbu) for v in values)
    command = ('initialize_floorplan -die_area {' + fmt([0,0,x+core_width+2*sw,y+6*h]) +
               '} -core_area {' + fmt([x,y,x+core_width,y+4*h]) + '} -site {' + report['site']['name'] + '}')
    tcl(design, command)
    block = design.getBlock()
    rows = sorted(block.getRows(), key=lambda r: r.getOrigin()[1])
    report['floorplanCommand'] = command
    report['rows'] = [{'name': r.getName(), 'originDbu': list(r.getOrigin()),
        'orientation': r.getOrient(), 'site': r.getSite().getName(),
        'count': r.getSiteCount(), 'spacingDbu': r.getSpacing()} for r in rows]
    if len(rows) != 4 or any(r.getSite().getName() != report['site']['name'] for r in rows):
        raise ValueError('native floorplan row/site mismatch')
    if any(rows[i+1].getOrigin()[1]-rows[i].getOrigin()[1] != h for i in range(3)):
        raise ValueError('native row pitch mismatch')
    report['orientationUnsupportedMasters'] = [m['name'] for m in masters
        if any(r.getOrient() == 'MX' for r in rows) and not m['symmetryX']]
    report['allRowOrientationsDeclaredByMasters'] = not report['orientationUnsupportedMasters']
    # Place representatives only in R0. MX rows remain an explicit unqualified gate.
    placements = {}
    cursor = x
    for index, name in enumerate(names):
        master = next(m for lib in db.getLibs() for m in lib.getMasters() if m.getName()==name)
        inst = odb.dbInst.create(block, master, 'selected_'+str(index))
        inst.setLocation(cursor, y)
        placements[inst.getName()] = (cursor, y)
        cursor += master.getWidth()
        inst.setPlacementStatus('PLACED')
    for kind in ('POWER', 'GROUND'):
        net = odb.dbNet.create(block, kind)
        net.setSigType(kind)
        net.setSpecial()
        for inst in block.getInsts():
            pin_name = report['edgeRailEvidence'][inst.getMaster().getName()][kind]['pin']
            inst.findITerm(pin_name).connect(net)
    rail = report['rail']
    if rail['powerEdgeDbu'] != h:
        raise ValueError('unsupported native followpins row power polarity; no implicit reversal')
    commands = ['set_voltage_domain -name CORE -power POWER -ground GROUND',
        'define_pdn_grid -name common_geometry -voltage_domains CORE',
        'add_pdn_stripe -grid common_geometry -layer {'+rail['layer']+'} -width '+str(rail['widthDbu']/dbu)+
        ' -pitch '+str(rail['sameNetPitchDbu']/dbu)+' -offset 0 -followpins', 'pdngen']
    report['pdnCommands'] = commands
    for command in commands:
        tcl(design, command)
    shapes = []
    for net in block.getNets():
        for wire in net.getSWires():
            for box in wire.getWires():
                if not box.isVia():
                    shapes.append({'net': net.getName(), 'layer': box.getTechLayer().getName(),
                        'rectDbu': [box.xMin(),box.yMin(),box.xMax(),box.yMax()]})
    if not shapes:
        raise ValueError('native PDN emitted no stripes')
    report['nativePdnShapes'] = shapes
    for row in rows:
        if row.getOrient() not in ('R0', 'MX'):
            raise ValueError('unsupported native row orientation')
        for kind, edge in [('POWER',rail['powerEdgeDbu']),('GROUND',rail['groundEdgeDbu'])]:
            center = row.getOrigin()[1] + (edge if row.getOrient()=='R0' else h-edge)
            if not any(s['net']==kind and s['layer']==rail['layer'] and s['rectDbu'][1] < center < s['rectDbu'][3] for s in shapes):
                raise ValueError('native row stripe polarity mismatch')
    contacts = []
    for inst in block.getInsts():
        ix, iy = placements[inst.getName()]
        for kind in ('POWER','GROUND'):
            rects = report['edgeRailEvidence'][inst.getMaster().getName()][kind]['rectangles']
            for r in rects:
                hits = [s for s in shapes if s['net']==kind and s['layer']==rail['layer'] and
                    max(s['rectDbu'][0],ix+r[0]) < min(s['rectDbu'][2],ix+r[2]) and
                    max(s['rectDbu'][1],iy+r[1]) < min(s['rectDbu'][3],iy+r[3])]
                if not hits:
                    raise ValueError('native followpin stripe misses selected PG edge segment')
            contacts.append({'instance': inst.getName(), 'kind': kind, 'edgeSegmentsChecked':len(rects)})
    report['pgIntersectionChecks'] = contacts
    report['observedInstances'] = [{'name': inst.getName(), 'master': inst.getMaster().getName(),
        'orientation': inst.getOrient(), 'originDbu': list(inst.getLocation())} for inst in block.getInsts()]
    tcl(design, 'write_def {'+str(output/'floorplan.def')+'}')
    if any(p.read_bytes()!=raw[k] for k,p in paths.items()):
        raise ValueError('input changed during native fixture')
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'report':str(output/'report.json'), 'site':report['site'], 'rail':rail,
                      'eligibleForFlow':False, 'orientationUnsupportedMasters':report['orientationUnsupportedMasters']}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('tech','lef','liberty','catalog','output'):
        parser.add_argument('--'+key,required=True)
    args = parser.parse_args()
    if any(not Path(getattr(args,k)).is_absolute() for k in ('tech','lef','liberty','catalog','output')):
        parser.error('absolute paths required')
    native_fixture(args)


if __name__ == '__main__':
    main()
