"""Resolve six signal roles on exact measured views, plus physical roles when available."""
import argparse
from decimal import Decimal
from pathlib import Path
import re

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_bind_measured_supplies import bind
from support_role_materializer_v2 import resolve_v2
from support_role_resolver import lef_blocks
from m02_support_macro_equivalence import check_macro


def rail(pin,width,center):
    lo,hi=center-Decimal('0.07'),center+Decimal('0.07')
    layers=list(re.finditer(r'(?m)^\s*LAYER\s+(\w+)\s*;',pin))
    for i,layer in enumerate(layers):
        if layer[1]!='met1': continue
        body=pin[layer.end():layers[i+1].start() if i+1<len(layers) else len(pin)]
        spans=[]
        for kind,data in re.findall(r'\b(RECT|POLYGON)\s+([-+.\d\s]+);',body):
            values=list(map(Decimal,data.split()))
            if kind=='RECT' and len(values)==4:
                left,bottom,right,top=values
                if (left,bottom,right,top)==(0,lo,width,hi):
                    return pin
            elif kind=='POLYGON' and len(values)==8:
                pts=list(zip(values[::2],values[1::2]))
                xs,ys=set(values[::2]),set(values[1::2])
                if len(xs)!=2 or len(ys)!=2 or len(set(pts))!=4: continue
                if any((a==c)==(b==d) for (a,b),(c,d) in zip(pts,pts[1:]+pts[:1])): continue
                left,bottom,right,top=min(xs),min(ys),max(xs),max(ys)
            else:
                continue
            if bottom<=lo and top>=hi:
                spans.append((left,right))
        covered=Decimal(0)
        for left,right in sorted(spans):
            if left>covered: break
            covered=max(right,covered)
        if covered>=width:
            return pin[:layer.end()]+f'\n      RECT 0 {lo} {width} {hi} ;'+pin[layer.end():]
    raise ValueError('Met1 does not cover the complete requested rail')


def build(library,request,out,physical=None):
    out.mkdir(exist_ok=True,parents=True)
    bind(library,out/'supply')
    req=read(request)
    manifest=read(library/'export/library-manifest.json')
    if manifest['outputs']['lef']!=req['branches']['treatment']['lef']:
        raise ValueError('Different candidate')
    names={i['function']:i['actualMaster'] for i in read(library/'receipt.json')['preparation']['items']}
    source=manifest['outputs']['lef']
    if physical:
        proof=read(physical)
        if proof['source']!=ref(library/'export/library-manifest.json') and proof['source']['sha256']!=ref(library/'export/library-manifest.json')['sha256']:
            raise ValueError('Different physical support source')
        source=proof['lef']
    lef=checked(source).read_text()
    roles={'BUF':['abc_driver:Y','resize_buffer:Y','cts_buffer:Y'],'INV':['cts_inverter:Y'],'TIEHI':['tie_high:HI'],'TIELO':['tie_low:LO']}
    geometry_checks = {}
    for function,declarations in roles.items():
        name=names[function]
        macro=lef_blocks(lef,'MACRO')[name]
        new=macro
        width,height=map(Decimal,re.search(r'\bSIZE\s+([\d.]+) BY ([\d.]+) ;',macro).groups())
        for pin,y in [('VDD',height),('VSS',Decimal(0))]:
            body=lef_blocks(macro,'PIN')[pin]
            if new.count(body)!=1: raise ValueError('Ambiguous LEF pin')
            new=new.replace(body,rail(body,width,y),1)
        if lef.count(macro)!=1: raise ValueError('Ambiguous LEF macro')
        lef=lef.replace(macro,'\n PROPERTY ACG_SUPPORT_ROLE "'+','.join(declarations)+'" ;\n PROPERTY ACG_RAILS "VDD,VSS,met1" ;'+new,1)
        selected = lef_blocks(lef,'MACRO')[name]
        geometry_checks[name] = check_macro(macro,selected,declarations)
    lib=checked(read(out/'supply/binding.json')['output'])
    # The frozen role reader expects the output function on its own line.
    liberty=lib.read_text()
    for pin in ('HI','LO'):
        pattern=rf'(\bpin\s*\(\s*{pin}\s*\)\s*\{{\s*direction\s*:\s*output\s*;)[ \t]+(?=function\s*:)'
        liberty=re.sub(pattern,r'\1\n    ',liberty)
    lib=out/'roles.lib'
    lib.write_text(liberty)
    required={v.split(':')[0] for values in roles.values() for v in values}
    if physical: required.update(('well_tap','filler'))
    resolved=resolve_v2(checked(req['policies']['technologyLef']).read_text(),lef,lib.read_text(),required)
    target=out/'roles.lef'
    target.write_text(lef)
    save(out/'rail-geometry.json',dict(source=source,derived=ref(target),checks=geometry_checks))
    save(out/'roles.json',dict(source=source,lef=ref(target),liberty=ref(lib),resolved=resolved['roles'],
         missing=sorted(set(read(checked(req['policies']['rolePolicy']))['requiredRoles'])-required),
         commonGds=proof['commonGds'] if physical else manifest['outputs']['commonGds'],eligible=False))
    print(sorted(required))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('library','request','out'): p.add_argument(name,type=Path)
    p.add_argument('--physical',type=Path)
    a=p.parse_args()
    build(a.library.resolve(),a.request.resolve(),a.out.resolve(),a.physical)
