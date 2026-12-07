#!/usr/bin/env python3
"""Research SKY130 GDS-to-LEF writer. Run with KLayout's embedded Python:
klayout -b -r lef_writer.py -rd request=/absolute/request.json

Request: {gds, manifest, netlist, subckt, layerMap, lef, evidence, siteWidthNm,
          pins: {net: INPUT|OUTPUT|INOUT|POWER|GROUND}}. Paths are absolute.
Routed schema-v1 or complete schema-v2 AutoCellGen manifests are accepted.
Legacy manifests require siteHeightNm and rowCount. A research site is emitted;
this makes no claim of compatibility with a foundry library.

Composite assemblies opt in only with an external-composite-v1 map and an
absolute compositeBoundary JSON path. Its acg.lef.composite-boundary.v1 contract
binds sourceGdsSha256, topcell, dbuUm, sourceOriginDbu [x,y], sizeDbu [w,h], and
nonempty provenance. The nominal Y span must equal the retained parent boxes;
X origin/width use the declared site grid. All mapped geometry is translated
only in LEF; inverse unions and PG-only overhang are checked. Source GDS is
never modified; the declaration is an abstract frame, not a physical boundary.
"""
import hashlib
import json
import math
import re
from decimal import Decimal
from pathlib import Path

import pya


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fail(message):
    raise ValueError(message)


