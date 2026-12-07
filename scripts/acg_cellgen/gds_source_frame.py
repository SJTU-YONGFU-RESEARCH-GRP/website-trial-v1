"""Explicit diagnostic GDS source-frame translation; run with KLayout embedded Python.

klayout -b -r gds_source_frame.py -rd request=/absolute/request.json
See docs/acg-gds-source-frame.md. No production/default or qualification effect.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from decimal import Decimal

import pya


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(s):
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def read_regular(path, limit):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise ValueError('absolute nonsymlink input required')
    resolved = path.resolve(strict=True)
    fd = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
            raise ValueError('input size or type outside supported bounds')
        data = bytearray()
        while len(data) < before.st_size:
            chunk = os.read(fd, min(1024*1024, before.st_size-len(data)))
            if not chunk:
                raise ValueError('input truncated during read')
            data.extend(chunk)
        if os.read(fd, 1) or identity(os.fstat(fd)) != identity(before):
            raise ValueError('input changed during read')
    finally:
        os.close(fd)
    data = bytes(data)
    return data, (str(resolved), identity(before))


def read_ref(ref, limit):
    if (not isinstance(ref, dict) or set(ref) != {'path', 'sha256'}
            or not isinstance(ref['path'], str)
            or not re.fullmatch('[0-9a-f]{64}', str(ref['sha256']))):
        raise ValueError('absolute regular-file path and SHA-256 required')
    data, frozen = read_regular(ref['path'], limit)
    if digest(data) != ref['sha256']:
        raise ValueError('input SHA-256 mismatch')
    return data, frozen


def revalidate(records):
    for ref, limit, frozen in records:
        _, current = read_ref(ref, limit)
        if current != frozen:
            raise ValueError('input identity changed during normalization')


def properties(obj):
    return sorted((repr(k), repr(v)) for k, v in obj.properties().items())


def signature(layout):
    """Include every shape, duplicate, layer, text, property and flat cell name."""
    cells = []
    for cell in layout.each_cell():
        layers = []
        for index in layout.layer_indexes():
            shapes = sorted((s.to_s(), properties(s)) for s in cell.shapes(index).each())
            if shapes:
                info = layout.get_info(index)
                layers.append((info.layer, info.datatype, shapes))
        cells.append((cell.name, properties(cell), sorted(layers)))
    return {'dbuUm': str(layout.dbu), 'properties': properties(layout),
            'cells': sorted(cells)}


def layer_regions(layout, cell, pairs):
    result = {}
    for name, pair in pairs.items():
        index = layout.find_layer(*pair)
        result[name] = pya.Region()
        if index is None:
            continue
        for shape in cell.shapes(index).each():
            if shape.is_text():
                continue
            if not (shape.is_box() or shape.is_polygon() or shape.is_path()):
                raise ValueError('unsupported mapped conductor shape')
            result[name] += pya.Region(shape.box if shape.is_box() else shape.polygon)
    return result


def lef_geometry(text, top, pins, pairs, dbu, size):
    """Accept the explicit polygon-only grammar emitted by the composite writer."""
    regions = {n: pya.Region() for n in pairs}
    ports = {}
    pin = layer = None
    in_macro = port = obs = False
    macros = 0
    macro_size = None
    for line in text.splitlines():
        words = line.strip().split()
        if not words or words[0].startswith('#'):
            continue
        if words[0] == 'MACRO':
            if len(words) != 2 or words[1] != top or in_macro:
                raise ValueError('LEF macro does not match source')
            macros += 1
            in_macro = True
        elif not in_macro:
            continue
        elif words[0] == 'SIZE':
            if macro_size is not None or len(words) != 5 or words[2] != 'BY' or words[-1] != ';':
                raise ValueError('invalid LEF macro size')
            macro_size = [Decimal(words[1]), Decimal(words[3])]
        elif words[0] == 'PIN':
            if len(words) != 2 or pin is not None or words[1] in ports:
                raise ValueError('duplicate or nested LEF pin')
            pin = words[1]
            ports[pin] = {}
        elif words == ['PORT']:
            if pin is None or port or obs:
                raise ValueError('invalid LEF PORT')
            port = True
        elif words == ['OBS']:
            if pin is not None or obs:
                raise ValueError('invalid LEF OBS')
            obs = True
        elif words[0] == 'LAYER':
            if not (port or obs) or len(words) != 3 or words[-1] != ';' or words[1] not in pairs:
                raise ValueError('unsupported LEF geometry layer')
            layer = words[1]
        elif words[0] == 'POLYGON':
            if not (port or obs) or layer is None or words[-1] != ';' or len(words) < 8 or len(words[1:-1]) % 2:
                raise ValueError('invalid LEF polygon')
            values = [Decimal(v)/dbu for v in words[1:-1]]
            if any(not v.is_finite() or v != v.to_integral_value() for v in values):
                raise ValueError('LEF polygon is not on exact source DBU')
            polygon = pya.Polygon([pya.Point(int(values[i]), int(values[i+1])) for i in range(0,len(values),2)])
            if polygon.area() <= 0:
                raise ValueError('empty LEF polygon')
            region = pya.Region(polygon)
            regions[layer] += region
            if port:
                ports[pin][layer] = ports[pin].get(layer, pya.Region()) + region
        elif words[0] in ('RECT', 'PATH', 'VIA'):
            raise ValueError('unsupported LEF geometry grammar')
        elif words[0] == 'END':
            if words == ['END']:
                port = obs = False
                layer = None
            elif len(words) == 2 and words[1] == pin:
                pin = None
            elif len(words) == 2 and words[1] == top:
                in_macro = False
    if macros != 1 or in_macro or pin is not None or set(ports) != set(pins) or macro_size != [Decimal(v)*dbu for v in size]:
        raise ValueError('LEF size or external ports differ from bound export')
    return regions, ports


def run(request_path):
    request_bytes, request_identity = read_regular(request_path, 2*1024*1024)
    req = json.loads(request_bytes)
    required = {'schemaVersion','diagnosticOnly','sourceGds','compositeBoundary','lef','lefEvidence','layerMap','outputGds','evidence'}
    if set(req) != required or req['schemaVersion'] != 'acg.gds.source-frame.request.v1' or req['diagnosticOnly'] is not True:
        raise ValueError('explicit diagnostic source-frame request required')
    records = [({'path':str(request_path),'sha256':digest(request_bytes)}, 2*1024*1024, request_identity)]
    def load(key, limit):
        data, frozen = read_ref(req[key], limit)
        records.append((req[key], limit, frozen))
        return data
    source = load('sourceGds', 64*1024*1024)
    boundary = json.loads(load('compositeBoundary', 2*1024*1024))
    lef = load('lef', 16*1024*1024).decode('utf-8')
    producer = json.loads(load('lefEvidence', 2*1024*1024))
    mapping = json.loads(load('layerMap', 2*1024*1024))
    origin, size = boundary.get('sourceOriginDbu'), boundary.get('sizeDbu')
    if (boundary.get('schemaVersion') != 'acg.lef.composite-boundary.v1'
            or boundary.get('sourceGdsSha256') != req['sourceGds']['sha256']
            or not isinstance(origin,list) or len(origin)!=2 or any(type(v) is not int for v in origin)
            or not isinstance(size,list) or len(size)!=2 or any(type(v) is not int or v<=0 for v in size)
            or not isinstance(boundary.get('provenance'),str) or not boundary['provenance'].strip()):
        raise ValueError('invalid or unbound composite declaration')
    top, dbu = boundary.get('topcell'), Decimal(boundary['dbuUm'])
    if not isinstance(top,str) or not re.fullmatch('[A-Za-z_][A-Za-z0-9_$]*',top) or not dbu.is_finite() or dbu<=0:
        raise ValueError('invalid source top or DBU')
    evidence_boundary = producer.get('compositeBoundary', {})
    if (producer.get('schemaVersion') != 'acg.lef.evidence.v1'
            or producer.get('gdsSha256') != req['sourceGds']['sha256']
            or producer.get('lefSha256') != req['lef']['sha256']
            or producer.get('layerMapSha256') != req['layerMap']['sha256']
            or producer.get('topcell') != top or producer.get('dbuUm') != str(dbu)
            or producer.get('boundaryDbu') != [origin[0],origin[1],origin[0]+size[0],origin[1]+size[1]]
            or evidence_boundary.get('schemaVersion') != 'acg.lef.composite-boundary.v1'
            or evidence_boundary.get('sha256') != req['compositeBoundary']['sha256']
            or evidence_boundary.get('sourceGdsSha256') != req['sourceGds']['sha256']
            or evidence_boundary.get('sourceOriginDbu') != origin or evidence_boundary.get('sizeDbu') != size):
        raise ValueError('LEF evidence does not bind exact source frame and artifacts')
    if mapping.get('schemaVersion') != 'acg.lef.layer-map.v3' or mapping.get('technology') != 'sky130' or mapping.get('boundaryPolicy') != 'external-composite-v1':
        raise ValueError('explicit composite CUT map required')
    pairs = {}
    for rule in mapping['routing'] + mapping['connectivity']:
        name = rule['lef']
        pair = rule.get('drawing', rule.get('cut'))
        if name in pairs or not isinstance(pair,list) or len(pair)!=2 or any(type(v) is not int or v<0 for v in pair):
            raise ValueError('invalid or duplicate mapped layer')
        pairs[name] = pair
    if len({tuple(p) for p in pairs.values()}) != len(pairs):
        raise ValueError('duplicate physical layer pair')
    pins = producer.get('pinDirections')
    if not isinstance(pins,dict) or not pins:
        raise ValueError('bound external pin inventory required')
    output, evidence = Path(req['outputGds']), Path(req['evidence'])
    if any(not p.is_absolute() or p.exists() or p.is_symlink() for p in (output,evidence)) or output.resolve() == evidence.resolve():
        raise ValueError('new distinct absolute output paths required')
    with tempfile.TemporaryDirectory(prefix='acg-source-frame-') as temporary:
        frozen = Path(temporary)/'source.gds'
        frozen.write_bytes(source)
        layout = pya.Layout()
        layout.read(str(frozen))
        tops = layout.top_cells()
        if len(tops)!=1 or tops[0].name!=top or tops[0].child_instances()!=0 or layout.cells()!=1 or Decimal(str(layout.dbu))!=dbu:
            raise ValueError('one flat matching source cell and DBU required')
        cell = tops[0]
        boundary_index = layout.find_layer(*mapping['boundary'])
        parent_shapes = list(cell.shapes(boundary_index).each()) if boundary_index is not None else []
        if not parent_shapes or any(not s.is_box() for s in parent_shapes):
            raise ValueError('retained rectangular parent boundaries required')
        parent_boxes = sorted([s.box.left,s.box.bottom,s.box.right,s.box.top] for s in parent_shapes)
        if parent_boxes != sorted(evidence_boundary.get('parentBoundariesDbu',[])):
            raise ValueError('retained parent boundary inventory differs')
        originals = layer_regions(layout, cell, pairs)
        actual, ports = lef_geometry(lef,top,pins,pairs,dbu,size)
        union_proof = {}
        for name, region in originals.items():
            normalized = region.transformed(pya.Trans(-origin[0],-origin[1]))
            if not (normalized ^ actual[name]).is_empty():
                raise ValueError('LEF/source mapped geometry mismatch: '+name)
            union_proof[name] = {'areaDbu2':region.area(),'exact':True}
        labels = []
        for rule in mapping['routing']:
            for pair in rule['labels']:
                index = layout.find_layer(*pair)
                if index is None:
                    continue
                for shape in cell.shapes(index).each():
                    if not shape.is_text() or shape.text.string not in pins:
                        continue
                    text = shape.text
                    x,y = text.trans.disp.x-origin[0],text.trans.disp.y-origin[1]
                    region = ports[text.string].get(rule['lef'],pya.Region())
                    if (region & pya.Region(pya.Box(x,y,x+1,y+1))).is_empty():
                        raise ValueError('actual label is outside same-named LEF PORT')
                    labels.append({'pin':text.string,'layer':rule['lef'],'localPointDbu':[x,y]})
        if {x['pin'] for x in labels} != set(pins):
            raise ValueError('missing actual source labels')
        before = signature(layout)
        bounds = cell.bbox()
        if any(abs(v)>2147483647 for v in (bounds.left-origin[0],bounds.right-origin[0],bounds.bottom-origin[1],bounds.top-origin[1])):
            raise ValueError('translation would overflow GDS coordinates')
        cell.transform(pya.Trans(-origin[0],-origin[1]))
        normalized_signature = signature(layout)
        candidate = Path(temporary)/'normalized.gds'
        layout.write(str(candidate))
        written = pya.Layout()
        written.read(str(candidate))
        if signature(written) != normalized_signature:
            raise ValueError('normalized serialization changed shapes, text or properties')
        written.cell(top).transform(pya.Trans(*origin))
        if signature(written) != before:
            raise ValueError('inverse transform changed any source geometry or text')
        result = candidate.read_bytes()
    proof = {'schemaVersion':'acg.gds.source-frame.evidence.v1','diagnosticOnly':True,'eligibleForFlow':False,
             'scope':'Exact flat translation and LEF alignment only; no DRC, row, library or full-flow qualification.',
             'requestSha256':digest(request_bytes),'inputs':{k:req[k] for k in ('sourceGds','compositeBoundary','lef','lefEvidence','layerMap')},
             'sourceGdsSha256':req['sourceGds']['sha256'],'normalizedGdsSha256':digest(result),
             'topcell':top,'dbuUm':str(dbu),'sourceOriginDbu':origin,'sizeDbu':size,
             'transform':'normalized = source - sourceOriginDbu; placement adds instance origin',
             'inverseSignatureExact':True,'sourceSignatureSha256':digest(json.dumps(before,sort_keys=True).encode()),
             'normalizedSignatureSha256':digest(json.dumps(normalized_signature,sort_keys=True).encode()),
             'mappedUnions':union_proof,'actualLabelCoverage':labels,'parentBoundaryCount':len(parent_boxes),
             'writerSha256':digest(Path(__file__).read_bytes())}
    created = []
    try:
        revalidate(records)
        for path, data in ((output,result),(evidence,(json.dumps(proof,indent=2)+'\n').encode())):
            with path.open('xb') as handle:
                created.append(path)
                handle.write(data)
        revalidate(records)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return proof


if 'request' in globals():
    run(request)
