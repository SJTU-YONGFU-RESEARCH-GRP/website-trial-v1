#!/usr/bin/env python3
"""Offline, physical-only pre-mapped Ibex preparation. Never admits paired PPA."""
import argparse
import hashlib
import json
import math
import sys
import re
import struct
from decimal import Decimal
from pathlib import Path
from support_role_resolver import lef_blocks

IDENT = re.compile(r'[A-Za-z_][A-Za-z0-9_$]*\Z')
ROLES = {'tie_high','tie_low','resize_buffer','cts_buffer','cts_inverter','well_tap','filler','antenna'}


def checked(ref, limit=128*1024*1024):
    if type(ref) is not dict or set(ref) != {'path','sha256'}:
        raise ValueError('immutable file reference required')
    p = Path(ref['path'])
    if any(c in str(p) for c in '{}\n\r') or not p.is_absolute() or not re.fullmatch('[a-f0-9]{64}', str(ref['sha256'])):
        raise ValueError('invalid immutable file reference')
    with p.open('rb') as f:
        data = f.read(limit+1)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != ref['sha256']:
        raise ValueError('input size/hash mismatch: '+str(p))
    return data


def gds_names(data):
    names, pos, ended = set(), 0, False
    while pos < len(data):
        if pos+4 > len(data): raise ValueError('truncated GDS header')
        n, kind, dtype = struct.unpack('>HBB', data[pos:pos+4])
        if n < 4 or n % 2 or pos+n > len(data): raise ValueError('malformed GDS record')
        if kind == 6:
            if dtype != 6: raise ValueError('invalid GDS STRNAME')
            name = data[pos+4:pos+n].rstrip(b'\0').decode('ascii')
            if name in names: raise ValueError('duplicate GDS structure')
            names.add(name)
        if kind == 4:
            ended = True
            if pos+n != len(data): raise ValueError('data after ENDLIB')
        pos += n
    if not ended or not names: raise ValueError('incomplete GDS library')
    return names


def mapped_module(raw, top):
    o = json.loads(raw)
    if top not in o.get('modules', {}): raise ValueError('mapped top missing')
    m = o['modules'][top]
    cells = {n:c for n,c in m['cells'].items() if c['type'] != '$scopeinfo'}
    if not cells or any(c['type'].startswith('$') or c.get('parameters') for c in cells.values()):
        raise ValueError('mapped primitives/parameters unsupported')
    for c in cells.values():
        for bits in c['connections'].values():
            if len(bits)!=1 or any(not (type(b) is int and b>=0) and b not in ('0','1') for b in bits): raise ValueError('unsupported mapped scalar/constant')
    return dict(m, cells=cells)


def policy(value):
    if type(value) is not dict or set(value) != {'utilizationPercent','aspectRatio','marginUm','orientations','cts','antenna'}:
        raise ValueError('exact common physical policy required')
    for k in ('utilizationPercent','aspectRatio','marginUm'):
        if type(value[k]) not in (int,float) or not math.isfinite(value[k]) or value[k] <= 0:
            raise ValueError('invalid physical policy value')
    if value['utilizationPercent'] >= 100 or value['orientations'] != ['R0'] or value['cts'] != 'not-run-at-floorplan' or value['antenna'] != 'not-run-at-floorplan':
        raise ValueError('first checkpoint supports R0 floorplan only; no CTS/route')
    return value


