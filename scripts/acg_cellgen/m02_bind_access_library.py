"""Add a research-library group for the physical inverter proven by a real workflow."""
import argparse
import copy
import json
from pathlib import Path
from m02_prepare_9t_access_catalog import read, save, verified


def measured_access(receipt_path):
    receipt = json.loads(receipt_path.read_bytes())
    stages = receipt['workflow']['stages']
    if (receipt['workflow']['status'] != 'awaiting-qualification'
            or [s['kind'] for s in stages] != ['generate', 'model-variant', 'lef', 'pv', 'char-bridge']
            or any(s['status'] != 'succeeded' for s in stages)):
        raise ValueError('A completed cell workflow is required')
    roles = {}
    for stage in stages:
        for a in stage['artifacts']:
            root = Path(receipt['storageRoot']).resolve(strict=True)
            p = (root / a['relativePath']).resolve(strict=True)
            if root not in p.parents or a['sha256'] != a['storedSha256']:
                raise ValueError('Artifact outside storage or digest mismatch')
            verified(dict(path=str(p), sha256=a['sha256']))
            roles[a['role']] = p
    sample = json.loads(roles['native-access'].read_bytes())
    variables = receipt['identity']['variables']
    pair = [sample['count'], sample['phase']]
    entry, = read(receipt['catalog'])['entries']
    pin_check = json.loads((receipt_path.parent / 'lef-windows.json').read_bytes())
    cfg = read(entry['config'])
    if (receipt['configSha256'] != entry['config']['sha256']
            or receipt['identity']['nativeProfileSha256'] != cfg['nativeProfile']['sha256']
            or receipt['identity']['imageDigest'] != cfg['imageDigest']
            or entry['tracks'] != 9 or receipt['cell'] != 'sky130_inverter' or variables['tx_arrangement'] != 'fold'
            or variables['cell_height_tracks'] != 9 or pair != [variables['pin_access_count'], variables['pin_offset_phase']]
            or pin_check['workflow'] != receipt['workflow']['id'] or pin_check['variables'] != variables
            or not json.loads(roles['pv'].read_bytes())['pass']
            or json.loads(roles['lefEvidence'].read_bytes())['topcell'] != sample['top']):
        raise ValueError('Inverter geometry differs from the completed flow')
    for role in ('native-access','lef','lefEvidence','pv','gds'):
        if verified(pin_check['physicalArtifacts'][role]) != roles[role]:
            raise ValueError('Pin readback belongs to different physical artifacts')
    for pin in ('A','Y'):
        if sum(window['pin'] == pin for window in pin_check['windows']) != pair[0]:
            raise ValueError('Pin readback has the wrong number of access windows')
    return entry['config'],sample['top'],pair


def bind(library_refs, receipt_path, out, additional=()):
    refs = json.loads(library_refs.read_bytes())
    catalog = read(refs['catalog'])
    recipe = read(refs['recipe'])
    if any(g['id']=='ibex-core-access' for g in recipe['groups']) or any(c['id']=='ibex_inv_9t_access' for c in catalog['cells']):
        raise ValueError('Supply the base library before adding measured access variants')
    config, master, pair = measured_access(receipt_path)
    pairs = [pair]
    for other in additional:
        other_config, other_master, other_pair = measured_access(other)
        if other_config != config or other_master != master:
            raise ValueError('Access samples must use the same inverter and generating configuration')
        if other_pair not in pairs:
            pairs.append(other_pair)
    cfg = read(config)
    donor, = [c for c in catalog['cells'] if c['id'] == 'ibex_inv_9t']
    cell = dict(donor, id='ibex_inv_9t_access', master=master, config=config,
                controls=dict(arrangements=['fold'], accessCombinations=sorted(pairs)))
    catalog['cells'].append(cell)
    base, = [g for g in recipe['groups'] if g['id'] == 'ibex-core-required']
    group = copy.deepcopy(base)
    group.update(id='ibex-core-access', label='Ibex with measured inverter access')
    out.mkdir(parents=True, exist_ok=True)
    for coordinate, point in group['points'].items():
        if not coordinate.startswith('h9-'):
            continue
        manifest = read(point['manifest'])
        inv, = [i for i in manifest['items'] if i['catalogEntry'] == donor['id'] and i['function'] == 'INV']
        inv['catalogEntry'] = cell['id']
        point['manifest'] = save(out / ('access-' + point['manifest']['sha256'] + '-manifest.json'), manifest)
        point['settings']['nativeProfiles'][cfg['nativeProfile']['sha256']] = cfg['nativeProfile']
    recipe['groups'].append(group)
    save(out / 'catalog-refs.json', dict(catalog=save(out / 'catalog.json', catalog),
                                         recipe=save(out / 'recipe.json', recipe)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('library_refs', 'receipt', 'out'):
        parser.add_argument(key, type=Path)
    parser.add_argument('--additional-receipt',type=Path,action='append',default=[])
    args = parser.parse_args()
    bind(args.library_refs, args.receipt, args.out.resolve(), args.additional_receipt)
