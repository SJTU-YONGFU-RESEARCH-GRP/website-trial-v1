"""Write a candidate antenna Liberty cell from correlated AC and charge measurements."""
import argparse
import json
import math
from pathlib import Path
import re

from research_admission import checked, read_json
from support_role_resolver import lib_groups
from pex_kpex import frozen


def measured_cell(plan, bare, distributed):
    if bare['physicalViews']!=distributed['physicalViews'] or bare['condition']!=distributed['condition']:
        raise ValueError('Junction and distributed measurements must use identical views and conditions')
    if bare['inputs']!=distributed['inputs'] or bare['biasV']!=distributed['biasV'] or bare['biasV']!=[i/10 for i in range(19)]:
        raise ValueError('Different simulator, model inputs or bias sweep')
    view=read_json(distributed['physicalViews'])
    for receipt in (bare,distributed):
        for key in ('gds','extraction','master'):
            if view[key]!=receipt[key]:raise ValueError('Measurement source differs: '+key)
        log=checked(receipt['log']).read_text()
        samples=receipt['capFf'] if 'capFf' in receipt else receipt['junctionCapFf']
        for i,value in enumerate(samples):
            logged,=re.findall(r'(?im)^real\(cap'+str(i)+r'\)\s*=\s*([-+.\de]+)',log)
            if not math.isclose(float(logged)*1e15,value,rel_tol=1e-12):
                raise ValueError('Capacitance differs from native AC output')
        for name,metric,sign in [('qup','chargeRiseFf',-1),('qdown','chargeFallFf',1)]:
            logged,=re.findall(r'(?im)^'+name+r'\s*=\s*([-+.\de]+)',log)
            if not math.isclose(float(logged)*sign*1e15/1.8,receipt[metric],rel_tol=1e-12):
                raise ValueError('Capacitance differs from native charge integration')
        for ref in [*receipt['inputs'],receipt['gds'],receipt['extraction'],receipt['deck'],receipt['log']]:
            checked(ref)
    network=distributed['distributedRc']
    for key in ('raw','worker','klayout','log'):checked(network[key])
    junction_curve=bare.get('capFf',bare.get('junctionCapFf',[]))
    if len(junction_curve)!=len(distributed['capFf']):
        raise ValueError('Missing junction measurements')
    for junction,pin in zip(junction_curve,distributed['capFf']):
        if not math.isclose(junction+network['inputCouplingFf'],pin,rel_tol=1e-5):
            raise ValueError('Input capacitance differs from junction plus extracted conductor coupling')
    curve=distributed['capFf']
    if len(curve)!=19 or not all(math.isfinite(v) and v>0 for v in curve):
        raise ValueError('Incomplete capacitance sweep')
    rise,fall=distributed['chargeRiseFf'],distributed['chargeFallFf']
    mean=sum((a+b)/2 for a,b in zip(curve,curve[1:]))/18
    if not all(math.isclose(v,mean,rel_tol=0.01) for v in (rise,fall)):
        raise ValueError('Full swing charge disagrees with integrated AC data')
    selected=checked(plan['branches']['treatment']['liberty']).read_text()
    if re.findall(r'capacitive_load_unit\s*\(([^)]+)\)\s*;',selected)!=['1, pf']:
        raise ValueError('Expected candidate library with 1 pF capacitance unit')
    master=view['master']
    source=checked(view['liberty']).read_text()
    if lib_groups(source,'cell')[master].split()!=lib_groups(selected,'cell')[master].split():
        raise ValueError('Selected candidate antenna differs from source')
    def pin(match):
        return (match[1]+f' capacitance : {(rise+fall)/2000:.12g}; rise_capacitance : {rise/1000:.12g};'
                +f' fall_capacitance : {fall/1000:.12g}; }}')
    measured,count=re.subn(r'(pin \(DIODE\) \{ direction : input;) \}',pin,source)
    if count!=1:raise ValueError('Unique uncharacterized antenna pin required')
    return measured,view,rise,fall


def verify_selected(binding_ref,plan,condition):
    from common_gds_assembly import parse,scale_structure
    binding=read_json(binding_ref)
    inputs=binding['inputs']
    bare,rc=read_json(inputs['bare']),read_json(inputs['distributed'])
    wanted={'processCorner':rc['condition']['process'],'vddV':rc['condition']['vddV'],
            'vssV':rc['condition']['vssV'],'temperatureC':rc['condition']['temperatureC']}
    if condition!=wanted or wanted!={'processCorner':'tt','temperatureC':25,'vddV':1.8,'vssV':0}:
        raise ValueError('Antenna measurement condition differs')
    measured,view,rise,fall=measured_cell(read_json(inputs['plan']),bare,rc)
    name=view['master']
    if measured!=checked(binding['measured']).read_text() or binding['source']!=view['liberty'] or binding['master']!=name:
        raise ValueError('Antenna measurement binding differs')
    lef=checked(plan['branches']['treatment']['lef']).read_text()
    from support_role_resolver import lef_blocks
    macros=lef_blocks(lef,'MACRO')
    if name not in macros or macros[name].split()!=lef_blocks(checked(view['lef']).read_text(),'MACRO')[name].split():
        raise ValueError('Different selected antenna LEF')
    lib=checked(plan['branches']['treatment']['liberty']).read_text()
    if (lib_groups(lib,'cell')[name].split()!=lib_groups(measured,'cell')[name].split() or
            re.findall(r'capacitive_load_unit\s*\(([^)]+)\)\s*;',lib)!=['1, pf']):
        raise ValueError('Different selected antenna Liberty or units')
    _,source,src_grid,_=parse(checked(view['gds']).read_bytes())
    _,combined,grid,_=parse(checked(plan['common']['gds']).read_bytes())
    factor=src_grid/grid
    if set(source)!={name} or factor<1 or factor!=int(factor) or combined[name]!=scale_structure(source[name],int(factor)):
        raise ValueError('Different selected antenna junction layout')
    ac=sum((a+b)/2 for a,b in zip(rc['capFf'],rc['capFf'][1:]))/18
    return dict(masters=[name],metricCount=2,maxRelativeDifference=max(abs(v-ac)/((v+ac)/2) for v in (rise,fall)),
                riseFf=rise,fallFf=fall,condition=condition,binding=binding_ref,
                scope='Extracted antenna input capacitance at recorded TT and supply only')


def bind(plan,bare,distributed,output):
    measured,view,rise,fall=measured_cell(plan,bare,distributed)
    master=view['master']
    output.mkdir(exist_ok=True,parents=True)
    path=output/'antenna-cell.lib'
    path.write_text(measured)
    return dict(master=master,source=view['liberty'],measured=frozen(path),riseFf=rise,fallFf=fall,
                effectiveFf=(rise+fall)/2,method='Full-swing charge divided by 1.8 V, mean of both directions',
                scope='Candidate antenna pin only; KPEX analytical RC and TT, 25 C, ideal supplies')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('plan','bare','distributed','output'):parser.add_argument(key,type=Path)
    args=parser.parse_args()
    inputs={k:frozen(getattr(args,k)) for k in ('plan','bare','distributed')}
    proof=bind(*(read_json(r) for r in inputs.values()),args.output)
    (args.output/'binding.json').write_text(json.dumps(dict(inputs=inputs,**proof),indent=2)+'\n')
    print(proof['master'],proof['effectiveFf'])
