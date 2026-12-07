"""Build or verify an explicitly diagnostic, shared GDS superset via KLayout.

klayout -b -r shared_library_bundle.py -rd request=/absolute/request.json
Input specifications and validation scope are documented alongside this module.
"""
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import pya


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verified(ref):
    if not isinstance(ref, dict) or set(ref) != {'path', 'sha256'} or not re.fullmatch('[0-9a-f]{64}', str(ref['sha256'])):
        raise ValueError('input requires path and lowercase SHA-256')
    path = Path(ref['path'])
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError('input must be an absolute regular file')
    data = path.read_bytes()
    if digest(data) != ref['sha256']:
        raise ValueError('input SHA-256 mismatch: ' + str(path))
    return path


def unique_names(values, name):
    if not isinstance(values, list) or not values or not all(isinstance(x, str) and re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_.$/-]*', x) for x in values) or len(set(values)) != len(values):
        raise ValueError('invalid ' + name)
    return set(values)


def library_names(path, kind):
    text = path.read_text()
    pattern = r'(?m)^\s*MACRO\s+([A-Za-z_$][A-Za-z0-9_.$/-]*)\s*$' if kind == 'lef' else r'\bcell\s*\(\s*"?([A-Za-z_$][A-Za-z0-9_.$/-]*)"?\s*\)\s*\{'
    text = re.sub(r'#[^\n]*', '', text) if kind == 'lef' else re.sub(r'/\*.*?\*/|//[^\n]*', '', text, flags=re.S)
    names = re.findall(pattern, text)
    if not names or len(names) != len(set(names)):
        raise ValueError('missing or duplicate ' + kind + ' masters')
    return set(names)


def children(cell):
    return [inst.cell for inst in cell.each_inst()]


def descendants(layout, roots):
    found = set()
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name in found:
            continue
        cell = layout.cell(name)
        if cell is None:
            raise ValueError('missing GDS cell: ' + name)
        found.add(name)
        pending.extend(c.name for c in children(cell))
    return found


