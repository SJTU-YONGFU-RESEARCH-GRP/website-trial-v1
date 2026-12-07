#!/usr/bin/env python3
"""Resolve annotated LEF roles using Liberty and a common technology LEF; diagnostic only."""
import argparse
import hashlib
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

NAME = r'[A-Za-z_$][A-Za-z0-9_.$/\[\]-]*'
SINGULAR = {'tie_high', 'tie_low', 'abc_driver', 'resize_buffer', 'cts_buffer', 'cts_inverter', 'antenna', 'well_tap'}
ROLES = SINGULAR | {'filler'}


class MissingRoles(ValueError):
    def __init__(self, missing, ambiguous):
        self.missing, self.ambiguous = missing, ambiguous
        super().__init__('missing roles: '+','.join(missing)+'; ambiguous roles: '+','.join(ambiguous))


def one(pattern, text, context, flags=re.I | re.M):
    found = re.findall(pattern, text, flags)
    if len(found) != 1:
        raise ValueError(f'{context}: expected one value, found {len(found)}')
    return found[0]


def lef_blocks(text, kind):
    text = re.sub(r'#[^\n]*', '', text)
    blocks = {}
    for m in re.finditer(rf'(?im)^\s*{kind}\s+({NAME})\s*$', text):
        name = m.group(1)
        end = re.search(r'(?im)^\s*END\s+' + re.escape(name) + r'\s*$', text[m.end():])
        if not end or name in blocks:
            raise ValueError(f'duplicate or incomplete {kind}: {name}')
        blocks[name] = text[m.end():m.end()+end.start()]
    return blocks


