"""Recover BUF/INV supply metadata from extracted resistor connectivity and LEF pins."""
import argparse
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import re

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from support_role_resolver import attr, lef_blocks, lib_groups


def verify_topology(netlist, master, function):
    lines = [line.split() for line in netlist.splitlines() if line.strip()]
    header, = [line for line in lines if line[0].upper()=='.SUBCKT']
    if header[1]!=master or sorted(header[2:])!=['A','VDD','VSS','Y']:
        raise ValueError('Extracted terminal interface differs')
    net = defaultdict(set)
    devices = []
    for row in lines:
        if row[0].startswith('Rext_'):
            if len(row)!=4 or not Decimal(row[3]).is_finite() or Decimal(row[3])<=0:
                raise ValueError('Invalid extracted resistor')
            a,b=row[1:3]
            net[a].add(b)
            net[b].add(a)
        elif row[0].startswith(('X','M')):
            if len(row)<6 or row[5] not in ('sky130_fd_pr__pfet_01v8_hvt','sky130_fd_pr__nfet_01v8'):
                raise ValueError('Unexpected extracted device')
            devices.append(row[1:6])
    components = {}
    for start in set(net)|{v for row in devices for v in row[:4]}:
        if start in components:
            continue
        components[start]=start
        stack=[start]
        while stack:
            for node in net[stack.pop()]:
                if node not in components:
                    components[node]=start
                    stack.append(node)
    ports={name:components[name] for name in ('A','Y','VDD','VSS')}
    if len(set(ports.values()))!=4:
        raise ValueError('External pins shorted')
    stages=defaultdict(set)
    for drain,gate,source,body,model in devices:
        rail=ports['VDD' if 'pfet' in model else 'VSS']
        ends={components[drain],components[source]}
        if components[body]!=rail or len(ends)!=2 or rail not in ends:
            raise ValueError('Transistor body or source rail mismatch')
        stages[components[gate],(ends-{rail}).pop()].add(model)
    if any(len(models)!=2 for models in stages.values()):
        raise ValueError('Incomplete inverter stage')
    if function=='INV':
        valid=set(stages)=={(ports['A'],ports['Y'])}
    else:
        mids={v for k,v in stages if k==ports['A']}-set(ports.values())
        valid=len(mids)==1 and set(stages)=={(ports['A'],next(iter(mids))),(next(iter(mids)),ports['Y'])}
    if not valid:
        raise ValueError('Extracted logic differs from declared function')
    return len(devices)


def annotated_body(body, name, macro, netlist):
    signals=lib_groups(body,'pin')
    if set(signals)!={'A','Y'} or lib_groups(body,'pg_pin'):
        raise ValueError('Unexpected Liberty pin or function')
    function={'!A':'INV','A':'BUF'}.get(attr(signals['Y'],'function'))
    if not function:
        raise ValueError('Unexpected Liberty logic function')
    devices=verify_topology(netlist,name,function)
    pins=lef_blocks(macro,'PIN')
    for pin,role in [('VDD','POWER'),('VSS','GROUND')]:
        if re.findall(r'\bUSE\s+(\w+)\s*;',pins[pin])!=[role] or re.findall(r'\bDIRECTION\s+(\w+)\s*;',pins[pin])!=['INOUT']:
            raise ValueError('Power pin differs in selected LEF')
    added='\n    pg_pin (VDD) {\n      pg_type : primary_power;\n    }\n    pg_pin (VSS) {\n      pg_type : primary_ground;\n    }'
    return added+body, function, devices


def bind(library,out):
    manifest=read(library/'export/library-manifest.json')
    source=checked(manifest['outputs']['liberty'])
    raw=source.read_text()
    lef=lef_blocks(checked(manifest['outputs']['lef']).read_text(),'MACRO')
    names={i['function']:i['actualMaster'] for i in read(library/'receipt.json')['preparation']['items']}
    evidence={}
    for function in ('INV','BUF'):
        name=names[function]
        cell,=[c for c in manifest['selection']['cells'] if c['masterName']==name]
        net=cell['evidence']['extractedNetlist']
        body=lib_groups(raw,'cell')[name]
        updated, logic, devices=annotated_body(body,name,lef[name],checked(net).read_text())
        if logic!=function or raw.count(body)!=1:
            raise ValueError('Declared function differs or Liberty body is ambiguous')
        raw=raw.replace(body,updated,1)
        evidence[name]=dict(function=function,transistors=devices,extracted=net,lef=cell['lef'])
    out.mkdir(exist_ok=True,parents=True)
    target=out/'measured-supplies.lib'
    target.write_text(raw)
    save(out/'binding.json',dict(source=ref(source),output=ref(target),cells=evidence,eligible=False))
    print(names['BUF'],names['INV'],'verified')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('library',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    bind(a.library.resolve(),a.out.resolve())