def ident(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', value):
        fail('invalid LEF identifier')
    return value


def num(v):
    return format(v.normalize(), 'f')


def decompose_region(region):
    """Return hole-free polygons only when their union exactly preserves region."""
    pieces = []
    for shape in region.decompose_convex().each():
        if not shape.is_polygon():
            fail('unsupported decomposition shape')
        poly = shape.polygon
        points = list(poly.each_point_hull())
        if poly.holes() or poly.area() <= 0 or len(set((p.x, p.y) for p in points)) < 3:
            fail('invalid polygon in geometry decomposition')
        pieces.append(poly)
    verify_decomposition(region, pieces)
    return pieces


def verify_decomposition(region, pieces):
    reconstructed = pya.Region()
    for poly in pieces:
        if poly.holes() or poly.area() <= 0:
            fail('invalid polygon in geometry decomposition')
        reconstructed.insert(poly)
    if not (region - reconstructed).is_empty() or not (reconstructed - region).is_empty():
        fail('geometry decomposition does not preserve the original region')


def run(request_path):
    req = json.loads(Path(request_path).read_text())
    for key in ('gds', 'manifest', 'netlist', 'layerMap', 'lef', 'evidence'):
        if not Path(req[key]).is_absolute():
            fail('all paths must be absolute')
    gds, manifest_path, map_path = map(Path, (req['gds'], req['manifest'], req['layerMap']))
    manifest = json.loads(manifest_path.read_text()); mapping = json.loads(map_path.read_text())
    version = manifest.get('schema_version')
    if manifest.get('technology') != 'sky130' or version not in (1, 2) or manifest.get('mode') != 'routed' or (version == 2 and manifest.get('projection_status') != 'COMPLETE'):
        fail('routed SKY130 evidence with complete projection required')
    if mapping.get('schemaVersion') not in ('acg.lef.layer-map.v1', 'acg.lef.layer-map.v2', 'acg.lef.layer-map.v3') or mapping.get('technology') != 'sky130':
        fail('invalid layer map')
    topname = ident(manifest.get('topcell')); pins = req['pins']
    if not isinstance(pins, dict) or not pins:
        fail('explicit port directions required')
    for name, direction in pins.items():
        ident(name)
        if direction not in ('INPUT', 'OUTPUT', 'INOUT', 'POWER', 'GROUND'):
            fail('invalid port direction')
    lines = Path(req['netlist']).read_text().splitlines()
    subckt = ident(req['subckt']); starts = [i for i, line in enumerate(lines) if re.match(r'^\s*\.subckt\s+' + re.escape(subckt) + r'(?:\s|$)', line, re.I)]
    if len(starts) != 1: fail('netlist must contain one selected subcircuit')
    start = starts[0]; tokens = lines[start].split()
    if len(tokens) < 3 or any('=' in t for t in tokens[2:]): fail('unsupported subcircuit port declaration')
    end = next((i for i in range(start + 1, len(lines)) if re.match(r'^\s*\.ends(?:\s|$)', lines[i], re.I)), None)
    if end is None or set(tokens[2:]) != set(pins) or len(tokens[2:]) != len(pins): fail('netlist ports differ from requested directions')
    pininfo = [line for line in lines[start+1:end] if re.match(r'^\s*\*\.PININFO\s+', line, re.I)]
    if len(pininfo) != 1: fail('one explicit netlist PININFO declaration required')
    entries = pininfo[0].split()[1:]; declared = {}
    for item in entries:
        pair = item.split(':')
        if len(pair) != 2 or pair[0] in declared or pair[1].upper() not in ('I','O','B'): fail('invalid PININFO')
        declared[pair[0]] = pair[1].upper()
    if set(declared) != set(pins): fail('PININFO ports do not match subcircuit')
    if any((declared[n] == 'I' and d != 'INPUT') or (declared[n] == 'O' and d != 'OUTPUT') or (declared[n] == 'B' and d not in ('INOUT','POWER','GROUND')) for n,d in pins.items()): fail('requested direction differs from PININFO')
    if version == 2:
        expected = {t['expected_net'] for t in manifest['terminals'] if t.get('external_pin') is True}
        expected.update(r['expected_net'] for r in manifest['rails'] if r.get('external_port') is True)
        if expected != set(pins): fail('port directions do not match external manifest nets')
        if manifest.get('expected_counts', {}).get('terminals') != len(manifest['terminals']) or manifest.get('expected_counts', {}).get('rails') != len(manifest['rails']): fail('incomplete manifest counts')
    elif not set(pins).issubset({t['expected_net'] for t in manifest['terminals']}):
        fail('requested port absent from routed manifest')
    source_gds_sha = sha(gds)
    layout = pya.Layout(); layout.read(str(gds)); tops = layout.top_cells()
    if len(tops) != 1 or tops[0].name != topname or tops[0].child_instances() != 0:
        fail('one flat matching GDS top cell required')
    cell = tops[0]; dbu = Decimal(str(layout.dbu))
    # Do not silently omit any SKY130 routing or via-cut drawing present in
    # the source.  Labels and unrelated marker layers are intentionally excluded.
    # A cut is represented only by v3 maps, which emit actual LEF cut geometry.
    mapped_metal = {tuple(r['drawing']) for r in mapping.get('routing', [])}
    mapped_cut = ({tuple(r['cut']) for r in mapping.get('connectivity', [])}
                  if mapping['schemaVersion'] == 'acg.lef.layer-map.v3' else set())
    known = [(layer, 20) for layer in range(68, 73)] + [(layer, 44) for layer in range(68, 72)]
    for pair in known:
        index = layout.find_layer(*pair)
        if index is not None and any(not shape.is_text() for shape in cell.shapes(index).each()):
            allowed = mapped_metal if pair[1] == 20 else mapped_cut
            if pair not in allowed:
                fail('unmapped SKY130 routing or cut geometry %d/%d' % pair)
    if dbu <= 0 or (version == 2 and dbu != Decimal(str(manifest['dbu_um']))):
        fail('GDS and manifest DBU differ')
    def layer_index(pair):
        return layout.find_layer(int(pair[0]), int(pair[1]))
    boundary_layer = layer_index(mapping['boundary'])
    shapes = list(cell.shapes(boundary_layer).each()) if boundary_layer is not None else []
    composite = None; composite_path = None; composite_sha = None
    external_boundary = mapping.get('boundaryPolicy') == 'external-composite-v1'
    if mapping.get('boundaryPolicy') not in (None, 'external-composite-v1'):
        fail('unsupported boundary policy')
    if external_boundary:
        if mapping['schemaVersion'] != 'acg.lef.layer-map.v3' or 'compositeBoundary' not in req:
            fail('composite map requires an explicit compositeBoundary declaration')
        composite_path = Path(req['compositeBoundary'])
        if not composite_path.is_absolute(): fail('compositeBoundary path must be absolute')
        composite_bytes = composite_path.read_bytes(); composite_sha = hashlib.sha256(composite_bytes).hexdigest()
        composite = json.loads(composite_bytes)
        if (composite.get('schemaVersion') != 'acg.lef.composite-boundary.v1'
                or composite.get('sourceGdsSha256') != source_gds_sha
                or composite.get('topcell') != topname or composite.get('dbuUm') != str(dbu)):
            fail('composite boundary does not bind exact GDS, topcell and DBU')
        origin, size = composite.get('sourceOriginDbu'), composite.get('sizeDbu')
        if (not isinstance(origin, list) or len(origin) != 2 or any(type(v) is not int for v in origin)
                or not isinstance(size, list) or len(size) != 2 or any(type(v) is not int or v <= 0 for v in size)
                or not isinstance(composite.get('provenance'), str) or not composite['provenance'].strip()):
            fail('invalid composite boundary origin, size or provenance')
        if not shapes or any(not shape.is_box() for shape in shapes): fail('composite parent boundaries must be nonempty rectangles')
        box = pya.Box(origin[0], origin[1], origin[0]+size[0], origin[1]+size[1])
        if box.bottom != min(s.box.bottom for s in shapes) or box.top != max(s.box.top for s in shapes):
            fail('composite nominal Y span must match retained parent boundaries')
        if any(not (pya.Region(s.box) - pya.Region(box)).is_empty() for s in shapes):
            fail('composite boundary must contain retained parent boundaries')
    else:
        if 'compositeBoundary' in req: fail('compositeBoundary requires an explicit composite map')
        if boundary_layer is None: fail('missing boundary layer')
        if len(shapes) != 1 or not shapes[0].is_box(): fail('one rectangular boundary required')
        box = shapes[0].box
        if box.left != 0 or box.bottom != 0 or box.width() <= 0 or box.height() <= 0:
            fail('GDS boundary must have positive size and zero origin')
    row_nm = manifest['site_height_nm'] if version == 2 else req['siteHeightNm']; rows = manifest['row_count'] if version == 2 else req['rowCount']; site_nm = req['siteWidthNm']
    if any(isinstance(x, bool) or not isinstance(x, int) or x <= 0 for x in (row_nm, rows, site_nm)) or not 900 <= row_nm <= 2700:
        fail('invalid research site dimensions')
    if Decimal(box.height())*dbu*1000 != Decimal(row_nm*rows) or (Decimal(box.width())*dbu*1000) % Decimal(site_nm) != 0:
        fail('boundary and site dimensions do not align exactly')
    if composite is not None and (Decimal(box.left)*dbu*1000) % Decimal(site_nm) != 0:
        fail('composite boundary X origin must align to site width')
    site = ident('acg_sky130_research_w%d_h%d' % (site_nm, row_nm))
    directions = {}; port_regions = {}; obs = {}; labels_by_net = {name: 0 for name in pins}
    pg_overhangs = []
    window_path = Path(req['pinWindows']) if 'pinWindows' in req else None
    window_data = None
    if window_path is not None:
        if not window_path.is_absolute(): fail('pinWindows path must be absolute')
        window_data = json.loads(window_path.read_text())
        signals = {name for name, direction in pins.items() if direction not in ('POWER', 'GROUND')}
        if (window_data.get('schemaVersion') != 'acg.lef.pin-windows.v1' or window_data.get('gdsSha256') != sha(gds) or window_data.get('manifestSha256') != sha(manifest_path) or window_data.get('topcell') != topname or window_data.get('dbuUm') != str(dbu) or not isinstance(window_data.get('signals'), dict) or set(window_data['signals']) != signals):
            fail('pin window evidence does not bind exact input and signal set')
    # v2 maps opt in to strict physical connectivity through declared cut layers.
    cross_ownership = {}
    cut_shapes = []
    if mapping['schemaVersion'] in ('acg.lef.layer-map.v2', 'acg.lef.layer-map.v3'):
        if window_data is not None: fail('cross-layer ownership does not support selected windows')
        rules = mapping['routing']; names = [ident(rule['lef']) for rule in rules]
        if len(set(names)) != len(names): fail('duplicate routing layer')
        comps = {}; parent = {}; owner = {}
        for rule in rules:
            name = rule['lef']; li = layer_index(rule['drawing']); region = pya.Region()
            if li is not None:
                for shape in cell.shapes(li).each():
                    if shape.is_text(): continue
                    if not (shape.is_box() or shape.is_polygon() or shape.is_path()): fail('unsupported routing shape')
                    region += pya.Region(shape.box if shape.is_box() else shape.polygon)
            comps[name] = [pya.Region(poly) for poly in region.each_merged()]
            for i in range(len(comps[name])): parent[(name,i)] = (name,i)
        def root(node):
            while parent[node] != node:
                parent[node] = parent[parent[node]]; node = parent[node]
            return node
        via_rules = mapping.get('connectivity')
        if not isinstance(via_rules, list) or not via_rules: fail('missing via connectivity rules')
        seen_cuts = set(); seen_cut_names = set()
        for via in via_rules:
            lower, upper, cut = via.get('lower'), via.get('upper'), via.get('cut')
            if lower not in comps or upper not in comps or lower == upper or not isinstance(cut,list) or len(cut)!=2 or any(type(x) is not int or x < 0 for x in cut) or tuple(cut) in seen_cuts: fail('invalid via connectivity rule')
            cut_lef = None
            if mapping['schemaVersion'] == 'acg.lef.layer-map.v3':
                cut_lef = ident(via.get('lef'))
                if cut_lef in names or cut_lef in seen_cut_names: fail('duplicate cut layer name')
                seen_cut_names.add(cut_lef)
            seen_cuts.add(tuple(cut)); li = layer_index(cut)
            if li is None: continue
            for shape in cell.shapes(li).each():
                if shape.is_text() or not (shape.is_box() or shape.is_polygon() or shape.is_path()): fail('unsupported via cut shape')
                cut_region = pya.Region(shape.box if shape.is_box() else shape.polygon)
                endpoints = [[(name,i) for i,c in enumerate(comps[name]) if not (c & cut_region).is_empty()] for name in (lower,upper)]
                if any(len(x)!=1 for x in endpoints): fail('via cut must connect exactly one component on each layer')
                if cut_lef is not None:
                    if any(not (cut_region - comps[name][i]).is_empty() for name, i in (endpoints[0][0], endpoints[1][0])): fail('via cut must be fully enclosed by both conductors')
                    cut_shapes.append((cut_lef, cut_region, endpoints[0][0], endpoints[1][0]))
                a,b = root(endpoints[0][0]),root(endpoints[1][0]); parent[b] = a
        for rule in rules:
            name=rule['lef']
            for pair in rule['labels']:
                li=layer_index(pair)
                if li is None: continue
                for shape in cell.shapes(li).each():
                    if not shape.is_text(): continue
                    text=shape.text; point=text.trans.disp; probe=pya.Region(pya.Box(point.x,point.y,point.x+1,point.y+1))
                    found=[i for i,c in enumerate(comps[name]) if not (c & probe).is_empty()]
                    if len(found)!=1: fail('label must identify one physical conductor: '+text.string)
                    node=root((name,found[0]))
                    if node in owner and owner[node]!=text.string: fail('different nets share a cross-layer conductor')
                    owner[node]=text.string
        for name in names:
            cross_ownership[name] = {i:owner[root((name,i))] for i in range(len(comps[name])) if root((name,i)) in owner}
        for cut_lef, cut_region, lower_node, upper_node in cut_shapes:
            lower_root, upper_root = root(lower_node), root(upper_node)
            if lower_root != upper_root: fail('cut endpoints have inconsistent connectivity')
            cut_owner = owner.get(lower_root)
            if cut_owner in pins:
                port_regions[(cut_owner, cut_lef)] = port_regions.get((cut_owner, cut_lef), pya.Region()) + cut_region
            else:
                obs[cut_lef] = obs.get(cut_lef, pya.Region()) + cut_region
        for cut_lef in seen_cut_names:
            original = pya.Region()
            for name, region, _, _ in cut_shapes:
                if name == cut_lef: original += region
            selected = pya.Region()
            for (net, layer), region in port_regions.items():
                if layer != cut_lef: continue
                outside = region - pya.Region(box)
                if not outside.is_empty() and pins[net] not in ('POWER', 'GROUND'): fail('signal cut geometry extends outside cell boundary')
                selected += region
            blocked = obs.get(cut_lef, pya.Region())
            if not (blocked - pya.Region(box)).is_empty(): fail('obstruction cut geometry extends outside cell boundary')
            if not (selected & blocked).is_empty() or not (original - (selected + blocked)).is_empty() or not ((selected + blocked) - original).is_empty(): fail('PORT and OBS must exactly partition cut geometry')
    signal_components = {}; routing_regions = {}
    bounds_region = pya.Region(box)
    for rule in mapping['routing']:
        lef = ident(rule['lef']); li = layer_index(rule['drawing']); conductors = []
        if li is not None:
            for shape in cell.shapes(li).each():
                if shape.is_text(): continue
                if not (shape.is_box() or shape.is_polygon() or shape.is_path()): fail('unsupported routing shape')
                region = pya.Region(shape.polygon if not shape.is_box() else shape.box)
                conductors.append(region)
        all_region = pya.Region()
        for r in conductors: all_region += r
        if lef in routing_regions: fail('duplicate routing layer')
        routing_regions[lef] = all_region
        selected = pya.Region()
        components = [pya.Region(p) for p in all_region.each_merged()]
        ownership = {}
        for label_pair in rule['labels']:
            label_index = layer_index(label_pair)
            if label_index is None: continue
            for shape in cell.shapes(label_index).each():
                if not shape.is_text(): continue
                text = shape.text; name = text.string
                point = text.trans.disp
                probe = pya.Region(pya.Box(point.x, point.y, point.x+1, point.y+1))
                matching = [i for i, r in enumerate(components) if not (r & probe).is_empty()]
                if len(matching) != 1: fail('label must identify one physical conductor: ' + name)
                index = matching[0]
                if index in ownership and ownership[index] != name: fail('different nets share a conductor')
                ownership[index] = name
                if name not in pins: continue
                labels_by_net[name] += 1
        if cross_ownership:
            ownership = cross_ownership[lef]
        for index, component in enumerate(components):
            name = ownership.get(index)
            outside = component - bounds_region
            if not outside.is_empty():
                if name not in pins or pins[name] not in ('POWER', 'GROUND'):
                    fail('signal or obstruction geometry extends outside cell boundary')
                bb = outside.bbox()
                pg_overhangs.append({'net': name, 'layer': lef,
                                     'outsideBoundingBoxDbu': [bb.left, bb.bottom, bb.right, bb.top]})
            if name in pins:
                if (component & bounds_region).is_empty(): fail('pin geometry outside cell boundary')
                if window_data is not None and pins[name] not in ('POWER','GROUND'):
                    if lef == 'met1': signal_components.setdefault(name, []).append(component)
                else:
                    port_regions[(name, lef)] = port_regions.get((name, lef), pya.Region()) + component
                    selected += component
        obs[lef] = all_region - selected
    if window_data is not None:
        if 'met1' not in obs: fail('pin windows require met1 routing layer')
        chosen = pya.Region()
        for name in sorted(signals):
            boxes = window_data['signals'][name]
            if not isinstance(boxes, list) or not boxes: fail('each signal needs selected windows')
            for coords in boxes:
                if not isinstance(coords, list) or len(coords) != 4 or any(isinstance(v, bool) or not isinstance(v, int) for v in coords) or coords[0] >= coords[2] or coords[1] >= coords[3]: fail('invalid pin window rectangle')
                win = pya.Region(pya.Box(*coords))
                if not (win - bounds_region).is_empty() or sum((win - component).is_empty() for component in signal_components.get(name, [])) != 1: fail('pin window must lie on one connected conductor of its net')
                if not (win & chosen).is_empty(): fail('pin windows overlap')
                chosen += win
                port_regions[(name, 'met1')] = port_regions.get((name, 'met1'), pya.Region()) + win
        if not (chosen - obs['met1']).is_empty(): fail('pin windows conflict with selected power geometry')
        obs['met1'] -= chosen
    if window_data is not None or cross_ownership:
        for layer, original in routing_regions.items():
            ports = pya.Region()
            for (net, port_layer), region in port_regions.items():
                if port_layer == layer: ports += region
            if not (ports & obs[layer]).is_empty() or not (original - (ports + obs[layer])).is_empty() or not ((ports + obs[layer]) - original).is_empty(): fail('PORT and OBS must exactly partition routing metal')
    if any(count == 0 for count in labels_by_net.values()): fail('missing GDS label for external port')
    geometry_proofs = []
    def geometry(region, label):
        out = []; emitted = pya.Region()
        for poly in decompose_region(region):
            if composite is not None: poly = poly.transformed(pya.Trans(-box.left, -box.bottom))
            emitted.insert(poly)
            points = list(poly.each_point_hull())
            out.append('      POLYGON ' + ' '.join(num(Decimal(v)*dbu) for p in points for v in (p.x,p.y)) + ' ;')
        if composite is not None:
            inverse = emitted.transformed(pya.Trans(box.left, box.bottom))
            if not (region - inverse).is_empty() or not (inverse - region).is_empty():
                fail('composite LEF inverse transform does not preserve exact geometry')
            geometry_proofs.append({'geometry':label, 'sourceAreaDbu2':region.area(), 'inverseUnionExact':True})
        return out
    width = Decimal(box.width())*dbu; height = Decimal(box.height())*dbu
    result = ['VERSION 5.8 ;', 'BUSBITCHARS "[]" ;', 'DIVIDERCHAR "/" ;', '# AutoCellGen research site; not official SKY130 HD',
              'SITE '+site, '  CLASS CORE ;', '  SIZE '+num(Decimal(site_nm)/1000)+' BY '+num(Decimal(row_nm)/1000)+' ;', '  SYMMETRY Y ;', 'END '+site,
              'MACRO '+topname, '  CLASS CORE ;', '  ORIGIN 0 0 ;', '  SIZE '+num(width)+' BY '+num(height)+' ;', '  SITE '+site+' ;']
    for name in sorted(pins):
        direction = pins[name]; result += ['  PIN '+name, '    DIRECTION '+('INOUT' if direction in ('POWER','GROUND') else direction)+' ;', '    USE '+(direction if direction in ('POWER','GROUND') else 'SIGNAL')+' ;', '    PORT']
        for (net, layer), region in sorted(port_regions.items()):
            if net == name: result += ['      LAYER '+layer+' ;'] + geometry(region, 'PORT '+name+'/'+layer)
        result += ['    END', '  END '+name]
    if any(not region.is_empty() for region in obs.values()):
        result += ['  OBS']
        for layer, region in obs.items():
            if not region.is_empty(): result += ['    LAYER '+layer+' ;']+geometry(region, 'OBS '+layer)
        result += ['  END']
    result += ['END '+topname, 'END LIBRARY', '']
    lef = Path(req['lef']); evidence = Path(req['evidence'])
    if lef.exists() or evidence.exists() or lef == evidence: fail('output already exists or paths collide')
    if composite is not None and (sha(gds) != source_gds_sha or sha(composite_path) != composite_sha):
        fail('source GDS or declaration changed during composite export')
    lef.write_text('\n'.join(result))
    ev = {'schemaVersion':'acg.lef.evidence.v1', 'scope':mapping['scope'], 'requestSha256':sha(request_path), 'netlistSha256':sha(req['netlist']), 'subckt':subckt, 'pinDirections':pins, 'gdsSha256':sha(gds), 'manifestSha256':sha(manifest_path), 'layerMapSha256':sha(map_path), 'writerSha256':sha(Path(__file__)), 'lefSha256':sha(lef), 'topcell':topname, 'dbuUm':str(dbu), 'boundaryDbu':[box.left,box.bottom,box.right,box.top], 'site':site, 'siteWidthNm':site_nm, 'siteHeightNm':row_nm, 'rowCount':rows, 'pinLabelCounts':labels_by_net, 'pgOverhangs':pg_overhangs, 'pgOverhangPolicy':'preserve full labeled power/ground component; reject all other overhangs'}
    if composite is not None:
        ev['compositeBoundary'] = {'schemaVersion':'acg.lef.composite-boundary.v1', 'sha256':composite_sha,
            'sourceGdsSha256':source_gds_sha, 'sourceOriginDbu':[box.left,box.bottom], 'sizeDbu':[box.width(),box.height()],
            'provenance':composite['provenance'], 'parentBoundariesDbu':[[s.box.left,s.box.bottom,s.box.right,s.box.top] for s in shapes],
            'geometryProofs':geometry_proofs, 'scope':'declared composite abstraction frame only; source physical GDS and parent boundaries unchanged; no manufacturing or row qualification'}
    if cross_ownership:
        ev['crossLayerOwnership'] = {'schemaVersion':'acg.lef.cross-layer-ownership.v1', 'mapSha256':sha(map_path), 'scope':'actual mapped metal components joined through actual positive-overlap cut geometry; no access or row qualification'}
    if mapping['schemaVersion'] == 'acg.lef.layer-map.v3':
        ev['cutVisibility'] = {'schemaVersion':'acg.lef.cut-visibility.v1', 'cutShapes':len(cut_shapes), 'scope':'exact mapped cut geometry; PORT requires ownership through both fully enclosing metal endpoints, unknown cuts are OBS'}
    if window_data is not None:
        ev['pinWindows'] = {'sha256':sha(window_path), 'schemaVersion':'acg.lef.pin-windows.v1', 'counts':{n:len(window_data['signals'][n]) for n in sorted(signals)}, 'scope':'geometric subset of connected M1; no track, via, routing-access or row qualification'}
    evidence.write_text(json.dumps(ev, indent=2)+'\n')


if 'request' in globals():
    run(request)