def make(req):
    if req.get('schemaVersion') != 'acg.shared-gds.request.v1' or req.get('diagnosticOnly') is not True:
        raise ValueError('only explicitly diagnostic bundle preparation is currently supported')
    branches = req.get('branches')
    if not isinstance(branches, dict) or set(branches) != {'official', 'research'}:
        raise ValueError('official and research branches required')
    allowed = json.loads(verified(req['layerInventory']).read_text())
    if allowed.get('schemaVersion') != 'acg.gds.allowed-layers.v1':
        raise ValueError('invalid layer inventory')
    pairs = allowed.get('allowedPairs')
    if not isinstance(pairs, list) or not pairs or any(not isinstance(x, list) or len(x) != 2 or any(type(v) is not int or v < 0 for v in x) for x in pairs):
        raise ValueError('invalid layer inventory')
    permitted = {tuple(x) for x in pairs}
    verified(req['techLef']); verified(req['semanticInventory']); verified(req['pvInventory'])
    inventory = {}; seen = set(); sources = []; units = []
    for branch, spec in branches.items():
        gds = verified(spec['gds']); lef = verified(spec['lef']); lib = verified(spec['liberty'])
        masters = unique_names(spec['masters'], 'masters')
        logical = unique_names(spec['logicalMasters'], 'logical masters')
        if not logical <= masters or not masters <= library_names(lef, 'lef') or not logical <= library_names(lib, 'liberty'):
            raise ValueError('branch masters lack selected LEF or Liberty')
        layout = pya.Layout(); layout.read(str(gds))
        unit = Decimal(str(round(layout.dbu, 12)))
        if unit <= 0:
            raise ValueError('invalid GDS units')
        units.append(unit)
        names = [c.name for c in layout.each_cell()]
        if len(names) != len(set(names)) or seen.intersection(names):
            raise ValueError('GDS cell namespace collision including nested hierarchy')
        seen.update(names)
        layers = {(x.layer, x.datatype) for x in layout.layer_infos()}
        if not layers <= permitted:
            raise ValueError('GDS layer/datatype absent from frozen inventory')
        reachable = descendants(layout, masters)
        if any(layout.cell(n).is_empty() for n in masters):
            raise ValueError('empty selected GDS master')
        inventory[branch] = {'masters': sorted(masters), 'logicalMasters': sorted(logical), 'reachableCells': sorted(reachable),
                             'gdsSha256': spec['gds']['sha256'], 'lefSha256': spec['lef']['sha256'], 'libertySha256': spec['liberty']['sha256'],
                             'layers': [list(x) for x in sorted(layers)], 'sourceDbuUm': str(unit)}
        sources.append(gds)
    common = min(units)
    if any(u % common != 0 for u in units):
        raise ValueError('GDS DBUs cannot be represented exactly by common DBU')
    output = Path(req['outputGds']); evidence = Path(req['evidence'])
    if not output.is_absolute() or not evidence.is_absolute() or output == evidence or output.exists() or evidence.exists():
        raise ValueError('new distinct absolute output files required')
    merged = pya.Layout(); merged.dbu = float(common)
    sentinel = merged.create_cell('__acg_bundle_sentinel__')
    if sentinel.name in seen:
        raise ValueError('reserved GDS name collision')
    # KLayout reads GDS integers in the destination DBU without converting them.
    # Normalize every source explicitly before merging; integer ratios avoid rounding.
    source_geometry = {}
    with tempfile.TemporaryDirectory(prefix='acg-gds-normalize-') as temporary:
        for index, (source, unit) in enumerate(zip(sources, units)):
            original = pya.Layout(); original.read(str(source))
            factor = int(unit / common)
            before = {c.name: c.bbox() for c in original.each_cell()}
            for box in before.values():
                if any(abs(v) * factor > 2147483647 for v in (box.left, box.right, box.bottom, box.top)):
                    raise ValueError('unit conversion would overflow GDS coordinates')
            if factor != 1:
                original.transform(pya.ICplxTrans(factor, 0, False, 0, 0))
            original.dbu = float(common)
            for cell in original.each_cell():
                old = before[cell.name]; new = cell.bbox()
                if (new.left, new.bottom, new.right, new.top) != tuple(v * factor for v in (old.left, old.bottom, old.right, old.top)):
                    raise ValueError('GDS geometry changed during unit conversion')
            source_geometry.update({c.name: flattened_geometry_hashes(original, c.name) for c in original.each_cell()})
            normalized = str(Path(temporary) / (str(index) + '.gds'))
            original.write(normalized)
            merged.read(normalized)
    merged.delete_cell(sentinel.cell_index())
    if Decimal(str(round(merged.dbu, 12))) != common or {c.name for c in merged.each_cell()} != seen:
        raise ValueError('merged GDS units or cells differ')
    for cell in merged.each_cell():
        if flattened_geometry_hashes(merged, cell.name) != source_geometry[cell.name]:
            raise ValueError('flattened source geometry or text changed during merge: ' + cell.name)
    merged.write(str(output))
    written = pya.Layout(); written.read(str(output))
    for cell in written.each_cell():
        if flattened_geometry_hashes(written, cell.name) != source_geometry[cell.name]:
            output.unlink(missing_ok=True)
            raise ValueError('flattened geometry or text changed during GDS serialization: ' + cell.name)
    proof = {'schemaVersion':'acg.shared-gds.evidence.v1', 'diagnosticOnly':True, 'eligibleForFlow':False,
             'reason':'physical qualification, library semantics and branch comparison are not established',
             'bundleSha256':digest(output.read_bytes()), 'dbuUm':str(common), 'branches':inventory,
             'sourceFlattenedLayerHashes':source_geometry,
             'layerInventorySha256':req['layerInventory']['sha256'], 'techLefSha256':req['techLef']['sha256'],
             'semanticInventorySha256':req['semanticInventory']['sha256'], 'pvInventorySha256':req['pvInventory']['sha256'],
             'writerSha256':digest(Path(__file__).read_bytes())}
    evidence.write_text(json.dumps(proof, indent=2)+'\n')