def branch_payload(m, branch, names):
    if type(branch['lefFiles']) is not list or not branch['lefFiles']: raise ValueError('actual branch LEF files required')
    raw = '\n'.join(checked(ref).decode() for ref in branch['lefFiles'])
    macros = lef_blocks(raw, 'MACRO')
    mapping, support = branch['mapping'], branch['support']
    types = {c['type'] for c in m['cells'].values()}
    if set(mapping) != types: raise ValueError('exact mapped type set required; no hidden extra mapping')
    if set(support) != ROLES: raise ValueError('exact physical support role set required')
    requirements = {}
    for typ in sorted(types):
        entry = mapping[typ]
        if set(entry) != {'master','pins','pg','semanticEvidence'}:
            raise ValueError('explicit master/pin/PG/semantic bindings required')
        checked(entry['semanticEvidence'])  # evidence binding is not a formal equivalence assertion
        master = entry['master']
        if master not in macros: raise ValueError('mapped master missing from selected LEF: '+master)
        pins = lef_blocks(macros[master], 'PIN')
        cell_set = [c for c in m['cells'].values() if c['type'] == typ]
        source_pins = set(cell_set[0]['connections'])
        if set(entry['pins']) != source_pins or any(set(c['connections']) != source_pins for c in cell_set):
            raise ValueError('exact source signal pins required')
        if type(entry['pg']) is not dict or not entry['pg'] or set(entry['pg'].values()) != {'VDD','VSS'}:
            raise ValueError('explicit all-PG pin binding required')
        targets = list(entry['pins'].values()) + list(entry['pg'])
        if len(set(targets)) != len(targets) or set(targets) != set(pins):
            raise ValueError('target pins must match exact selected master interface')
        for c in cell_set:
            for src, bits in c['connections'].items():
                dst = entry['pins'][src]
                if len(bits) != 1: raise ValueError('mapped cell pins must be scalar')
                direction = re.findall(r'(?im)^\s*DIRECTION\s+(\w+)\s*;', pins[dst])
                if direction != [c['port_directions'][src].upper()]: raise ValueError('signal pin direction mismatch')
        for pin, rail in entry['pg'].items():
            use = 'POWER' if rail == 'VDD' else 'GROUND'
            if re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',pins[pin]) != [use]: raise ValueError('PG pin use mismatch')
        site = re.findall(r'(?im)^\s*SITE\s+(\S+)\s*;', macros[master])
        if len(site) != 1 or not IDENT.fullmatch(site[0]): raise ValueError('master must declare one safe site')
        requirements[master] = {'pins':sorted(pins),'site':site[0]}
    for role, providers in support.items():
        if not isinstance(providers,list) or (role in ('tie_high','tie_low') and not providers): raise ValueError('missing support role: '+role)
        for provider in providers:
            if set(provider) != {'master','pin'}: raise ValueError('invalid support binding')
            master = provider['master']
            if master not in macros: raise ValueError('support absent from selected LEF')
            if provider['pin'] is not None and provider['pin'] not in lef_blocks(macros[master],'PIN'): raise ValueError('support pin missing')
    sites = {v['site'] for v in requirements.values()}
    if len(sites) != 1: raise ValueError('mapped masters do not share a site')
    for role in ('tie_high','tie_low'):
        if len(support[role]) != 1 or support[role][0]['pin'] is None: raise ValueError('one actual output per tie role required')
        provider=support[role][0];tie_pins=lef_blocks(macros[provider['master']],'PIN')
        if re.findall(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',tie_pins[provider['pin']]) != ['OUTPUT']:raise ValueError('tie must bind actual output')
        for name,body in tie_pins.items():
            uses=re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',body)
            if uses not in (['POWER'],['GROUND']) and re.findall(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',body) != ['OUTPUT']:raise ValueError('tie cannot have undriven signal input')
    counts={}
    for c in m['cells'].values():
        master=mapping[c['type']]['master'];counts[master]=counts.get(master,0)+1
    constants={b for c in m['cells'].values() for bits in c['connections'].values() for b in bits if type(b) is str}
    constants.update(b for p in m['ports'].values() for b in p['bits'] if type(b) is str)
    for bit,role in (('0','tie_low'),('1','tie_high')):
        if bit in constants:
            master=support[role][0]['master'];counts[master]=counts.get(master,0)+1
    geometry=[]
    for master,count in sorted(counts.items()):
        sizes=re.findall(r'(?im)^\s*SIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;',macros[master])
        if len(sizes)!=1:raise ValueError('one positive master size required')
        w,h=map(Decimal,sizes[0])
        if min(w,h)<=0:raise ValueError('one positive master size required')
        geometry.append({'master':master,'count':count,'widthUm':str(w),'heightUm':str(h),'areaUm2':str(w*h),'totalAreaUm2':str(w*h*count)})
    return {'lefFiles':branch['lefFiles'],'mapping':mapping,'support':support,'site':sites.pop(),'masterInterfaces':requirements,
            'physicalGeometry':geometry,'totalGeometryAreaUm2':str(sum(Decimal(x['totalAreaUm2']) for x in geometry)),
            'laterStageMissingRoles':sorted(r for r,p in support.items() if not p),
            'gdsMembershipMissing':sorted(set(counts)-names) if names is not None else sorted(counts)}


def prepare(request, destination):
    if set(request) != {'schemaVersion','mapped','top','sdc','technologyLef','commonGds','gdsSources','policy','branches'} or request['schemaVersion'] != 'acg.physical-bringup-request.v1':
        raise ValueError('unsupported physical bring-up request')
    policy(request['policy'])
    if not IDENT.fullmatch(request['top']): raise ValueError('unsupported top name')
    m = mapped_module(checked(request['mapped']),request['top'])
    checked(request['sdc']); checked(request['technologyLef'])
    names = gds_names(checked(request['commonGds'])) if request['commonGds'] is not None else None
    if set(request['gdsSources']) != {'reference','treatment'}: raise ValueError('branch GDS source inventory required')
    for refs in request['gdsSources'].values():
        if type(refs) is not list: raise ValueError('GDS source list required')
        for ref in refs:gds_names(checked(ref))
    if set(request['branches']) != {'reference','treatment'}: raise ValueError('two physical branches required')
    payloads, missing = {}, {}
    for name, branch in request['branches'].items():
        try:
            if type(branch) is not dict or set(branch) != {'lefFiles','mapping','support'}: raise ValueError('branch package not assembled')
            payloads[name] = branch_payload(m,branch,names)
        except (ValueError,OSError,KeyError,TypeError) as e: missing[name] = str(e)
    report = {'schemaVersion':'acg.physical-bringup-preparation.v1','ready':not missing,'missing':missing,
              'diagnosticOnly':True,'eligibleForPpa':False,'eligibleForFlow':False,
              'commonGdsAssembled':request['commonGds'] is not None,
              'scope':'Pre-mapped OpenDB/floorplan only; no timing, power, placement, PG, CTS or route qualification.',
              'mappedCellCounts':{t:sum(c['type']==t for c in m['cells'].values()) for t in sorted({c['type'] for c in m['cells'].values()})},
              'request':request,'branches':payloads,
              'sourceFiles':[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in (Path(__file__).resolve(),Path(sys.modules[lef_blocks.__module__].__file__).resolve())]}
    destination = Path(destination)
    destination.mkdir(parents=True,exist_ok=False)
    (destination/'preparation.json').write_text(json.dumps(report,indent=2)+'\n')
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--request',required=True,type=Path);p.add_argument('--request-sha256',required=True);p.add_argument('--output',required=True,type=Path)
    a=p.parse_args(); report=prepare(json.loads(checked({'path':str(a.request),'sha256':a.request_sha256})),a.output)
    print(json.dumps({'ready':report['ready'],'missing':report['missing']}))
    return 0 if report['ready'] else 2
if __name__=='__main__': raise SystemExit(main())