def lib_groups(text, kind):
    # Ignore quoted braces and comments while matching complete Liberty group bodies.
    token = re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*|[{}]', re.M)
    text = re.sub(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*', lambda m: m.group() if m.group().startswith('"') else re.sub(r'[^\n]', ' ', m.group()), text)
    groups = {}
    pattern = rf'(?m)^\s*{kind}\s*\(\s*"?({NAME})"?\s*\)\s*\{{'
    for m in re.finditer(pattern, text):
        depth = 1
        for t in token.finditer(text, m.end()):
            if t.group() == '{': depth += 1
            elif t.group() == '}': depth -= 1
            if depth == 0: break
        else: raise ValueError('unterminated Liberty group')
        name = m.group(1)
        if name in groups: raise ValueError(f'duplicate Liberty {kind}: {name}')
        groups[name] = text[m.end():t.start()]
    return groups


def attr(body, name):
    return one(rf'(?im)^\s*{name}\s*:\s*"?([^";]+)"?\s*;', body, name).strip()


def resolve(tech, lef, liberty):
    sites = lef_blocks(tech, 'SITE'); layers = lef_blocks(tech, 'LAYER'); macros = lef_blocks(lef, 'MACRO'); cells = lib_groups(liberty, 'cell')
    providers = {k: [] for k in ROLES}; selected = {}; rail_spec = None; common_site = None
    for name, body in macros.items():
        props = re.findall(r'(?im)^\s*PROPERTY\s+ACG_SUPPORT_ROLE\s+"([^"]+)"\s*;', body)
        if not props: continue
        if len(props) != 1: raise ValueError(name + ': duplicate role annotation')
        rails = one(r'(?im)^\s*PROPERTY\s+ACG_RAILS\s+"([^\"]+)"\s*;', body, name + ' rails').split(',')
        if len(rails) != 3 or any(not re.fullmatch(NAME, x) for x in rails) or rails[0] == rails[1]: raise ValueError(name + ': invalid rails')
        power, ground, layer = rails
        if layer not in layers or one(r'(?im)^\s*TYPE\s+(\w+)\s*;', layers[layer], layer + ' type').upper() != 'ROUTING': raise ValueError(name + ': rail layer is not a routing layer in the common tech LEF')
        site = one(rf'(?im)^\s*SITE\s+({NAME})\s*;', body, name + ' site')
        if site not in sites: raise ValueError(name + ': site missing in common tech LEF')
        size = one(r'(?im)^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;', body, name + ' size')
        site_size = one(r'(?im)^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;', sites[site], site + ' size')
        w, h = map(Decimal, size); sw, sh = map(Decimal, site_size)
        if min(w,h,sw,sh) <= 0 or h != sh or w % sw: raise ValueError(name + ': site geometry mismatch')
        pins = lef_blocks(body, 'PIN')
        if power not in pins or ground not in pins: raise ValueError(name + ': rail pin missing')
        rail_y = []
        for pin, use in ((power,'POWER'), (ground,'GROUND')):
            pinbody = pins[pin]
            if one(r'(?im)^\s*USE\s+(\w+)\s*;',pinbody,name + ' pin use').upper() != use: raise ValueError(name + ': rail use mismatch')
            sections = re.split(rf'(?im)^\s*LAYER\s+({NAME})\s*;',pinbody)
            rects=[]
            for i in range(1,len(sections),2):
                if sections[i] != layer: continue
                for coords in re.findall(r'(?im)^\s*RECT\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s*;',sections[i+1]):
                    a,b,c,d=map(Decimal,coords)
                    if a == 0 and c == w and b < d: rects.append((b,d))
            if len(rects)!=1: raise ValueError(name + ': missing or ambiguous full-width rail geometry')
            rail_y.append(rects[0])
        if not (rail_y[0][0] < h < rail_y[0][1] and rail_y[1][0] < 0 < rail_y[1][1] and rail_y[1][1] < rail_y[0][0]): raise ValueError(name + ': rails do not straddle opposite site edges')
        spec=(power,ground,layer,tuple(rail_y))
        if rail_spec is not None and spec != rail_spec: raise ValueError(name + ': incompatible rail interface')
        if common_site is not None and site != common_site: raise ValueError(name + ': incompatible site')
        rail_spec, common_site=spec,site
        declarations=props[0].split(',')
        seen=set()
        for item in declarations:
            parts=item.split(':'); role=parts[0]
            if role not in ROLES or role in seen: raise ValueError(name + ': unknown or repeated role')
            seen.add(role)
            if role in {'filler','well_tap'}:
                if len(parts)!=1: raise ValueError(name + ': physical role takes no pin')
                want='CORE SPACER' if role=='filler' else 'CORE WELLTAP'
                klass=one(r'(?im)^\s*CLASS\s+([^;]+);',body,name+' class').strip().upper()
                if klass != want: raise ValueError(name + ': physical class mismatch')
                pin=None
            elif role == 'antenna':
                if len(parts)!=2 or parts[1] not in pins or name not in cells: raise ValueError(name + ': missing antenna pin or Liberty cell')
                pin=parts[1]; libpins=lib_groups(cells[name], 'pin')
                klass=one(r'(?im)^\s*CLASS\s+([^;]+);',body,name+' class').strip().upper()
                if klass != 'CORE ANTENNACELL' or pin not in libpins or attr(libpins[pin],'direction') != 'input' or one(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',pins[pin],name+' direction').upper() != 'INPUT': raise ValueError(name + ': antenna declaration mismatch')
                pg=lib_groups(cells[name],'pg_pin')
                if power not in pg or ground not in pg or attr(pg[power],'pg_type')!='primary_power' or attr(pg[ground],'pg_type')!='primary_ground': raise ValueError(name + ': Liberty primary rails mismatch')
            else:
                if len(parts)!=2 or parts[1] not in pins or name not in cells: raise ValueError(name + ': missing declared signal pin or Liberty cell')
                pin=parts[1]; libpins=lib_groups(cells[name], 'pin')
                if pin not in libpins or one(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',pins[pin],name+' direction').upper()!='OUTPUT' or attr(libpins[pin],'direction')!='output': raise ValueError(name + ': invalid output pin')
                function=attr(libpins[pin],'function')
                while function.startswith('(') and function.endswith(')'):
                    function=function[1:-1].strip()
                if role in {'tie_high','tie_low'}:
                    if function != ('1' if role=='tie_high' else '0'): raise ValueError(name + ': tie function mismatch')
                else:
                    if role == 'cts_inverter':
                        if not function.startswith('!'): raise ValueError(name + ': inverter function mismatch')
                        function=function[1:].strip()
                    if function not in pins or function not in libpins or attr(libpins[function],'direction')!='input' or one(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',pins[function],name+' input').upper()!='INPUT': raise ValueError(name + ': buffer function mismatch')
                pg=lib_groups(cells[name],'pg_pin')
                if power not in pg or ground not in pg or attr(pg[power],'pg_type')!='primary_power' or attr(pg[ground],'pg_type')!='primary_ground': raise ValueError(name + ': Liberty primary rails mismatch')
            providers[role].append({'cell':name,'pin':pin,'widthUm':str(w)})
        selected[name]={'site':site,'widthUm':str(w),'heightUm':str(h)}
    missing=sorted(k for k,v in providers.items() if not v)
    ambiguous=sorted(k for k in SINGULAR if len(providers[k])>1)
    if missing or ambiguous: raise MissingRoles(missing, ambiguous)
    widths=[x['widthUm'] for x in providers['filler']]
    if len(set(map(Decimal,widths))) != len(widths): raise ValueError('ambiguous filler widths')
    return {'schemaVersion':'acg.support-role-resolution.v1','diagnosticOnly':True,'eligibleForFlow':False,'roles':{k:providers[k] for k in sorted(ROLES)},'site':common_site,'rails':{'power':rail_spec[0],'ground':rail_spec[1],'layer':rail_spec[2],'powerYUm':list(map(str,rail_spec[3][0])),'groundYUm':list(map(str,rail_spec[3][1]))},'cells':selected,'scope':'Declared roles and rectangular rail interfaces only; no physical functionality, adjacency, pin-access, PVT or signoff proof.'}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('tech','lef','liberty','output'): p.add_argument('--'+name,required=True,type=Path)
    a=p.parse_args()
    if any(not x.is_absolute() for x in (a.tech,a.lef,a.liberty,a.output)) or a.output.exists(): p.error('absolute inputs and new absolute output required')
    paths=(a.tech,a.lef,a.liberty)
    raw=[path.read_bytes() for path in paths]
    texts=[data.decode('utf-8') for data in raw]
    error = None
    try:
        report=resolve(*texts)
    except ValueError as exc:
        error=str(exc)
        report={'schemaVersion':'acg.support-role-resolution.v1','diagnosticOnly':True,'eligibleForFlow':False,'resolution':'failed','reason':error}
        if isinstance(exc, MissingRoles): report.update(missingRoles=exc.missing, ambiguousRoles=exc.ambiguous)
    report['inputs']={name:{'path':str(path),'sha256':hashlib.sha256(data).hexdigest()} for name,path,data in zip(('tech','lef','liberty'),paths,raw)}
    a.output.write_text(json.dumps(report,indent=2)+'\n')
    if error:
        print(error, file=sys.stderr)
        raise SystemExit(2)

if __name__=='__main__': main()
