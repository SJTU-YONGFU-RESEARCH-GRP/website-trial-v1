"""Measure input charge of the selected PEX DFF with a quiet output and compare two transient steps."""
import argparse
import math
import os
from pathlib import Path
import re
import subprocess
import fcntl

from dff_producer import crossings, netlist_ports, require, verify
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import save
from sequential_latch_capacitance_v1 import difference, integral, window


def deck(request,role,step_ps):
    pins=request['pins']
    supply=request['conditions']['vddV']
    policy=load(request['timingEvidence'])['conditions']
    require(request['conditions']==dict(corner='tt',temperatureC=25,vddV=1.8) and policy['fullRampSeconds']==20e-12
            and request['asyncControl']['activeLevel']=='low','Unsupported DFF charge domain')
    forced=int(request['asyncControl']['kind']=='set')
    levels=dict(D=forced,CLK=0,**{'async':1})
    initial=levels[role]
    lines=['* quiet-Q input charge at the selected PEX coordinate',
           f'.include "{request["modelEntry"]["path"]}"',f'.include "{request["extractedNetlist"]["path"]}"',
           '.temp 25','.options method=gear maxord=2',f'Vdd {pins["VDD"]} 0 {supply}',f'Vss {pins["VSS"]} 0 0']
    for name,level in levels.items():
        first=0 if name=='async' else level
        points=f'0 {first*supply} 990p {first*supply} 1010p {level*supply}'
        if name==role:
            points+=f' 3990p {level*supply} 4010p {(1-level)*supply} 7990p {(1-level)*supply} 8010p {level*supply}'
        lines.append(f'V{name} {pins[name]} 0 PWL({points})')
    ports=netlist_ports(request['extractedNetlist']['path'],request['cellName'])
    require(set(ports)==set(pins.values()) and len(ports)==6,'PEX pins differ')
    lines.extend([f'Xdut {" ".join(ports)} {request["cellName"]}',f'Cl {pins["Q"]} 0 {policy["loadFarads"]}',
                  '.control','set wr_singlescale','set numdgt=17',f'tran {step_ps}p 11n 0 {step_ps}p',
                  f'wrdata wave.dat v({pins[role]}) i(V{role}) v({pins["Q"]})'])
    for idx,center in enumerate([4,8]):
        lines.append(f'meas tran charge{idx} integ i(V{role}) from={center-0.5}n to={center+1.5}n')
    return '\n'.join(lines+['quit','.endc','.end','']),initial


def run(request,role,step,out):
    body,_=deck(request,role,step)
    out.mkdir()
    net=out/'bench.cir'
    net.write_text(body)
    with (out/'ngspice.log').open('w') as f:
        subprocess.run([request['ngspice']['path'],'-b',net.name],cwd=out,check=True,timeout=120,
                       env=dict(os.environ,HOME=str(out),SPICE_SCRIPTS=str(Path(request['spinit']['path']).parent),
                                OMP_NUM_THREADS='1'),stdout=f,stderr=subprocess.STDOUT)
    return replay(request,role,step,out)


