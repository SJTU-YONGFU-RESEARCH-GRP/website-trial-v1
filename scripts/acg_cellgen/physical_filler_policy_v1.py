"""Prospective, diagnostic-only branch filler selection from frozen source inputs.

This selects geometry; it is not physical signoff or support-role qualification.
Native application must independently verify SITE, dimensions and typed PG pins.
"""
import hashlib, json, re
from pathlib import Path

RESEARCH_WIDTHS = (30, 60, 120, 240, 480, 840, 8400)
HD_CELLS = tuple('sky130_fd_sc_hd__fill_' + str(i) for i in (1, 2, 4, 8))

def checked(ref):
    if type(ref) is not dict or set(ref) != {'path', 'sha256'}:
        raise ValueError('invalid source reference')
    p = Path(ref['path'])
    if not p.is_absolute() or hashlib.sha256(p.read_bytes()).hexdigest() != ref['sha256']:
        raise ValueError('changed source ' + str(p))
    return p

def macros(ref):
    return re.findall(r'^MACRO\s+(\S+)\s*$', checked(ref).read_text(), re.MULTILINE)

def build(plan_ref, catalog_ref, reference_gds, config_mk):
    plan = json.loads(checked(plan_ref).read_text())
    catalog = json.loads(checked(catalog_ref).read_text())
    if catalog.get('schema') != 'acg.selected-support-catalog.v1' or catalog.get('eligibleForFlow') is not False:
        raise ValueError('unexpected support catalog')
    config = checked(config_mk).read_text()
    match = re.search(r'^export FILL_CELLS\s*\?=\s*(.*)$', config, re.MULTILINE)
    if not match or tuple(match.group(1).split()) != HD_CELLS:
        raise ValueError('official filler policy mismatch')
    lef = plan['branches']['reference']['lefs'][0]
    names = macros(lef)
    if any(names.count(n) != 1 for n in HD_CELLS):
        raise ValueError('official LEF missing or duplicate filler')
    if checked(reference_gds).resolve() != (checked(config_mk).parent / 'gds' / 'sky130_fd_sc_hd.gds').resolve():
        raise ValueError('official GDS outside bound platform')
    branches = {'reference': {n: {'lef': lef, 'gds': reference_gds} for n in HD_CELLS}, 'treatment': {}}
    for w in RESEARCH_WIDTHS:
        name = 'research_selected_filler_gap_' + str(w)
        matches = [x for x in catalog['sources'] if x.get('branch') == 'treatment' and Path(x['lef']['path']).stem == name]
        if len(matches) != 1 or matches[0].get('role') != 'available-support-unselected':
            raise ValueError('research source selection mismatch: ' + name)
        entry = matches[0]
        if macros(entry['lef']) != [name]:
            raise ValueError('research master identity mismatch')
        checked(entry['gds'])
        branches['treatment'][name] = {'lef': entry['lef'], 'gds': entry['gds']}
    for ref in catalog['contextProofs']:
        checked(ref)
    return {'schema': 'acg.prospective-filler-policy.v1', 'algorithm': 'exact-gap-native-site-pg-v1',
            'plan': plan_ref, 'sourceCatalog': catalog_ref, 'officialConfig': config_mk,
            'branches': branches, 'contextProofs': catalog['contextProofs'],
            'eligibleForFlow': False, 'eligibleForPpa': False,
            'limitations': ['diagnostic selection only', 'native site, height and typed PG geometry must be checked', 'no generalized neighbor or signoff qualification']}

def verify(ref):
    obj = json.loads(checked(ref).read_text())
    try:
        gds = obj['branches']['reference'][HD_CELLS[0]]['gds']
        expected = build(obj['plan'], obj['sourceCatalog'], gds, obj['officialConfig'])
    except (KeyError, TypeError) as e:
        raise ValueError('incomplete filler policy') from e
    if obj != expected:
        raise ValueError('filler policy was modified')
    return obj
