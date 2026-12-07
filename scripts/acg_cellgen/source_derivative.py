#!/usr/bin/env python3
"""Source-bound physical derivative producer (versioned generation source).

Scope: turn a qualified parent standard-cell GDS into explicitly declared research derivatives by
adding only the declared metal bridge and auditing two text labels. This is a *generation source*
producer, not a router, not a DRC/LVS/PEX/SPICE run and not a qualification.

This is the repo-resident, parameterised port of the previously executed evidence producer
`/home/duhaochen/AI-Core-Workshop/evidence/acg-research-tie-readiness-v1/build_derivatives.py`
(same algorithm, same audits, same output layout); the retained tie GDS/LEF were produced by it.

Output layout: `<output>/derived-layer-map.json`, `<output>/geometry-result.json` and per cell
`<output>/<cell>/{candidate.gds,candidate.lef,lef-evidence.json,manifest.json,request.json,
generation-evidence.json,generation-verification.json}`. `generation-evidence.json` (schema
`acg.source-derivative-generation.v1`) is the platform-facing source binding for the derived cell;
`generation-verification.json` (schema `acg.source-derivative-verification.v1`) is the generation
verification artifact carrying `hard_gate_pass` for exact parent+bridge geometry only. Both record
exactly the producer/request hashes and the audited geometry result.

CLI:  source_derivative.py --input request.json --output fresh-directory

Request schema `acg.source-derivative.v1`:
{
  "schemaVersion": "acg.source-derivative.v1",
  "mode": "parent-gate-bridge",
  "parent": {"gds": {path,sha256}, "source": {path,sha256}, "lef": {path,sha256}},
  "layerMapSource": {path,sha256},
  "derivedLayerMap": {"schemaVersion":"acg.lef.layer-map.v3","name":<str>,"scope":<str>},
  "frame": {"dbuUm":0.00025,"nominalSizeNm":[9390,2700],"siteWidthNm":30,"siteHeightNm":2700,"rowCount":1},
  "bridgeLayer": [68,20],
  "lefWriter": {path,sha256},
  "cells": [
    {"name":..,"output":..,"function":"0"|"1","gateSupply":..,
     "netlist": {path,sha256}, "bridgeBoxNm":[x0,y0,x1,y1]}]
}

The producer refuses to run if any referenced file hash differs, if a cell subckt/port shape is not
exactly the declared three ports, if any original polygon/property is lost, if the LEF gains the old
input pin or X symmetry, or if a fresh output directory already exists.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

import pya

REQUIRED_TOP = ['schemaVersion', 'mode', 'parent', 'layerMapSource', 'derivedLayerMap', 'frame',
                'bridgeLayer', 'lefWriter', 'cells']
FACTOR = 4  # 0.25 nm database unit -> nm coordinates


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
    require(isinstance(path, str) and path.startswith('/') and Path(path).is_absolute(), 'unsafe %s path' % label)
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
            'invalid source-derivative request key set')
    require(request['schemaVersion'] == 'acg.source-derivative.v1', 'unsupported source-derivative schema')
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
    writer_ref = request['lefWriter']
    writer_path = frozen(writer_ref, 'LEF writer')
    frame = request['frame']
    require(isinstance(frame, dict) and set(frame) == {'dbuUm', 'nominalSizeNm', 'siteWidthNm',
                                                       'siteHeightNm', 'rowCount'},
            'invalid frame')
    require(frame['dbuUm'] == 0.00025, 'parent database unit must be 0.25 nm')
    require(frame['siteWidthNm'] == 30 and frame['siteHeightNm'] == 2700 and frame['rowCount'] == 1,
            'only the 30 x 2700 nm single-row research site is supported')
    bridge_layer = request['bridgeLayer']
    require(bridge_layer == [68, 20], 'only M1 (68/20) bridge layer is supported')
    derived_map_spec = request['derivedLayerMap']
    require(isinstance(derived_map_spec, dict) and set(derived_map_spec) == {'schemaVersion', 'name', 'scope'},
            'invalid derived layer map spec')
    require(derived_map_spec['schemaVersion'] == 'acg.lef.layer-map.v3', 'invalid derived layer map schema')

    spec = importlib.util.spec_from_file_location('lef_writer_pinned', writer_path)
    writer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(writer)

    parent = pya.Layout()
    parent.read(parent_gds)
    require(len(parent.top_cells()) == 1, 'parent must have exactly one top cell')
    parent_cell = parent.top_cells()[0]
    require(parent_cell.child_instances() == 0, 'parent must be flat')
    require(not list(parent_cell.properties()), 'parent top cell must have no properties')
    require(parent.dbu == frame['dbuUm'], 'parent database unit differs')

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
    out.mkdir(parents=True)
    mapfile = out / 'derived-layer-map.json'
    dump(mapfile, mapping)

    parent_m1 = region(parent, parent_cell, (68, 20))
    points = {'A': [515, 900], 'VSS': [515, 500], 'VDD': [515, 2200], 'Y': [1515, 1800]}
    original = {key: containing(parent_m1, value) for key, value in points.items()}
    for first in original:
        for second in original:
            if first != second:
                require((original[first] & original[second]).is_empty(),
                        'parent probe conductors overlap: %s / %s' % (first, second))

    cells = request['cells']
    require(isinstance(cells, list) and len(cells) == 2, 'exactly two derived cells are required')
    require({c['output'] for c in cells} == {'HI', 'LO'}, 'derived cells must cover HI and LO outputs')
    results = []
    for cell in cells:
        require(isinstance(cell, dict) and set(cell) == {'name', 'output', 'function', 'gateSupply',
                                                         'netlist', 'bridgeBoxNm'}, 'invalid derived cell')
        name = cell['name']
        require(isinstance(name, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', name) is not None,
                'invalid derived master name')
        output, supply = cell['output'], cell['gateSupply']
        require((output, supply) in (('HI', 'VSS'), ('LO', 'VDD')), 'unsupported output/gate supply pair')
        require(cell['function'] == ('1' if output == 'HI' else '0'), 'constant function differs from output')
        box_nm = cell['bridgeBoxNm']
        require(isinstance(box_nm, list) and len(box_nm) == 4 and all(isinstance(v, int) for v in box_nm),
                'invalid bridge box')
        require(box_nm[0] < box_nm[2] and box_nm[1] < box_nm[3], 'invalid bridge box extent')
        require(box_nm[2] <= frame['nominalSizeNm'][0] and box_nm[3] <= frame['nominalSizeNm'][1],
                'bridge box outside the parent frame')
        netlist = frozen(cell['netlist'], 'derived netlist')
        subckt, ports = netlist_header(netlist)
        require(subckt == name, 'derived netlist subckt differs from master')
        require(len(ports) == 3 and set(ports) == {output, 'VDD', 'VSS'}, 'derived netlist ports differ')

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
        joined = containing(new_m1, points['A'])
        require((original[supply] - joined).is_empty(), 'bridge does not join the intended supply conductor')
        require((original['A'] - joined).is_empty(), 'bridge does not join the original A conductor')
        require((joined & original['Y']).is_empty(), 'bridge touches the output conductor')
        require((joined & original['VDD' if supply == 'VSS' else 'VSS']).is_empty(),
                'bridge touches the opposite supply conductor')
        gds = cell_dir / 'candidate.gds'
        before_write = records(layout, target)
        layout.write(str(gds))
        loaded = pya.Layout()
        loaded.read(str(gds))
        require(records(loaded, loaded.top_cells()[0]) == before_write, 'serialization changed records')
        record_digest = records_digest(loaded, loaded.top_cells()[0])
        for li in parent.layer_indexes():
            info = parent.get_info(li)
            pair = (info.layer, info.datatype)
            require((region(loaded, loaded.top_cells()[0], pair) ^ region(layout, target, pair)).is_empty(),
                    'serialization changed layer %r' % (pair,))
        manifest = cell_dir / 'manifest.json'
        dump(manifest, {'schema_version': 1, 'mode': 'routed', 'technology': 'sky130', 'topcell': name,
                        'terminals': [{'expected_net': n} for n in [output, 'VDD', 'VSS']],
                        'provenance': {'producer': 'explicit source-bound physical derivative',
                                       'producerSchema': 'acg.source-derivative.v1',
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
        require('\n  PIN A\n' not in lef_text and 'SYMMETRY X' not in lef_text,
                'derived LEF must not expose the parent input pin or X symmetry')
        require('SIZE 9.39 BY 2.7' in lef_text, 'derived LEF size differs from the parent frame')
        require('\n  PIN ' + output + '\n' in lef_text and '\n  PIN ' + supply + '\n' in lef_text,
                'derived LEF lacks the output or supply pin')
        gds_ref = {'path': str(gds), 'sha256': sha(gds)}
        lef_ref = {'path': str(lef), 'sha256': sha(lef)}
        evidence_ref = {'path': str(evidence), 'sha256': sha(evidence)}
        manifest_ref = {'path': str(manifest), 'sha256': sha(manifest)}
        layer_map_ref = {'path': str(mapfile), 'sha256': sha(mapfile)}
        generation_evidence = {
            'schemaVersion': 'acg.source-derivative-generation.v1',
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
            'derivedLayerMap': dict(layer_map_ref),
            'audits': {'exactParentPlusBridge': True, 'intendedAAndSupplyM1Joined': True,
                       'outputAndOppositeSupplyDisjoint': True, 'serializedRecordParity': True},
            'nativeGeneration': False,
            'nativePvRun': False,
            'nativeSimulationRun': False,
        }
        generation_evidence_path = cell_dir / 'generation-evidence.json'
        dump(generation_evidence_path, generation_evidence)
        generation_verification = {
            'schemaVersion': 'acg.source-derivative-verification.v1',
            'hard_gate_pass': True,
            'mode': 'source-derivative',
            'master': name,
            'gdsRecordSha256': record_digest,
            'producer': {'sha256': producer_sha},
            'request': {'sha256': request_sha},
            'audits': {'exactParentPlusBridge': True, 'intendedAAndSupplyM1Joined': True,
                       'outputAndOppositeSupplyDisjoint': True, 'serializedRecordParity': True},
            'nativeGeneration': False,
            'nativePvRun': False,
            'nativeSimulationRun': False,
            'scope': 'Declared source-bound layout derivative verified for exact parent+bridge geometry only; no MR synthesis, PV, PEX or SPICE.',
        }
        generation_verification_path = cell_dir / 'generation-verification.json'
        dump(generation_verification_path, generation_verification)
        results.append({'name': name, 'function': cell['function'], 'output': output,
                        'gateSupply': supply,
                        'gds': gds_ref, 'lef': lef_ref, 'lefEvidence': evidence_ref,
                        'manifest': manifest_ref,
                        'netlist': {'path': netlist, 'sha256': sha(netlist)},
                        'bridgeNm': box_nm, 'textReplacements': text_audit, 'layerDeltas': deltas,
                        'exactParentPlusBridge': True, 'intendedAAndSupplyM1Joined': True,
                        'outputAndOppositeSupplyDisjoint': True, 'serializedRecordParity': True,
                        'gdsRecordSha256': record_digest, 'sourceMos': 2,
                        'generationEvidence': {'path': str(generation_evidence_path),
                                               'sha256': sha(generation_evidence_path)},
                        'generationVerification': {'path': str(generation_verification_path),
                                                   'sha256': sha(generation_verification_path)}})

    receipt = {'schemaVersion': 'acg.source-derivative-result.v1',
               'mode': request['mode'],
               'status': 'GEOMETRY_PASS',
               'cells': results,
               'parent': {'gds': request['parent']['gds'], 'source': request['parent']['source'],
                          'lef': request['parent']['lef']},
               'layerMapSource': request['layerMapSource'],
               'derivedLayerMap': {'path': str(mapfile), 'sha256': sha(mapfile)},
               'producer': {'path': str(Path(__file__).resolve()), 'sha256': sha(str(Path(__file__).resolve())),
                            'schemaVersion': 'acg.source-derivative.v1'},
               'lefWriter': writer_ref,
               'nativeGeneration': False,
               'nativePvRun': False,
               'nativeSimulationRun': False,
               'scope': 'Exact source-bound geometry derivative only; no PV, PEX, SPICE, row/PDN, '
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
