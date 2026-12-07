"""Measure the selected antenna junction using the SKY130 TT diode and native extraction."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import sys
from pex_kpex import spice_number

import pya
from research_admission import checked, read_json


def reference(path):
    path = path.resolve(strict=True)
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def geometry(view):
    layout = pya.Layout()
    layout.read(str(checked(view['gds'])))
    top, = layout.top_cells()
    def polygons(layer, purpose):
        return pya.Region(top.begin_shapes_rec(layout.layer(layer,purpose))).merged()
    junction = (polygons(65,20) & polygons(93,44)) - polygons(64,20)
    area = junction.area() * layout.dbu**2
    perimeter = junction.perimeter() * layout.dbu
    db = pya.LayoutVsSchematic()
    db.read(str(checked(view['extraction'])))
    pair, = db.xref().each_circuit_pair()
    circuit = db.netlist().top_circuit()
    device, = circuit.each_device()
    cls = device.device_class()
    terminals = {t.name:device.net_for_terminal(t.id()).name for t in cls.terminal_definitions()}
    if (view['master'] != top.name or circuit.name != top.name or pair.status() != db.xref().Match or
            cls.name != 'sky130_fd_pr__diode_pw2nd_05v5' or terminals != {'A':'VSS','C':'DIODE'} or
            not math.isclose(area,device.parameter('A'),rel_tol=1e-10) or
            not math.isclose(perimeter,device.parameter('P'),rel_tol=1e-10) or min(area,perimeter)<=0):
        raise ValueError('Junction layout, terminals or extracted device differs')
    return cls.name,area,perimeter


def extracted_fixture(view, model, area, perimeter, klayout, output):
    # The device-only LVS ports omit the separately labelled well supply.
    db=pya.LayoutVsSchematic()
    db.read(str(checked(view['extraction'])))
    circuit=db.netlist().top_circuit()
    well=db.shapes_of_net(circuit.net_by_name('VDD'),db.layer_by_name('l5'),True).merged()
    if well.is_empty():
        raise ValueError('Missing extracted VDD well')
    layout=pya.Layout()
    layout.read(str(checked(view['gds'])))
    top,=layout.top_cells()
    if not (well ^ pya.Region(top.begin_shapes_rec(layout.layer(64,20)))).is_empty():
        raise ValueError('Different VDD well geometry')
    raw=output/'extracted.rc.spice'
    worker=Path(__file__).with_name('pex_kpex.py').resolve()
    command=[sys.executable,str(worker),'--kpex-worker','VSS','extract','--pdk','sky130A','--2.5D',
             '--mode','RC','--blackbox','y','--threads','1','--gds',str(checked(view['gds'])),
             '--cell',view['master'],'--out_dir',str((output/'native').resolve()),'--out_spice',str(raw.resolve()),'--check','y']
    with (output/'extraction.log').open('w') as log:
        subprocess.run(command,env={**os.environ,'KPEX_KLAYOUT_EXE':str(klayout.resolve())},
                       check=True,timeout=60,stdout=log,stderr=subprocess.STDOUT)
    ports=['VSS','DIODE','sky130_gnd']
    lines=[line for line in raw.read_text().splitlines() if line.strip() and not line.startswith('*')]
    header=lines[0].split()
    if header[:2]!=['.SUBCKT',view['master']] or sorted(header[2:])!=sorted(ports) or lines[-1].split()!=['.ENDS',view['master']]:
        raise ValueError('Unexpected KPEX interface')
    devices=[]; resistors=[]; caps=[]
    for line in lines[1:-1]:
        fields=line.split()
        if fields[0].startswith('X'):
            devices.append(fields)
        elif fields[0].startswith(('R','C')) and len(fields)==4:
            row=(fields[1],fields[2],spice_number(fields[3]))
            (resistors if fields[0][0]=='R' else caps).append(row)
        else:
            raise ValueError('Unexpected extracted netlist line')
    diode,=devices
    if diode[1:4]!=['VSS','DIODE',model] or len(diode)!=6:
        raise ValueError('Different distributed diode')
    dims={k:float(v) for k,v in (item.split('=') for item in diode[4:])}
    if not math.isclose(dims['area'],area) or not math.isclose(dims['perim'],perimeter):
        raise ValueError('Different distributed junction geometry')
    # Determine independent conductor networks before measuring input coupling.
    owner={}
    for port in ports+['VDD']:
        pending=[port];seen=set()
        while pending:
            node=pending.pop()
            if node in seen:continue
            seen.add(node)
            if node in owner:raise ValueError('Shorted extracted terminals')
            owner[node]=port
            for a,b,_ in resistors:
                if a==node:pending.append(b)
                if b==node:pending.append(a)
    if not any('VDD' in (a,b) for a,b,_ in resistors) or not caps:
        raise ValueError('Missing extracted supply or coupling')
    coupling=sum(c for a,b,c in caps if (owner[a]=='DIODE')!=(owner[b]=='DIODE'))*1e15
    if not coupling>0:raise ValueError('No input coupling')
    lines[0]=' '.join([*header[:2],*ports,'VDD'])
    return lines,coupling,dict(raw=reference(raw),command=command,worker=reference(worker),
        klayout=reference(klayout),log=reference(output/'extraction.log'),r=len(resistors),c=len(caps),
        substrate='VSS',groundPlane='sky130_gnd',wellSupply='VDD',inputCouplingFf=coupling)


def measure(view_path, models, binary, output, klayout=None):
    view_ref = reference(view_path)
    view = read_json(view_ref)
    model,area,perimeter = geometry(view)
    library = models/'sky130.lib.spice'
    section, = re.findall(r'(?ims)^\.lib tt\s*$(.*?)^\.endl tt\s*$',library.read_text())
    inputs = [library,models.parent/'spinit']
    for name in re.findall(r'(?im)^\.include\s+(\S+)\s*$',section):
        file = models/name
        if re.search(r'(?im)^\s*\.(?:include|lib)\s',file.read_text()):
            raise ValueError('Nested model reference requires closure verification')
        inputs.append(file)
    refs = list(map(reference,inputs+[binary]))
    output.mkdir(parents=True,exist_ok=True)
    device = f'{model} area={area:.12g} perim={perimeter:.12g}'
    lines = ['M02 antenna junction load',f'.lib "{library.resolve()}" tt','.temp 25']
    extraction=None
    if klayout:
        fixture,coupling,extraction=extracted_fixture(view,model,area,perimeter,klayout,output)
        lines+=fixture+['Vrail rail 0 1.8']
        def instance(label,node):return f'X{label} 0 {node} 0 rail '+view['master']
    else:
        def instance(label,node):return f'X{label} 0 {node} '+device
    count = 19
    for i in range(count):
        lines += [instance(i,f'n{i}'), f'V{i} n{i} 0 DC {i/10:g} AC 1']
    lines += [instance('t','t'), 'Vt t 0 PWL(0 0 1n 0 11n 1.8 13n 1.8 23n 0 24n 0)',
              '.control','set numdgt=14','ac lin 1 1Meg 1Meg']
    for i in range(count):
        lines += [f'let cap{i} = -imag(i(v{i}))/(2*pi*frequency)',f'print real(cap{i})']
    lines += ['tran 5p 24n','meas tran qup integ i(vt) from=1n to=11n',
              'meas tran qdown integ i(vt) from=13n to=23n','quit','.endc','.end']
    deck = output/'junction.sp'
    deck.write_text('\n'.join(lines)+'\n')
    with tempfile.TemporaryDirectory() as work:
        (Path(work)/'.spiceinit').write_bytes(checked(refs[1]).read_bytes())
        result = subprocess.run([str(checked(refs[-1])),'-b',str(deck.resolve())],capture_output=True,
                                cwd=work,env={**os.environ,'HOME':work,'LC_ALL':'C'},text=True,timeout=30)
    log = result.stdout+'\n'+result.stderr
    (output/'ngspice.log').write_text(log)
    if result.returncode or re.search(r'(?im)^\s*(fatal|error)\b',log):
        raise ValueError('Simulation failed')
    def number(label):
        value, = re.findall(r'(?im)^'+re.escape(label)+r'\s*=\s*([-+.\de]+)',log)
        return float(value)
    curve = [number(f'real(cap{i})')*1e15 for i in range(count)]
    if not all(math.isfinite(c) and c>0 for c in curve) or not all(a>b for a,b in zip(curve,curve[1:])):
        raise ValueError('Invalid reverse-bias capacitance')
    ac = sum((a+b)/2 for a,b in zip(curve,curve[1:]))/(count-1)
    up,down = [-number('qup')*1e15/1.8,number('qdown')*1e15/1.8]
    if any(not math.isclose(ac,v,rel_tol=0.01) for v in [up,down]):
        raise ValueError('Integrated AC and transient charge differ')
    for binding in refs+[view_ref,view['gds'],view['extraction']]:
        checked(binding)
    receipt = dict(master=view['master'],physicalViews=view_ref,gds=view['gds'],extraction=view['extraction'],
        model=model,areaUm2=area,perimeterUm=perimeter,inputs=refs,deck=reference(deck),
        log=reference(output/'ngspice.log'),condition=dict(process='tt',temperatureC=25,vssV=0,vddV=1.8,frequencyHz=1e6),
        biasV=[i/10 for i in range(count)],capFf=curve,meanAcFf=ac,chargeRiseFf=up,chargeFallFf=down,
        distributedRc=extraction,scope=('KPEX analytical RC plus extracted junction; ideal supplies' if extraction else
                                     'Junction contribution only; metal and contact parasitics excluded'))
    (output/'measurement.json').write_text(json.dumps(receipt,indent=2)+'\n')
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('view','models','binary','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--klayout',type=Path,help='Run KPEX distributed RC using this KLayout launcher')
    args=parser.parse_args()
    result=measure(args.view,args.models,args.binary,args.output,args.klayout)
    print(result['master'],result['meanAcFf'],result['chargeRiseFf'],result['chargeFallFf'])
