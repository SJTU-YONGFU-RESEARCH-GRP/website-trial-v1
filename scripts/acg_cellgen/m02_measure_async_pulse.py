"""Measure async pin pulse widths on a coordinate's extracted DFF at one load and slew."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from dff_producer import crossings, netlist_ports, ref, require, verify
from m02_dff_release_aperture import save


def stimulus(request, width, load):
    pins = request['pins']
    ports = netlist_ports(request['extractedNetlist']['path'], request['cellName'])
    require(set(ports) == set(pins.values()) and len(ports) == len(pins) == 6, 'PEX ports')
    pulse = '' if width == 0 else f' 5990p 1.8 6010p 0 {5990+width}p 0 {6010+width}p 1.8'
    data = 1.8 if request['asyncControl']['kind'] == 'reset' else 0
    return f"""* initialize asynchronously, capture opposing D, test pulse at low clock, recapture D
.include "{request['modelEntry']['path']}"
.include "{request['extractedNetlist']['path']}"
.temp 25
.options method=gear maxord=2
Vdd {pins['VDD']} 0 1.8
Vss {pins['VSS']} 0 0
Vd {pins['D']} 0 {data}
Va {pins['async']} 0 PWL(0 0 990p 0 1010p 1.8{pulse})
Vc {pins['CLK']} 0 PWL(0 0 1990p 0 2010p 1.8 3990p 1.8 4010p 0 11990p 0 12010p 1.8)
Xdut {' '.join(ports)} {request['cellName']}
Cl {pins['Q']} 0 {load}f
.control
set wr_singlescale
set numdgt=17
tran 5p 16n 0 5p
wrdata waveform.dat v({pins['Q']}) v({pins['CLK']}) v({pins['async']}) v({pins['D']})
quit
.endc
.end
"""


def classify(trace, width, forced):
    rows = [tuple(map(float, line.split())) for line in trace.read_text().splitlines()]
    require(len(rows)>3000 and all(len(r)==5 and all(map(math.isfinite,r)) for r in rows)
            and rows[0][0]<5e-12 and rows[-1][0]>=15.999e-9
            and all(0<b[0]-a[0]<=5.01e-12 for a,b in zip(rows,rows[1:])), 'incomplete trace')
    def check_edges(col, rising, expected):
        actual = crossings(rows,col,0.9,rising)
        require(len(actual)==len(expected) and all(abs(t*1e12-e)<0.02 for t,e in zip(actual,expected)),
                'wrong clock or control waveform')
    check_edges(2,True,[2000,12000])
    check_edges(2,False,[4000])
    check_edges(3,True,[1000]+([6000+width] if width else []))
    check_edges(3,False,[6000] if width else [])
    def level(v, high):
        return v>=1.44 if high else v<=0.36
    def stable(start,end,high):
        return all(level(r[1],high) for r in rows if start<=r[0]*1e9<=end)
    require(all(level(r[4],not forced) for r in rows) and stable(.7,.95,forced)
            and stable(4.8,5.99,not forced), 'initialization or first capture failed')
    history=[r for r in rows if 5.98<=r[0]*1e9<=11.98]
    if not width:
        require(all(level(r[1],not forced) for r in history) and stable(14,16,not forced),
                'unasserted control changed Q')
        return 'control-pass'
    edges=crossings(history,1,.9,forced)
    if (len(edges)==1 and edges[0]>=5.99e-9 and not crossings(history,1,.9,not forced)
            and stable(9,11.98,forced) and stable(14,16,not forced)):
        return 'retained-and-recaptured'
    return 'pulse-failed'


def measure(path, out):
    request=json.loads(path.read_text())
    for key in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models','timingEvidence'):
        verify(request[key])
    conditions=json.loads(Path(request['timingEvidence']['path']).read_text())['conditions']
    load=conditions['loadFarads']*1e15
    require(conditions['fullRampSeconds']==20e-12,'unexpected input slew')
    ctrl=request['asyncControl']
    require(ctrl['kind'] in ('set','reset') and ctrl['pin']==request['pins']['async']
            and ctrl['activeLevel']=='low' and request['conditions']=={'corner':'tt','temperatureC':25,'vddV':1.8}
            and request['modelSection'] is None and math.isfinite(load) and load>0, 'unsupported request')
    out.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(prefix='run-',dir=out))
    env=dict(os.environ,HOME=str(run),SPICE_SCRIPTS=str(Path(request['spinit']['path']).parent),OMP_NUM_THREADS='1')
    trials={}
    def trial(width):
        work=run/str(width)
        work.mkdir()
        net=work/'run.cir'
        net.write_text(stimulus(request,width,load))
        log=work/'ngspice.log'
        with log.open('w') as stream:
            subprocess.run([request['ngspice']['path'],'-b',net.name],cwd=work,env=env,stdout=stream,
                           stderr=subprocess.STDOUT,check=True,timeout=120)
        wave=work/'waveform.dat'
        state=classify(wave,width,ctrl['kind']=='set')
        trials[width]=dict(state=state,deck=ref(net),waveform=ref(wave),log=ref(log))
        return state
    trial(0)
    lo,hi=25,1600
    low,high=trial(lo),trial(hi)
    status='unbracketed'
    if low=='pulse-failed' and high=='retained-and-recaptured':
        while hi-lo>10:
            mid=(lo+hi)//2
            if trial(mid)=='pulse-failed':
                lo=mid
            else:
                hi=mid
        status='sampled-bracket'
    save(run/'result.json',dict(request=ref(path),protocol=ref(Path(__file__).resolve()),loadFf=load,
         edgeSlew20to80Ps=12,status=status,endpointsPs=[lo,hi],control=ctrl,trials=trials))
    print(run/'result.json',status,lo,hi,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    measure(args.request.resolve(),args.output.resolve())
