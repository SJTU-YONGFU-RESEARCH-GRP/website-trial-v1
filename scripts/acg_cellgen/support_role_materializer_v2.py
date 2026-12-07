#!/usr/bin/env python3
"""Diagnostic common-flow role binding; never authorizes a physical flow.

resolve_v2 is derived from support_role_resolver.py, with policy-driven required
roles and verified inputPin added. Frozen original remains unchanged.
"""
import argparse, hashlib, json, os, re
from decimal import Decimal
from pathlib import Path
from support_role_resolver import (NAME, SINGULAR, ROLES, MissingRoles, one,
                                   lef_blocks, lib_groups, attr)

def resolve_v2(tech, lef, liberty, required):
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
                input_pin=None
            elif role == 'antenna':
                if len(parts)!=2 or parts[1] not in pins or name not in cells: raise ValueError(name + ': missing antenna pin or Liberty cell')
                pin=parts[1]; input_pin=pin; libpins=lib_groups(cells[name], 'pin')
                klass=one(r'(?im)^\s*CLASS\s+([^;]+);',body,name+' class').strip().upper()
                if klass != 'CORE ANTENNACELL' or pin not in libpins or attr(libpins[pin],'direction') != 'input' or one(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',pins[pin],name+' direction').upper() != 'INPUT': raise ValueError(name + ': antenna declaration mismatch')
                pg=lib_groups(cells[name],'pg_pin')
                if power not in pg or ground not in pg or attr(pg[power],'pg_type')!='primary_power' or attr(pg[ground],'pg_type')!='primary_ground': raise ValueError(name + ': Liberty primary rails mismatch')
            else:
                if len(parts)!=2 or parts[1] not in pins or name not in cells: raise ValueError(name + ': missing declared signal pin or Liberty cell')
                pin=parts[1]; input_pin=None; libpins=lib_groups(cells[name], 'pin')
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
                    input_pin=function
                pg=lib_groups(cells[name],'pg_pin')
                if power not in pg or ground not in pg or attr(pg[power],'pg_type')!='primary_power' or attr(pg[ground],'pg_type')!='primary_ground': raise ValueError(name + ': Liberty primary rails mismatch')
            providers[role].append({'cell':name,'pin':pin,'inputPin':input_pin,'widthUm':str(w)})
        selected[name]={'site':site,'widthUm':str(w),'heightUm':str(h)}
    missing=sorted(k for k in required if not providers[k])
    ambiguous=sorted(k for k in SINGULAR if len(providers[k])>1)
    if missing or ambiguous: raise MissingRoles(missing, ambiguous)
    widths=[x['widthUm'] for x in providers['filler']]
    if len(set(map(Decimal,widths))) != len(widths): raise ValueError('ambiguous filler widths')
    return {'schemaVersion':'acg.support-role-resolution.v1','diagnosticOnly':True,'eligibleForFlow':False,'roles':{k:providers[k] for k in sorted(ROLES)},'site':common_site,'rails':{'power':rail_spec[0],'ground':rail_spec[1],'layer':rail_spec[2],'powerYUm':list(map(str,rail_spec[3][0])),'groundYUm':list(map(str,rail_spec[3][1]))},'cells':selected,'scope':'Declared roles and rectangular rail interfaces only; no physical functionality, adjacency, pin-access, PVT or signoff proof.'}


BASE = frozenset({'tie_high','tie_low','abc_driver','resize_buffer','well_tap','filler'})
SAFE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
BINDINGS = frozenset({'TIEHI_CELL_AND_PORT','TIELO_CELL_AND_PORT','ABC_DRIVER_CELL','MIN_BUF_CELL_AND_PORTS','TAP_CELL_NAME','FILL_CELLS'})


def validate_policy(policy):
    if type(policy) is not dict or set(policy)!={'schemaVersion','requiredRoles','gapSites'} or policy['schemaVersion']!='acg.support-role-policy.v2':
        raise ValueError('invalid policy schema')
    roles=policy['requiredRoles']; gaps=policy['gapSites']
    if type(roles) is not list or len(set(roles))!=len(roles) or not all(type(x) is str and x in ROLES for x in roles) or not BASE.issubset(roles):
        raise ValueError('invalid required roles')
    if gaps is not None and (type(gaps) is not list or any(type(x) is not int or x<0 or x>100000 for x in gaps)):
        raise ValueError('invalid gap sites')
    return frozenset(roles)


def materialize(tech,lef,liberty,policy,overrides=None):
    required=validate_policy(policy)
    if overrides: raise ValueError('external binding overrides forbidden')
    result=resolve_v2(tech,lef,liberty,required)
    roles=result['roles']
    for providers in roles.values():
        for provider in providers:
            for field in ('cell','pin','inputPin'):
                value=provider[field]
                if value is not None and not SAFE.fullmatch(value): raise ValueError('unsafe Make identifier')
    def role(k): return roles[k][0]
    filler=sorted(roles['filler'],key=lambda x:(Decimal(x['widthUm']),x['cell']))
    # The selected site dimension is taken from the same verified tech LEF.
    site=lef_blocks(tech,'SITE')[result['site']]
    sw=Decimal(one(r'(?im)^\s*SIZE\s+([\d.]+)\s+BY\s+[\d.]+\s*;',site,'site width'))
    widths=[int(Decimal(x['widthUm'])/sw) for x in filler]
    gaps=policy['gapSites']; uncovered=[]
    if gaps is not None:
        maxgap=max(gaps,default=0); reachable=bytearray(maxgap+1);reachable[0]=1
        for n in range(1,maxgap+1): reachable[n]=any(n>=w and reachable[n-w] for w in widths)
        uncovered=sorted(set(n for n in gaps if not reachable[n]))
        if uncovered: raise ValueError('filler cannot cover declared gaps: '+','.join(map(str,uncovered)))
    values={'TIEHI_CELL_AND_PORT':role('tie_high')['cell']+' '+role('tie_high')['pin'],
            'TIELO_CELL_AND_PORT':role('tie_low')['cell']+' '+role('tie_low')['pin'],
            'ABC_DRIVER_CELL':role('abc_driver')['cell'],
            'MIN_BUF_CELL_AND_PORTS':' '.join(role('resize_buffer')[k] for k in ('cell','inputPin','pin')),
            'TAP_CELL_NAME':role('well_tap')['cell'],
            'FILL_CELLS':' '.join(x['cell'] for x in filler)}
    mk='# Diagnostic only; include after platform assignments; verify actual consumed values.\n'+''.join('override '+k+' := '+values[k]+'\n' for k in sorted(values))
    result.update({'schemaVersion':'acg.support-role-materialization.v2','policy':policy,'makeBindings':values,
                   'fillerCoverage':{'widthSites':widths,'checkedGaps':gaps,'uncoveredGaps':uncovered,'status':'not_checked' if gaps is None else 'checked_declared_only'},
                   'unresolved':['CTS actual selection and consumption','antenna actual selection and consumption','physical and timing qualification','Make/tool consumption and integration'],
                   'eligibleForFlow':False,'diagnosticOnly':True})
    return result,mk


def verify_consumed(expected, consumed):
    """Fail closed unless a trusted observer captured every final binding exactly.

    This does not itself observe Make or a native tool; the caller must supply
    independently captured values at the relevant consumption boundary.
    """
    if type(expected) is not dict or type(consumed) is not dict or set(expected)!=BINDINGS or set(consumed)!=BINDINGS:
        raise ValueError('incomplete or unexpected consumed bindings')
    mismatch=sorted(k for k in BINDINGS if type(consumed[k]) is not str or consumed[k] != expected[k])
    if mismatch: raise ValueError('hidden or mismatched binding override: '+','.join(mismatch))
    return True

def sha(data): return hashlib.sha256(data).hexdigest()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for flag in ('tech','lef','liberty','policy','output_json','output_make'):
        p.add_argument('--'+flag.replace('_','-'),required=True,type=Path)
    a=p.parse_args()
    paths=[a.tech,a.lef,a.liberty,a.policy,a.output_json,a.output_make]
    if any(not x.is_absolute() for x in paths) or a.output_json.exists() or a.output_make.exists() or a.output_json==a.output_make: p.error('absolute paths and two new outputs required')
    try:
        raw={k:getattr(a,k).read_bytes() for k in ('tech','lef','liberty','policy')}
        obj,mk=materialize(raw['tech'].decode(),raw['lef'].decode(),raw['liberty'].decode(),json.loads(raw['policy']))
        obj['inputs']={k:{'path':str(getattr(a,k)),'resolved':str(getattr(a,k).resolve(strict=True)),'sha256':sha(v)} for k,v in raw.items()}
        source=Path(__file__).resolve(); original=Path(__file__).with_name('support_role_resolver.py').resolve()
        obj['source']={'materializerSha256':sha(source.read_bytes()),'resolverSha256':sha(original.read_bytes())}
        obj['makeSha256']=sha(mk.encode())
        for path,data in ((a.output_make,mk),(a.output_json,json.dumps(obj,indent=2,sort_keys=True)+'\n')):
            with path.open('x') as f: f.write(data)
    except (OSError,ValueError,UnicodeError,TypeError) as e:
        p.exit(2,'materialization failed: '+str(e)+'\n')
    return 0
if __name__=='__main__': raise SystemExit(main())