def cell_signature(layout, cell):
    geometry = []
    for index in layout.layer_indexes():
        info = layout.get_info(index)
        for shape in cell.shapes(index).each():
            geometry.append((info.layer, info.datatype, shape.to_s()))
    instances = sorted((i.cell.name, i.cplx_trans.to_s(), i.na, i.nb, i.a.to_s(), i.b.to_s()) for i in cell.each_inst())
    return sorted(geometry), instances


def flattened_geometry_hashes(layout, name):
    flat = pya.Layout(); flat.dbu = layout.dbu
    cell = flat.create_cell(name); cell.copy_tree(layout.cell(name)); cell.flatten(True)
    result = {}
    for index in flat.layer_indexes():
        info = flat.get_info(index)
        shapes = sorted(shape.to_s() for shape in cell.shapes(index).each())
        if shapes:
            result[str(info.layer) + '/' + str(info.datatype)] = digest(json.dumps(shapes, separators=(',', ':'), ensure_ascii=True).encode())
    return result


def verify_stream(req):
    proof = json.loads(verified(req['bundleEvidence']).read_text())
    if proof.get('schemaVersion') != 'acg.shared-gds.evidence.v1':
        raise ValueError('invalid bundle evidence')
    bundle = verified(req['bundleGds'])
    if req['bundleGds']['sha256'] != proof['bundleSha256']:
        raise ValueError('bundle differs from evidence')
    stream = verified(req['streamGds']); branch = req['branch']
    if branch not in ('official', 'research'):
        raise ValueError('invalid branch')
    design = unique_names(req['designCells'], 'design hierarchy')
    layout = pya.Layout(); layout.read(str(stream))
    tops = list(layout.top_cells())
    if len(tops) != 1 or tops[0].name != req['top'] or req['top'] not in design:
        raise ValueError('one matching top is required')
    reached = descendants(layout, [req['top']])
    allowed = set(proof['branches'][branch]['reachableCells'])
    forbidden = set(proof['branches']['official' if branch == 'research' else 'research']['reachableCells'])
    if reached & forbidden or reached - (allowed | design) or {c.name for c in layout.each_cell()} != reached:
        raise ValueError('stream contains foreign or orphan cells')
    if design & (allowed | forbidden) or not (reached & set(proof['branches'][branch]['masters'])):
        raise ValueError('ambiguous design hierarchy or no selected master')
    original = pya.Layout(); original.read(str(bundle))
    if round(original.dbu, 12) != round(layout.dbu, 12):
        raise ValueError('stream DBU differs from bundle')
    for name in reached & allowed:
        if cell_signature(original, original.cell(name)) != cell_signature(layout, layout.cell(name)):
            raise ValueError('stream cell differs from frozen shared bundle: ' + name)
    out = Path(req['evidence'])
    if not out.is_absolute() or out.exists():
        raise ValueError('new stream evidence path required')
    out.write_text(json.dumps({'schemaVersion':'acg.shared-gds.stream-evidence.v1','diagnosticOnly':True,
                               'streamSha256':req['streamGds']['sha256'],'bundleSha256':req['bundleGds']['sha256'],
                               'branch':branch,'top':req['top'],'referencedCells':sorted(reached)},indent=2)+'\n')


def site_definitions(text):
    cleaned = re.sub(r'#[^\n]*', '', text)
    definitions = {}
    pattern = r'(?im)^\s*SITE\s+([A-Za-z_$][A-Za-z0-9_.$/-]*)\s*$'
    for match in re.finditer(pattern, cleaned):
        name = match.group(1)
        end = re.search(r'(?im)^\s*END\s+' + re.escape(name) + r'\s*$', cleaned[match.end():])
        if name in definitions or not end:
            raise ValueError('duplicate or incomplete SITE definition: ' + name)
        raw = cleaned[match.start():match.end() + end.end()].strip()
        definitions[name] = raw
    return definitions


