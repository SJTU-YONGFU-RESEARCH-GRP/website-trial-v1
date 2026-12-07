"""Verify selected SKY130HD geometry against the pinned ORFS release."""
import hashlib
import re

from common_gds_assembly import parse, references, scale_structure
from research_admission import checked, read_json
from support_role_resolver import lib_groups, resolve


def compare_lef(source, selected, roles):
    declarations = {}
    for role, providers in roles.items():
        for provider in providers:
            value = role + (':' + provider['pin'] if provider['pin'] else '')
            declarations.setdefault(provider['cell'], set()).add(value)
    observed = set()
    annotation = re.compile(r'(?m)^(MACRO (\w+))\n  PROPERTY ACG_SUPPORT_ROLE "([^"\n]+)" ;\n  PROPERTY ACG_RAILS "VPWR,VGND,met1" ;$')
    def validate(match):
        name = match[2]
        values = match[3].split(',')
        if name in observed or len(set(values)) != len(values) or set(values) != declarations.get(name):
            raise ValueError('Unexpected official role declaration: '+name)
        observed.add(name)
        return match[1]
    unannotated = annotation.sub(validate, selected)
    if observed != set(declarations):
        raise ValueError('Missing official role annotations')
    units = 'UNITS\n  DATABASE MICRONS 1000 ;\nEND UNITS\n\n'
    if unannotated.count(units) != 1 or units in source or unannotated.replace(units, '', 1) != source:
        raise ValueError('Selected LEF differs beyond default units and verified role annotations')
    return sorted(observed)


def verify_selected(report_ref, plan, masters):
    receipt = read_json(report_ref)
    if (receipt['commit'] != '778c4e556a6f1d104621b92f6a851324bf34ff1a' or
            receipt['distributor'] != 'https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts.git'):
        raise ValueError('Unexpected SKY130HD distributor release')
    base = 'flow/platforms/sky130hd/'
    def upstream(key, blob):
        item = receipt['files'][base+key]
        data = checked(item['source']).read_bytes()
        if item['gitBlob'] != blob or hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()!=blob:
            raise ValueError('Different SKY130HD release object: '+key)
        return data
    original_lef = upstream('lef/sky130_fd_sc_hd_merged.lef','3392420376d0dcab61b6eb7d5ae4519af8b3a98f').decode()
    original_gds = upstream('gds/sky130_fd_sc_hd.gds','ceb2106cd08f0deed5edc13664c7e5ff3bdc4ccd')
    selected = plan['branches']['reference']
    if selected['lef']['sha256'] != receipt['selectedLef']['sha256']:
        raise ValueError('Different reference LEF')
    lef = checked(selected['lef']).read_text()
    lib = checked(selected['liberty']).read_text()
    roles = resolve(checked(plan['common']['technology']).read_text(),lef,lib)['roles']
    annotations = compare_lef(original_lef,lef,roles)
    logical = set(lib_groups(lib,'cell'))
    required = logical | {item['cell'] for providers in roles.values() for item in providers}
    if set(masters)!=required or not required:
        raise ValueError('Official geometry inventory differs')
    _, chosen, grid, _ = parse(checked(plan['common']['gds']).read_bytes())
    _, source, source_grid, _ = parse(original_gds)
    factor = source_grid/grid
    if factor<1 or factor!=int(factor):
        raise ValueError('Official grid cannot be preserved')
    pending = list(required)
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        if name not in source or chosen.get(name)!=scale_structure(source[name],int(factor)):
            raise ValueError('Different official structure: '+name)
        seen.add(name)
        pending.extend(references(source[name])-seen)
    return dict(commit=receipt['commit'],files=receipt['files'],report=report_ref,logicalMasters=len(logical),
                annotated=annotations,physicalOnly=sorted(required-logical),verifiedStructures=sorted(seen),
                scope='Distributor source geometry with checked interface annotations; no new DRC/LVS or supply signoff')
