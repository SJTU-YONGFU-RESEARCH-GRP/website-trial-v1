"""Compare a single measured coordinate's effective library inputs across catalog snapshots."""
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref


def effective_inputs(catalog, recipe, point):
    selected = next(g['points'][point] for g in recipe['groups'] if point in g['points'])
    manifest = load(selected['manifest'])
    scale = {'v095':'0.95','v105':'1.05'}[point.split('-')[1]]
    if manifest['height'] != int(point[1]) or len(manifest['items']) != 8 or manifest['unsupported']:
        raise ValueError('Unexpected library requirements for '+point)
    cells = {}
    for req in manifest['items']:
        entry, = [dict(c) for c in catalog['cells'] if c['id']==req['catalogEntry']]
        if entry['function'] != req['function'] or entry['height'] != manifest['height']:
            raise ValueError('Invalid catalog requirement binding: '+req['id'])
        if 'config' in entry:
            cfg = load(entry['config'])
            runtime = cfg.get('charRuntime',{})
            templates = runtime.get('coordinateTemplates',{})
            if templates:
                if scale not in templates:
                    raise ValueError('Missing measured model for '+entry['id'])
                runtime['coordinateTemplates'] = {scale:templates[scale]}
                load(templates[scale])
            if 'coordinateGeometryAudit' in runtime:
                runtime['coordinateGeometryAudit'] = load(runtime['coordinateGeometryAudit'])
            entry['config'] = cfg
        cells[req['id']] = entry
    if len(cells) != 8:
        raise ValueError('Duplicate library requirements')
    common = {k:v for k,v in catalog.items() if k!='cells'}
    return dict(recipe=recipe,common=common,cells=cells)


def check_reuse(directory, catalog_directory, point):
    receipt = read(directory/'receipt.json')
    if receipt['coordinate'] != point or receipt['preparation']['status'] != 'constructed':
        raise ValueError('Expected a constructed library for '+point)
    current_recipe = read(catalog_directory/'recipe.json')
    before = effective_inputs(load(receipt['catalog']),load(receipt['recipe']),point)
    after = effective_inputs(read(catalog_directory/'experimental-catalog.json'),current_recipe,point)
    if before != after:
        raise ValueError('Library configuration for '+point+' changed since construction')
    return dict(point=point,receipt=ref(directory/'receipt.json'),builtCatalog=receipt['catalog'],
                combinedCatalog=ref(catalog_directory/'experimental-catalog.json'))
