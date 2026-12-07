#!/usr/bin/env python3
"""7T (2100 nm row) source-bound physical derivative producer.

Scope: turn the real, retained 7T research inverter GDS
(`/home/duhaochen/AI-Core-Workshop/evidence/acg-stepped-well-7t-lef-v1/`) into the declared
constant derivatives TIEHI (inverter input tied to VSS, output HI) and TIELO (input tied to VDD,
output LO) by adding only one declared M1 bridge per cell and relabelling the parent A/Y text
labels. This is a *generation source* producer: it is not a router and does not run DRC, LVS, PEX
or SPICE.

The producer is a 7T-specialised sibling of `source_derivative.py` (which is pinned to the 9T
30 x 2700 nm frame). It keeps the same hard audit philosophy (exact parent + declared bridge
geometry, exact shape/property record parity across GDS serialisation) and adds the 7T frame
checks that the 9T producer hard-codes away:

* frame must be the retained 7T research site: 0.25 nm DBU, 30 nm site width, 2100 nm site
  height, exactly one row, nominal 6780 x 2100 nm;
* the parent GDS boundary layer (from the layer map) must be exactly the nominal frame;
* the parent source netlist must be exactly `sky130_inverter A Y VDD VSS`;
* the parent LEF must declare the retained `acg_sky130_research_w30_h2100` site and the
  `6.78 x 2.1` macro, and expose A/Y/VDD/VSS pins;
* every cell declares its own four M1 probe points (A/Y/VDD/VSS) inside real parent conductors;
  the bridge must join the A conductor to the requested supply conductor, and must not touch the
  output or the opposite supply conductor.

Request schema `acg.seven-t-derivative.v1`:
{
  "schemaVersion": "acg.seven-t-derivative.v1",
  "mode": "parent-gate-bridge",
  "parent": {"gds": {path,sha256}, "source": {path,sha256}, "lef": {path,sha256}},
  "layerMapSource": {path,sha256},
  "derivedLayerMap": {"schemaVersion":"acg.lef.layer-map.v3","name":str,"scope":str},
  "frame": {"dbuUm":0.00025,"nominalSizeNm":[6780,2100],"siteWidthNm":30,
            "siteHeightNm":2100,"rowCount":1},
  "bridgeLayer": [68,20],
  "lefWriter": {path,sha256},
  "cells": [
    {"name":..,"output":"HI"|"LO","function":"1"|"0","gateSupply":"VSS"|"VDD",
     "netlist": {path,sha256}, "bridgeBoxNm":[x0,y0,x1,y1],
     "probePointsNm": {"A":[x,y],"Y":[x,y],"VDD":[x,y],"VSS":[x,y]}}
  ]
}

CLI: seven_t_derive.py --input request.json --output fresh-directory
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import time
from decimal import Decimal
from pathlib import Path

import pya

REQUIRED_TOP = ['schemaVersion', 'mode', 'parent', 'layerMapSource', 'derivedLayerMap', 'frame',
                'bridgeLayer', 'lefWriter', 'cells']
FACTOR = 4  # 0.25 nm database unit -> nm coordinates
FRAME_DBU_UM = 0.00025
FRAME_NOMINAL_NM = [6780, 2100]
FRAME_SITE_WIDTH_NM = 30
FRAME_SITE_HEIGHT_NM = 2100
FRAME_ROWS = 1
PARENT_SITE = 'acg_sky130_research_w30_h2100'
PARENT_MACRO_SIZE = '6.78 BY 2.1'
PARENT_SUBCKT = 'sky130_inverter'
PARENT_PORTS = ['A', 'Y', 'VDD', 'VSS']
PROBE_KEYS = {'A', 'Y', 'VDD', 'VSS'}


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def frozen(ref, label):
    require(isinstance(ref, dict) and set(ref) == {'path', 'sha256'}, 'invalid %s reference' % label)
    path = ref['path']
    require(isinstance(path, str) and path.startswith('/') and Path(path).is_absolute(),
            'unsafe %s path' % label)
    require(Path(path).exists() and Path(path).is_file(), 'missing %s file' % label)
    require(re.fullmatch(r'[a-f0-9]{64}', str(ref['sha256'])) is not None, 'invalid %s hash' % label)
    require(sha(path) == ref['sha256'], '%s hash differs' % label)
    return path


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def region(layout, cell, pair):
    li = layout.find_layer(*pair)
    if li is None:
        return pya.Region()
    result = pya.Region()
    for shape in cell.shapes(li).each():
        if shape.is_text():
            continue
        if not (shape.is_box() or shape.is_polygon() or shape.is_path()):
            raise ValueError('unsupported physical shape')
        result.insert(shape.box if shape.is_box() else shape.polygon)
    return result.merged()


def records(layout, cell):
    return sorted([layout.get_info(li).layer, layout.get_info(li).datatype, s.to_s(),
                   sorted((repr(k), repr(v)) for k, v in s.properties().items())]
                  for li in layout.layer_indexes() for s in cell.shapes(li).each())


def records_digest(layout, cell):
    """Canonical geometry digest: GDSII timestamps make raw bytes non-deterministic."""
    payload = json.dumps(records(layout, cell), separators=(',', ':')).encode()
    return hashlib.sha256(payload).hexdigest()


def containing(reg, point):
    require(isinstance(point, list) and len(point) == 2 and all(type(v) is int for v in point),
            'invalid probe point')
    probe = pya.Region(pya.Box(point[0] * FACTOR, point[1] * FACTOR,
                               point[0] * FACTOR + 1, point[1] * FACTOR + 1))
    found = [pya.Region(p) for p in reg.each_merged() if not (pya.Region(p) & probe).is_empty()]
    require(len(found) == 1, 'ambiguous or missing conductor at probe point %r' % (point,))
    return found[0]


def netlist_header(path):
    """Exact subckt name and ordered external ports of a SPICE netlist (first .subckt only)."""
    names = []
    ports = []
    for line in Path(path).read_text().splitlines():
        m = re.match(r'\s*\.subckt\s+(\S+)\s+(.*)$', line, re.IGNORECASE)
        if m:
            names.append(m.group(1))
            ports = m.group(2).split()
    require(len(names) == 1, 'netlist must contain exactly one .subckt')
    return names[0], ports


def text_labels(layout, cell):
    counts = {}
    for li in layout.layer_indexes():
        for shape in cell.shapes(li).each():
            if shape.is_text():
                counts[shape.text.string] = counts.get(shape.text.string, 0) + 1
    return counts


def check_parent_gds(layout, mapping):
    require(len(layout.top_cells()) == 1, 'parent must have exactly one top cell')
    parent_cell = layout.top_cells()[0]
    require(parent_cell.child_instances() == 0, 'parent must be flat')
    require(not list(parent_cell.properties()), 'parent top cell must have no properties')
    require(layout.dbu == FRAME_DBU_UM, 'parent database unit differs')
    boundary_layer = mapping['boundary']
    idx = layout.find_layer(int(boundary_layer[0]), int(boundary_layer[1]))
    require(idx is not None, 'parent boundary layer missing')
    boxes = [s.box for s in parent_cell.shapes(idx).each() if s.is_box()]
    require(len(boxes) == 1, 'parent boundary must be exactly one rectangle')
    expected = pya.Box(0, 0, int(FRAME_NOMINAL_NM[0] / 0.25), int(FRAME_NOMINAL_NM[1] / 0.25))
    require(boxes[0] == expected,
            'parent boundary differs from the 7T nominal frame: %r' % (boxes[0].to_s(),))
    labels = text_labels(layout, parent_cell)
    for pin in PARENT_PORTS:
        require(labels.get(pin, 0) >= 1, 'parent GDS lacks the %s text label' % pin)
    return parent_cell, {'boundaryDbu': [expected.left, expected.bottom, expected.right, expected.top],
                         'textLabelCounts': labels}


def check_parent_source(path):
    name, ports = netlist_header(path)
    require(name == PARENT_SUBCKT, 'parent netlist subckt differs: %s' % name)
    require(ports == PARENT_PORTS, 'parent netlist ports differ: %r' % (ports,))
    return {'subckt': name, 'ports': ports}


def check_parent_lef(path):
    text = Path(path).read_text()
    require('SITE ' + PARENT_SITE in text, 'parent LEF lacks the retained h2100 research site')
    require('SIZE ' + PARENT_MACRO_SIZE in text, 'parent LEF macro size differs from 6.78 x 2.1')
    for pin in PARENT_PORTS:
        require('\n  PIN ' + pin + '\n' in text, 'parent LEF lacks PIN %s' % pin)
    require('\n  PIN A\n' in text and '\n  PIN Y\n' in text, 'parent LEF signal pins differ')
    return {'site': PARENT_SITE, 'macroSizeUm': PARENT_MACRO_SIZE}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default=os.environ.get('ACG_DERIVATIVE_INPUT'))
    parser.add_argument('--output', default=os.environ.get('ACG_DERIVATIVE_OUTPUT'))
    args = parser.parse_args()
    require(args.input and args.output, 'input and output paths are required')
    started = time.monotonic()

    request_path = Path(args.input)
    require(Path(args.output).is_absolute(), 'output must be absolute')
    out = Path(args.output)
    require(not out.exists(), 'fresh output directory required')
    request = json.loads(request_path.read_text())
    require(isinstance(request, dict) and sorted(request) == sorted(REQUIRED_TOP),
            'invalid 7T source-derivative request key set')
    require(request['schemaVersion'] == 'acg.seven-t-derivative.v1',
            'unsupported 7T source-derivative schema')
    require(request['mode'] == 'parent-gate-bridge', 'unsupported source-derivative mode')
    # Deterministic platform-facing source binding: the producer and the frozen request it ran.
    producer_path = str(Path(__file__).resolve())
    producer_sha = sha(producer_path)
    request_file = str(request_path.resolve())
    request_sha = sha(request_file)
    parent_ref = request['parent']
    require(isinstance(parent_ref, dict) and set(parent_ref) == {'gds', 'source', 'lef'},
            'invalid parent reference set')
    parent_gds = frozen(parent_ref['gds'], 'parent GDS')
    parent_source = frozen(parent_ref['source'], 'parent source')
    parent_lef = frozen(parent_ref['lef'], 'parent LEF')
    layer_map_source = frozen(request['layerMapSource'], 'layer map source')
    writer_path = frozen(request['lefWriter'], 'LEF writer')
    frame = request['frame']
    require(isinstance(frame, dict) and set(frame) == {'dbuUm', 'nominalSizeNm', 'siteWidthNm',
                                                       'siteHeightNm', 'rowCount'},
            'invalid frame')
    require(frame['dbuUm'] == FRAME_DBU_UM, 'parent database unit must be 0.25 nm')
    require(frame['siteWidthNm'] == FRAME_SITE_WIDTH_NM, '7T research site width must be 30 nm')
    require(frame['siteHeightNm'] == FRAME_SITE_HEIGHT_NM, '7T research site height must be 2100 nm')
    require(frame['rowCount'] == FRAME_ROWS, '7T research cell must be exactly one row')
    require(frame['nominalSizeNm'] == FRAME_NOMINAL_NM, '7T nominal cell frame must be 6780 x 2100 nm')
    bridge_layer = request['bridgeLayer']
    require(bridge_layer == [68, 20], 'only M1 (68/20) bridge layer is supported')
    derived_map_spec = request['derivedLayerMap']
    require(isinstance(derived_map_spec, dict) and
            set(derived_map_spec) == {'schemaVersion', 'name', 'scope'}, 'invalid derived layer map spec')
    require(derived_map_spec['schemaVersion'] == 'acg.lef.layer-map.v3', 'invalid derived layer map schema')

    parent_lef_facts = check_parent_lef(parent_lef)
    parent_source_facts = check_parent_source(parent_source)

    spec = importlib.util.spec_from_file_location('lef_writer_pinned', writer_path)
    writer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(writer)

    mapping = json.loads(Path(layer_map_source).read_text())
    mapping['schemaVersion'] = derived_map_spec['schemaVersion']
    mapping['name'] = derived_map_spec['name']
    mapping['scope'] = derived_map_spec['scope']
    require(isinstance(mapping.get('connectivity'), list) and mapping['connectivity'],
            'layer map connectivity is required')
    for rule in mapping['connectivity']:
        require(isinstance(rule, dict) and {'lower', 'upper', 'cut'} <= set(rule), 'invalid layer map rule')
        require(rule['cut'] in ([68, 44], [69, 44]), 'unsupported cut layer in layer map')
        rule['lef'] = 'via' if rule['cut'] == [68, 44] else 'via2'

    parent = pya.Layout()
    parent.read(parent_gds)
    parent_cell, parent_gds_facts = check_parent_gds(parent, mapping)
    out.mkdir(parents=True)
    mapfile = out / 'derived-layer-map.json'
    dump(mapfile, mapping)

    parent_m1 = region(parent, parent_cell, (68, 20))

    cells = request['cells']
    require(isinstance(cells, list) and len(cells) == 2, 'exactly two derived cells are required')
    require({c['output'] for c in cells} == {'HI', 'LO'}, 'derived cells must cover HI and LO outputs')
    require(len({c['name'] for c in cells}) == 2, 'derived cell masters must be unique')
    results = []
    for cell in cells:
        require(isinstance(cell, dict) and set(cell) == {'name', 'output', 'function', 'gateSupply',
                                                         'netlist', 'bridgeBoxNm', 'probePointsNm'},
                'invalid derived cell')
        name = cell['name']
        require(isinstance(name, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', name) is not None,
                'invalid derived master name')
        output, supply = cell['output'], cell['gateSupply']
        require((output, supply) in (('HI', 'VSS'), ('LO', 'VDD')), 'unsupported output/gate supply pair')
        require(cell['function'] == ('1' if output == 'HI' else '0'),
                'constant function differs from output')
        box_nm = cell['bridgeBoxNm']
        require(isinstance(box_nm, list) and len(box_nm) == 4 and all(type(v) is int for v in box_nm),
                'invalid bridge box')
        require(box_nm[0] < box_nm[2] and box_nm[1] < box_nm[3], 'invalid bridge box extent')
        require(box_nm[2] <= frame['nominalSizeNm'][0] and box_nm[3] <= frame['nominalSizeNm'][1],
                'bridge box outside the parent frame')
        probes = cell['probePointsNm']
        require(isinstance(probes, dict) and set(probes) == PROBE_KEYS, 'invalid probe point set')
        netlist = frozen(cell['netlist'], 'derived netlist')
        subckt, ports = netlist_header(netlist)
        require(subckt == name, 'derived netlist subckt differs from master')
        require(len(ports) == 3 and set(ports) == {output, 'VDD', 'VSS'}, 'derived netlist ports differ')

        original = {key: containing(parent_m1, probes[key]) for key in PROBE_KEYS}
        for first in original:
            for second in original:
                if first != second:
                    require((original[first] & original[second]).is_empty(),
                            'parent probe conductors overlap: %s / %s' % (first, second))

        cell_dir = out / name
        cell_dir.mkdir()
        layout = pya.Layout()
        layout.read(parent_gds)
        target = layout.top_cells()[0]
        target.name = name
        text_audit = []
        for li in layout.layer_indexes():
            info = layout.get_info(li)
            for shape in target.shapes(li).each():
                if shape.is_text():
                    text = shape.text
                    old = text.string
                    new = supply if old == 'A' else output if old == 'Y' else old
                    if old != new:
                        before = shape.to_s()
                        text.string = new
                        shape.text = text
                        text_audit.append({'layer': [info.layer, info.datatype], 'old': old, 'new': new,
                                           'before': before, 'after': shape.to_s(),
                                           'properties': sorted((repr(k), repr(v))
                                                                for k, v in shape.properties().items())})
        bridge = pya.Region(pya.Box(*(v * FACTOR for v in box_nm)))
        inserted = target.shapes(layout.layer(*bridge_layer)).insert(
            pya.Box(*(v * FACTOR for v in box_nm)))
        require({'A', 'Y'} == {row['old'] for row in text_audit},
                'expected exactly the A and Y parent labels to be relabelled')
        # Every original shape/property must survive, with only the audited text values changed.
        expected = records(parent, parent_cell)
        for row in expected:
            if 'text' in row[2]:
                for edit in text_audit:
                    if row[:2] == edit['layer'] and row[2] == edit['before']:
                        row[2] = edit['after']
                        break
        expected.append([bridge_layer[0], bridge_layer[1], inserted.to_s(), []])
        if sorted(expected) != records(layout, target):
            from collections import Counter
            missing = list((Counter(json.dumps(v) for v in expected)
                            - Counter(json.dumps(v) for v in records(layout, target))).elements())[:3]
            extra = list((Counter(json.dumps(v) for v in records(layout, target))
                          - Counter(json.dumps(v) for v in expected)).elements())[:3]
            raise ValueError('record mismatch ' + json.dumps({'missing': missing, 'extra': extra}))
        deltas = []
        for li in parent.layer_indexes():
            info = parent.get_info(li)
            pair = (info.layer, info.datatype)
            before = region(parent, parent_cell, pair)
            after = region(layout, target, pair)
            expected_region = (before + bridge).merged() if pair == tuple(bridge_layer) else before
            xor = after ^ expected_region
            require(xor.is_empty(), 'unexpected layer delta %r' % (pair,))
            require((before - after).is_empty(), 'original conductor removed %r' % (pair,))
            deltas.append({'layer': list(pair), 'unexpectedXorAreaDbu2': xor.area(),
                           'addedAreaDbu2': (after - before).area()})
        new_m1 = region(layout, target, tuple(bridge_layer))
        joined = containing(new_m1, probes['A'])
        require((original[supply] - joined).is_empty(),
                'bridge does not join the intended supply conductor')
        require((original['A'] - joined).is_empty(), 'bridge does not join the original A conductor')
        require((joined & original['Y']).is_empty(), 'bridge touches the output conductor')
        require((joined & original['VDD' if supply == 'VSS' else 'VSS']).is_empty(),
                'bridge touches the opposite supply conductor')
        gds = cell_dir / 'candidate.gds'
        before_write = records(layout, target)
        layout.write(str(gds))
        loaded = pya.Layout()
        loaded.read(str(gds))
        require(records(loaded, loaded.top_cells()[0]) == before_write,
                'serialization changed records')
        record_digest = records_digest(loaded, loaded.top_cells()[0])
        for li in parent.layer_indexes():
            info = parent.get_info(li)
            pair = (info.layer, info.datatype)
            require((region(loaded, loaded.top_cells()[0], pair) ^ region(layout, target, pair)).is_empty(),
                    'serialization changed layer %r' % (pair,))
        manifest = cell_dir / 'manifest.json'
        dump(manifest, {'schema_version': 1, 'mode': 'routed', 'technology': 'sky130', 'topcell': name,
                        'terminals': [{'expected_net': n} for n in [output, 'VDD', 'VSS']],
                        'provenance': {'producer': 'explicit 7T source-bound physical derivative',
                                       'producerSchema': 'acg.seven-t-derivative.v1',
                                       'nativeGeneration': False,
                                       'parentGdsSha256': sha(parent_gds),
                                       'bridgeNm': box_nm}})
        lef = cell_dir / 'candidate.lef'
        evidence = cell_dir / 'lef-evidence.json'
        dump(cell_dir / 'request.json', {
            'gds': str(gds), 'manifest': str(manifest), 'netlist': netlist, 'subckt': name,
            'layerMap': str(mapfile), 'lef': str(lef), 'evidence': str(evidence),
            'siteWidthNm': frame['siteWidthNm'], 'siteHeightNm': frame['siteHeightNm'],
            'rowCount': frame['rowCount'],
            'pins': {output: 'OUTPUT', 'VDD': 'POWER', 'VSS': 'GROUND'}})
        writer.run(str(cell_dir / 'request.json'))
        lef_text = lef.read_text()
        site_nm = frame['siteHeightNm']
        size_text = 'SIZE %s BY %s' % (Decimal(frame['nominalSizeNm'][0]) / 1000,
                                       Decimal(frame['nominalSizeNm'][1]) / 1000)
        require('\n  PIN A\n' not in lef_text and 'SYMMETRY X' not in lef_text,
                'derived LEF must not expose the parent input pin or X symmetry')
        require(size_text in lef_text, 'derived LEF size differs from the parent frame')
        require('SITE acg_sky130_research_w%d_h%d' % (frame['siteWidthNm'], site_nm) in lef_text,
                'derived LEF site differs from the 7T research site')
        require('\n  PIN ' + output + '\n' in lef_text and '\n  PIN ' + supply + '\n' in lef_text,
                'derived LEF lacks the output or supply pin')
        gds_ref = {'path': str(gds), 'sha256': sha(gds)}
        lef_ref = {'path': str(lef), 'sha256': sha(lef)}
        evidence_ref = {'path': str(evidence), 'sha256': sha(evidence)}
        manifest_ref = {'path': str(manifest), 'sha256': sha(manifest)}
        layer_map_ref = {'path': str(mapfile), 'sha256': sha(mapfile)}
        generation_evidence = {
            'schemaVersion': 'acg.seven-t-derivative-generation.v1',
            'master': name,
            'function': cell['function'],
            'gds': dict(gds_ref),
            'gdsRecordSha256': record_digest,
            'lef': dict(lef_ref),
            'lefEvidence': dict(evidence_ref),
            'producer': {'path': producer_path, 'sha256': producer_sha},
            'request': {'path': request_file, 'sha256': request_sha},
            'parent': {'gdsSha256': parent_ref['gds']['sha256'],
                       'sourceSha256': parent_ref['source']['sha256'],
                       'lefSha256': parent_ref['lef']['sha256']},
            'parentFacts': {'gds': parent_gds_facts, 'source': parent_source_facts,
                            'lef': parent_lef_facts, 'frame': frame},
            'derivedLayerMap': dict(layer_map_ref),
            'audits': {'exactParentPlusBridge': True, 'intendedAAndSupplyM1Joined': True,
                       'outputAndOppositeSupplyDisjoint': True, 'serializedRecordParity': True,
                       'parentFrameBoundaryExact': True},
            'nativeGeneration': False,
            'nativePvRun': False,
            'nativeSimulationRun': False,
        }
        generation_evidence_path = cell_dir / 'generation-evidence.json'
        dump(generation_evidence_path, generation_evidence)
        generation_verification = {
            'schemaVersion': 'acg.seven-t-derivative-verification.v1',
            'hard_gate_pass': True,
            'mode': 'seven-t-source-derivative',
            'master': name,
            'gdsRecordSha256': record_digest,
            'producer': {'sha256': producer_sha},
            'request': {'sha256': request_sha},
            'audits': {'exactParentPlusBridge': True, 'intendedAAndSupplyM1Joined': True,
                       'outputAndOppositeSupplyDisjoint': True, 'serializedRecordParity': True,
                       'parentFrameBoundaryExact': True},
            'nativeGeneration': False,
            'nativePvRun': False,
            'nativeSimulationRun': False,
            'scope': 'Declared 7T source-bound layout derivative verified for exact parent+bridge '
                     'geometry only; no MR synthesis, PV, PEX or SPICE.',
        }
        generation_verification_path = cell_dir / 'generation-verification.json'
        dump(generation_verification_path, generation_verification)
        results.append({'name': name, 'function': cell['function'], 'output': output,
                        'gateSupply': supply,
                        'gds': gds_ref, 'lef': lef_ref, 'lefEvidence': evidence_ref,
                        'manifest': manifest_ref,
                        'netlist': {'path': netlist, 'sha256': sha(netlist)},
                        'bridgeNm': box_nm, 'probePointsNm': probes,
                        'textReplacements': text_audit, 'layerDeltas': deltas,
                        'exactParentPlusBridge': True, 'intendedAAndSupplyM1Joined': True,
                        'outputAndOppositeSupplyDisjoint': True, 'serializedRecordParity': True,
                        'parentFrameBoundaryExact': True,
                        'gdsRecordSha256': record_digest, 'sourceMos': 2,
                        'generationEvidence': {'path': str(generation_evidence_path),
                                               'sha256': sha(generation_evidence_path)},
                        'generationVerification': {'path': str(generation_verification_path),
                                                   'sha256': sha(generation_verification_path)}})

    receipt = {'schemaVersion': 'acg.seven-t-derivative-result.v1',
               'mode': request['mode'],
               'status': 'GEOMETRY_PASS',
               'frame': frame,
               'cells': results,
               'parent': {'gds': request['parent']['gds'], 'source': request['parent']['source'],
                          'lef': request['parent']['lef']},
               'layerMapSource': request['layerMapSource'],
               'derivedLayerMap': {'path': str(mapfile), 'sha256': sha(mapfile)},
               'producer': {'path': str(Path(__file__).resolve()),
                            'sha256': sha(str(Path(__file__).resolve())),
                            'schemaVersion': 'acg.seven-t-derivative.v1'},
               'lefWriter': request['lefWriter'],
               'nativeGeneration': False,
               'nativePvRun': False,
               'nativeSimulationRun': False,
               'scope': 'Exact 7T source-bound geometry derivative only; no PV, PEX, SPICE, row/PDN, '
                        'reliability or qualification claim',
               'wallSeconds': time.monotonic() - started}
    dump(out / 'geometry-result.json', receipt)
    print(json.dumps({'status': 'GEOMETRY_PASS', 'cells': [c['name'] for c in results],
                      'nativeGeneration': False}))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:  # noqa: BLE001 - CLI must fail closed with one line
        print(json.dumps({'status': 'FAILED', 'error': repr(error)}))
        sys.exit(1)
