"""Construct diagnostic NAND2_2 replay grids from one actual native v2 export.
No geometry/PV/arrangement control is implied. Refuses other cell/device shapes.
"""
import argparse, copy, json, math
from collections import Counter, defaultdict
from pathlib import Path

def grid_hash(grid):
    text=json.dumps(grid,sort_keys=True,separators=(',',':'),ensure_ascii=False)
    value=14695981039346656037
    for b in text.encode(): value=((value^b)*1099511628211)&((1<<64)-1)
    return f'{value:016x}'

def build(base, order):
    if order not in ('AABB','ABAB') or base.get('cell_name')!='sky130_fd_sc_hd__nand2_2':raise ValueError('unsupported order or cell')
    if base.get('placement_hash')!=grid_hash(base['grid']):raise ValueError('base grid hash mismatch')
    ident=json.loads(base['source_identity_v2'])
    if ident.get('schema')!='placement-source-identity-v2' or ident.get('cell')!=base['cell_name']:raise ValueError('source identity mismatch')
    devices=[json.loads(x) for x in ident['devices']];byname={d['name']:d for d in devices}
    if len(devices)!=8 or len(byname)!=8:raise ValueError('source devices ambiguous')
    expected={0:('sky130_fd_pr__nfet_01v8','VSS','SVT',650.),1:('sky130_fd_pr__pfet_01v8_hvt','VDD','HVT',1000.)}
    for d in devices:
        model,body,vt,width=expected[d['type']]
        if (d['model_token'],d['body'],d['body_token'],d['vt'],d['width'],d['length'])!=(model,body,body,vt,width,150.) or d['gate'] not in ('A','B'):raise ValueError('source model/body/geometry unsupported')
    row=base['grid']['rows'][0]
    if base['grid']['row_count']!=1:raise ValueError('one row required')
    grouped=defaultdict(list)
    for polarity,typ in (('nmos',0),('pmos',1)):
        for f in row[polarity]:
            if f['name']=='dummy':continue
            d=byname.get(f['name'])
            if not d or d['type']!=typ or f['gate']!=d['gate'] or f['vt']!=d['vt'] or {f['left'],f['right']}!={d['source'],d['drain']} or f['nfin']!=1:raise ValueError('finger differs from exact source')
            grouped[f['name']].append(copy.deepcopy(f))
    for name,d in byname.items():
        fs=grouped[name]
        if len(fs)!=(1 if d['type']==0 else 2) or not math.isclose(sum(f['width'] for f in fs),d['width'],abs_tol=1e-7):raise ValueError('finger count or width mismatch')
    pools={(t,g):sorted(d['name'] for d in devices if d['type']==t and d['gate']==g) for t in (0,1) for g in ('A','B')}
    if any(len(v)!=2 for v in pools.values()):raise ValueError('requires two devices per gate and polarity')
    dummy={'gate':'dummy','left':'dummy','name':'dummy','nfin':0,'right':'dummy','vt':'SVT','width':0.0}
    result=copy.deepcopy(base); n=[];p=[]
    for gate in order:
        ni=pools[0,gate].pop(0); pi=pools[1,gate].pop(0)
        n += [grouped[ni][0],copy.deepcopy(dummy)]
        for f in grouped[pi]:
            if p and p[-1]['right'] != f['left']:
                f['left'],f['right']=f['right'],f['left']
            if p and p[-1]['right'] != f['left']:raise ValueError('incompatible PMOS diffusion join')
            p.append(f)
    result['grid']={'cell_width':len(n),'row_count':1,'rows':[{'width':len(n),'nmos':n,'pmos':p}]}
    result['placement_hash']=grid_hash(result['grid']);result['parent_placement_hash']=base['placement_hash']
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('base');p.add_argument('output');p.add_argument('--order',required=True,choices=('AABB','ABAB'));a=p.parse_args();out=Path(a.output)
    if out.exists():raise ValueError('output already exists')
    out.write_text(json.dumps(build(json.loads(Path(a.base).read_text()),a.order),indent=2)+'\n')
if __name__=='__main__':main()