def macro_sites(text, masters):
    cleaned = re.sub(r'#[^\n]*', '', text)
    result = {}
    pattern = r'(?im)^\s*MACRO\s+([A-Za-z_$][A-Za-z0-9_.$/-]*)\s*$'
    for match in re.finditer(pattern, cleaned):
        name = match.group(1)
        if name not in masters:
            continue
        end = re.search(r'(?im)^\s*END\s+' + re.escape(name) + r'\s*$', cleaned[match.end():])
        if not end or name in result:
            raise ValueError('duplicate or incomplete selected MACRO: ' + name)
        body = cleaned[match.end():match.end() + end.start()]
        sites = re.findall(r'(?im)^\s*SITE\s+([A-Za-z_$][A-Za-z0-9_.$/-]*)\s*;', body)
        if len(sites) != 1:
            raise ValueError('selected MACRO requires exactly one SITE: ' + name)
        result[name] = sites[0]
    if set(result) != masters:
        raise ValueError('selected MACRO missing from LEF')
    return result


def prepare_tech_lef(req):
    if req.get('schemaVersion') != 'acg.shared-tech-lef.request.v1' or req.get('diagnosticOnly') is not True:
        raise ValueError('only diagnostic shared technology LEF preparation is supported')
    base = verified(req['techLef']); base_text = base.read_text()
    definitions = site_definitions(base_text)
    origin = {name: req['techLef']['sha256'] for name in definitions}
    selected = {}
    branches = req.get('branches')
    if not isinstance(branches, dict) or set(branches) != {'official', 'research'}:
        raise ValueError('official and research branches required')
    for branch, spec in branches.items():
        lef = verified(spec['lef']); text = lef.read_text()
        for name, definition in site_definitions(text).items():
            canonical = lambda x: re.sub(r'\s+', ' ', x).strip().upper()
            if name in definitions and canonical(definitions[name]) != canonical(definition):
                raise ValueError('incompatible SITE definitions: ' + name)
            if name not in definitions:
                definitions[name] = definition; origin[name] = spec['lef']['sha256']
        selected[branch] = macro_sites(text, unique_names(spec['masters'], 'masters'))
    missing = {site for values in selected.values() for site in values.values()} - set(definitions)
    if missing:
        raise ValueError('referenced SITE is not defined: ' + ', '.join(sorted(missing)))
    old = site_definitions(base_text)
    additional = [definitions[name] for name in sorted(set(definitions) - set(old))]
    endings = list(re.finditer(r'(?im)^\s*END\s+LIBRARY\s*$', base_text))
    if len(endings) != 1:
        raise ValueError('technology LEF must have one END LIBRARY')
    index = endings[0].start()
    result = base_text[:index] + '\n' + '\n\n'.join(additional) + '\n' + base_text[index:]
    if set(site_definitions(result)) != set(definitions):
        raise ValueError('invalid resulting SITE inventory')
    output = Path(req['outputLef']); evidence = Path(req['evidence'])
    if not output.is_absolute() or not evidence.is_absolute() or output == evidence or output.exists() or evidence.exists():
        raise ValueError('new distinct absolute output files required')
    output.write_text(result)
    evidence.write_text(json.dumps({'schemaVersion':'acg.shared-tech-lef.evidence.v1','diagnosticOnly':True,'eligibleForFlow':False,
        'sourceTechLefSha256':req['techLef']['sha256'],'outputSha256':digest(output.read_bytes()),
        'siteSourceSha256':origin,'selectedMacroSites':selected,'writerSha256':digest(Path(__file__).read_bytes())},indent=2)+'\n')


def run(path):
    req = json.loads(Path(path).read_text())
    if req.get('operation') == 'prepare': make(req)
    elif req.get('operation') == 'verify-stream': verify_stream(req)
    elif req.get('operation') == 'prepare-tech-lef': prepare_tech_lef(req)
    else: raise ValueError('unknown operation')


if 'request' in globals():
    run(request)
