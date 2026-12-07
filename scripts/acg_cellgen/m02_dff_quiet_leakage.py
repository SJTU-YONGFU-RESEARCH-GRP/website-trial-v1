"""Measure legal DFF quiet states on the selected PEX, including asserted control and high clock."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import re
import subprocess

from dff_producer import netlist_ports
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from sequential_bridge_contract import quiet_states


def state_id(state):
    return ''.join(k+str(state[k]) for k in sorted(state))


def bench(req,state,alternate):
    pins=req['pins']
    ctrl='R' if req['asyncControl']['kind']=='reset' else 'S'
    forced=int(ctrl=='S')
    ports=netlist_ports(str(checked(req['extractedNetlist'])),req['cellName'])
    if set(ports)!=set(pins.values()) or req['asyncControl']['activeLevel']!='low':
        raise ValueError('Unexpected DFF control or physical pins')
    volts=req['conditions']['vddV']
    if req['modelSection'] is not None:
        raise ValueError('Expected a frozen model entry with included section')
    def source(label,node,initial,edges):
        points=[f'0 {volts*initial:g}']
        last=initial
        for t,level in edges:
            if level!=last:
                points.extend([f'{t}n {last*volts:g}',f'{t+1}n {level*volts:g}'])
            last=level
        return f'V{label} {node} 0 '+('PWL('+' '.join(points)+')' if len(points)>1 else f'{volts*initial:g}')
    # For assertion states capture the opposite Q first, then force the observed output.
    target=state['Q'] if state[ctrl] else 1-forced
    release,clock,close,challenge,assertion=(22,35,44,54,68) if not alternate else (33,51,67,83,103)
    data=source('data',pins['D'],1-target if alternate else target,[(release-6,target),(challenge,state['D'])])
    control=source('async',pins['async'],0,[(release,1),(assertion,state[ctrl])])
    clk=source('clock',pins['CLK'],int(alternate),[(release-12,0),(clock,1),(close,state['C'])])
    condition=req['conditions']
    vectors=' '.join('v('+pins[k]+')' for k in ('D','CLK','async','Q'))
    return '\n'.join(['* M02 steady-state DFF leakage',
        f'.include "{checked(req["modelEntry"])}"',f'.include "{checked(req["extractedNetlist"])}"',
        f'.temp {condition["temperatureC"]}', '.options method=gear maxord=2',
        f'VSUP {pins["VDD"]} 0 {volts}',f'VRET {pins["VSS"]} 0 0',data,control,clk,
        f'Cload {pins["Q"]} {pins["VSS"]} {read(checked(req["timingEvidence"]))["conditions"]["loadFarads"]}',
        'Xcell '+' '.join(ports)+' '+req['cellName'],'.control','set wr_vecnames','set wr_singlescale',
        'set numdgt=17','tran '+('50n' if alternate else '100n')+' 100u','wrdata wave.dat '+vectors+' i(VSUP)',
        'meas tran quiet AVG i(VSUP) FROM=80u TO=90u','quit','.endc','.end',''])


def observed(req,state,folder):
    supply=req['conditions']['vddV']
    ctrl='R' if req['asyncControl']['kind']=='reset' else 'S'
    target=[state[k]*supply for k in ('D','C',ctrl,'Q')]
    wave=folder/'wave.dat'
    with wave.open() as stream:
        expected=['time',*['v('+req['pins'][k].lower()+')' for k in ('D','CLK','async','Q')],'i(vsup)']
        if stream.readline().lower().split()!=expected:
            raise ValueError('Unexpected leakage waveform columns')
        rows=[list(map(float,row.split())) for row in stream]
    if (len(rows)<2 or any(len(row)!=6 or not all(map(math.isfinite,row)) for row in rows)
            or rows[0][0]>1e-9 or rows[-1][0]<99.99e-6
            or any(not 0<b[0]-a[0]<=100.001e-9 for a,b in zip(rows,rows[1:]))):
        raise ValueError('Incomplete leakage waveform')
    window=[row for row in rows if 70e-6<=row[0]<=90e-6]
    if not window or any(abs(v-t)>.1*supply for row in window for v,t in zip(row[1:5],target)):
        raise ValueError('Unexpected terminal state in leakage window')
    native,=re.findall(r'(?im)^quiet\s*=\s*([-+0-9.e]+)',(folder/'simulator.log').read_text())
    watts=-float(native)*supply
    sample=[-row[-1]*supply for row in window]
    if watts<=0 or any(abs(v-watts)>.05*watts for v in sample):
        raise ValueError('Leakage did not settle within 5%')
    return dict(watts=watts,minimumW=min(sample),maximumW=max(sample),deck=ref(folder/'bench.sp'),
                log=ref(folder/'simulator.log'),wave=ref(wave))


def run(publication,out,selection):
    req=read(publication/'request.json')
    release=read(publication/'published-check.json')
    if (read(checked(release['characterization']))['request']['sha256']!=ref(publication/'request.json')['sha256']
            or not release['inputLoadPf']):
        raise ValueError('Different published DFF request')
    checked(release['liberty'])
    for source in [req['gds'], req['extractionEvidence'], *req['models']]:
        checked(source)
    states={state_id(s):s for s in quiet_states('rising_'+req['asyncControl']['kind']+'_dff',0)}
    if selection and not set(selection)<=states.keys():
        raise ValueError('Illegal quiet state: '+str(sorted(set(selection)-states.keys())))
    out.mkdir(parents=True,exist_ok=True)
    identity=dict(publication=ref(publication/'published-check.json'),request=ref(publication/'request.json'),
                  protocol=ref(Path(__file__).resolve()))
    with (out/'measure.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        index=out/'leakage.json'
        prior=read(index) if index.exists() else None
        if prior and prior['inputs']!=identity:
            raise ValueError('Leakage output belongs to a different publication or protocol')
        rows={}
        for name in sorted(set(selection or states)|set(prior['states'] if prior else [])):
            state=states[name]
            cases={}
            for label in ('direct','alternate'):
                folder=out/name/label
                folder.mkdir(parents=True,exist_ok=True)
                text=bench(req,state,label=='alternate')
                deck=folder/'bench.sp'
                receipt=folder/'capture.json'
                if deck.exists() and deck.read_text()!=text:
                    raise ValueError('Different archived leakage stimulus')
                if not receipt.exists():
                    deck.write_text(text)
                    with (folder/'simulator.log').open('w') as f:
                        subprocess.run([checked(req['ngspice']),'-b',deck.name],cwd=folder,check=True,timeout=180,
                            stdout=f,stderr=subprocess.STDOUT,env=dict(os.environ,HOME=str(folder),
                            SPICE_SCRIPTS=str(checked(req['spinit']).parent),OMP_NUM_THREADS='1'))
                item=observed(req,state,folder)
                if receipt.exists() and read(receipt)!=item:
                    raise ValueError('Leakage capture changed')
                save(receipt,item)
                cases[label]=item
            left,right=[item['watts'] for item in cases.values()]
            ratio=abs(left-right)/max(left,right)
            if ratio>.05:
                raise ValueError('Quiet-state preparations disagree')
            rows[name]=dict(cases=cases,relativeDifference=ratio,state=state)
            if prior and name in prior['states'] and prior['states'][name]!=rows[name]:
                raise ValueError('Published quiet-state result changed')
            save(index,dict(inputs=identity,states={**(prior['states'] if prior else {}),**rows},
                 missing=sorted(set(states)-set(rows)-set(prior['states'] if prior else {}))))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('publication',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--state',action='append')
    args=p.parse_args()
    run(args.publication.resolve(),args.output.resolve(),args.state)