def replay(request,role,step,out):
    body,initial=deck(request,role,step)
    net=out/'bench.cir'
    require(net.read_text()==body,'Stored input charge deck differs')
    waveform=out/'wave.dat'
    rows=[list(map(float,line.split())) for line in waveform.read_text().splitlines()]
    require(all(len(r)==4 and all(math.isfinite(v) for v in r) for r in rows),'Invalid input charge waveform')
    forced=request['asyncControl']['kind']=='set'
    supply=request['conditions']['vddV']
    require(all(abs(r[3]-supply*forced)<supply*.1 for r in rows if r[0]>=2.5e-9),'Q was not quiet')
    measurements={}
    def segment(lo,hi):
        return window(rows,lo*1e-9,hi*1e-9,step*1.001e-12)
    for idx,center in enumerate([4,8]):
        up=bool(idx)==bool(initial)
        data=segment(center-.5,center+1.5)
        cross,=crossings(data,1,supply/2,up)
        require(abs(cross-center*1e-9)<1e-14 and not crossings(data,1,supply/2,not up),'Wrong input stimulus')
        baselines=[]
        for a,b in [(center-.9,center-.6),(center+1.6,center+1.9)]:
            sample=segment(a,b)
            baselines.append(integral(sample,2)/(sample[-1][0]-sample[0][0]))
        saved=integral(data,2)
        native,=re.findall(r'^charge'+str(idx)+r'\s*=\s*([-+\d.eE]+)',(out/'ngspice.log').read_text(),re.M)
        raw=float(native)
        require(difference(saved,raw)<.01,'Native and saved input charge integrals disagree')
        charge=-raw+baselines[0]*(cross-data[0][0])+baselines[1]*(data[-1][0]-cross)
        cap=charge/(data[-1][1]-data[0][1])
        require(math.isfinite(cap) and cap>0,'Unphysical quiet-Q input capacitance')
        measurements['rise' if up else 'fall']=dict(capacitanceF=cap,chargeC=charge,nativeIntegralC=raw,waveformIntegralC=saved)
    return dict(stepPs=step,edges=measurements,deck=ref(net),waveform=ref(waveform),log=ref(out/'ngspice.log'))


def acquire(path,out,verify_only=False):
    request=read(path)
    for key in ('models','modelEntry','ngspice','spinit','extractedNetlist','extractionEvidence','gds','timingEvidence'):
        verify(request[key])
    if not verify_only:
        out.mkdir(parents=True,exist_ok=True)
    with (out/'acquisition.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        receipt=out/'result.json'
        previous=read(receipt) if receipt.exists() else None
        if verify_only and previous is None:
            raise ValueError('Missing completed charge acquisition')
        identity=ref(path)
        binding=out/'request-binding.json'
        if binding.exists():
            require(read(binding)==identity,'Different charge request in acquisition directory')
        elif previous:
            require(previous['request']==identity,'Completed charge belongs to another request')
        elif any(out.iterdir()) and any(p.name!='acquisition.lock' for p in out.iterdir()):
            raise ValueError('Cannot resume an unbound partial charge acquisition')
        if not binding.exists() and not verify_only:
            save(binding,identity)
        results={}
        for role in ('D','CLK','async'):
            pair=[]
            for step in (4,2):
                nominal=out/f'{role}-{step}ps'
                if previous:
                    trial,=[row for row in previous['results'][role]['trials'] if row['stepPs']==step]
                    folder=Path(trial['deck']['path']).parent
                    require(folder.parent==out,'Charge trial outside acquisition')
                    actual=replay(request,role,step,folder)
                    require(actual==trial,'Stored charge trial changed')
                else:
                    archives=sorted(out.glob(nominal.name+'*/trial.json'))
                    if archives:
                        require(len(archives)==1,'Ambiguous charge trial')
                        actual=replay(request,role,step,archives[0].parent)
                        require(read(archives[0])==actual,'Archived charge trial changed')
                    else:
                        folder=nominal if not nominal.exists() else next(out/(nominal.name+f'-attempt-{i}') for i in range(2,10000) if not (out/(nominal.name+f'-attempt-{i}')).exists())
                        actual=run(request,role,step,folder)
                        save(folder/'trial.json',actual)
                pair.append(actual)
            delta={e:difference(*(m['edges'][e]['capacitanceF'] for m in pair)) for e in ('rise','fall')}
            require(max(delta.values())<=.05,'Input charge does not converge within 5% for '+role)
            results[role]=dict(pin=request['pins'][role],trials=pair,relativeDifference=delta)
            if not previous:
                save(out/'progress.json',results)
        record=dict(request=identity,results=results,condition=request['conditions'],
                    outputState=int(request['asyncControl']['kind']=='set'),policy=load(request['timingEvidence'])['conditions'])
        if previous:
            require(previous==record,'Replayed charge differs from completed acquisition')
        else:
            save(receipt,record)



if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--check-only',action='store_true')
    args=parser.parse_args()
    acquire(args.request.resolve(),args.output.resolve(),args.check_only)
