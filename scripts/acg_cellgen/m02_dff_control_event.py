"""Prepare coordinate-bound SPICE benches for the remaining 20 FF power events."""
import argparse
import fcntl
import os
import runpy
import subprocess
import tempfile
import json
import math
import re
import sys
from pathlib import Path

import sequential_direct_events_v2 as events
from m02_dff_pex_event import ROOT, mapped, read_sources, require, read, ref, verify

LIBCHARX = ROOT/'independent-ff-extension-v1/execution-v6/runtime'
sys.path.insert(0, str(LIBCHARX))
from libcharx.sequential_characterization import _pwl as independent_pwl


def make_stimulus(template, plan, condition, ctrl, direct):
    lines=template.splitlines()
    roles={'D','C',ctrl}
    changed=set()
    integrations=0
    transients=0
    for i,line in enumerate(lines):
        if line.startswith('VIN_'):
            source,node,rail,_=line.split(maxsplit=3)
            role=source[4:]
            if role=='CTRL':
                role=ctrl
            require(role in roles and role not in changed,'unexpected input driver')
            changed.add(role)
            history=[(t,target,slew) for t,r,target,slew in plan['events'] if r==role]
            initial=plan['initial'][role]
            stop=plan['stopSeconds']
            if direct:
                stimulus='PWL('+events.direct.pwl(initial,history,condition,stop)+')'
            else:
                span=condition['vddV']-condition['vssV']
                stimulus=independent_pwl(initial_v=initial*span,tstop_s=stop,
                    transitions=[(t,target*span,slew) for t,target,slew in history])
            lines[i]=' '.join((source,node,rail,stimulus))
        elif line.startswith('tran '):
            fields=line.split()
            require(len(fields)==5,'unexpected transient command')
            fields[2]=format(plan['stopSeconds'],'.17g')
            lines[i]=' '.join(fields)
            transients+=1
        elif re.match(r'meas tran .* integ ',line,re.I):
            first,last=plan['energyInterval']
            lines[i],n=re.subn(r'from=\S+ to=\S+$',f'FROM={first:.17g} TO={last:.17g}',line,flags=re.I)
            require(n==1,'unexpected native charge measurement')
            integrations+=1
    require(changed==roles and transients==1 and integrations==5,'incomplete bench')
    return '\n'.join(lines)+'\n'


def prepare(request_path,event_id):
    request=read(request_path)
    verify([request[k] for k in ('gds','extractedNetlist','extractionEvidence','modelEntry','models',
                                  'ngspice','spinit','timingEvidence')])
    variant=request['asyncControl']['kind']
    entry,templates=read_sources({'set':0,'reset':16}[variant])
    contract=entry['contract']
    ctrl={'set':'S','reset':'R'}[variant]
    points=[events.point_meta(contract,p) for p in events.points(contract).values()]
    missing=[p for p in points if p['event']['input']==ctrl or p['event']['before'][ctrl]==0]
    require(len(missing)==len({p['event']['id'] for p in missing})==20,'unexpected control domain')
    meta,=[p for p in missing if p['event']['id']==event_id]
    require(meta['condition']==dict(request['conditions'],vssV=0.0),'different coordinate')
    timing=read(request['timingEvidence']['path'])['conditions']
    require(math.isclose(meta['coordinates'][0],timing['fullRampSeconds']*.6,rel_tol=1e-12)
            and meta['coordinates'][1]==timing['loadFarads'],'different slew/load')
    plan=events.event_plan(contract,meta,dict(settleSeconds=3e-9,windowSeconds=1e-9,timeStepSeconds=5e-12))
    plan['afterInterval']=[t+8e-9 for t in plan['afterInterval']]
    plan['energyInterval']=[plan['beforeInterval'][1],plan['afterInterval'][0]]
    plan['stopSeconds']+=8e-9
    decks={label:make_stimulus(mapped(request,entry,path,label=='direct'),plan,meta['condition'],ctrl,
                               label=='direct') for label,path in templates.items()}
    return dict(variant=variant,request=ref(request_path),templates={k:ref(p) for k,p in templates.items()},
                libcharx=ref(LIBCHARX/'libcharx/sequential_characterization.py'),plan=plan,**meta),decks


def analyze_case(entry, out):
    from m02_dff_pex_event import ANALYZER, sha
    require(sha(ANALYZER)=='86f55ad5289011c16537ddf46cc0c682d7f8ac74a57aa893ce608f579f26c6f5',
            'measurement analyzer changed')
    analysis=runpy.run_path(str(ANALYZER))
    role={'set':'S','reset':'R'}[entry['variant']]
    signal=entry['event']['input']
    results={}
    for side in ('direct','independent'):
        direct=side=='direct'
        pins=dict(D='sd_d',C='sd_c',Q='sd_q') if direct else dict(D='nd',C='nc',Q='q')
        pins[role]='sd_'+role.lower() if direct else 'nctrl'
        wave=out/side/'waveform.dat'
        log=out/side/'ngspice.log'
        with wave.open() as stream:
            names=stream.readline().lower().split()
            rows=[list(map(float,line.split())) for line in stream]
        require(rows and len(names)==len(set(names)) and all(len(row)==len(names) for row in rows),
                'incomplete waveform')
        cols=dict(zip(names,zip(*rows)))
        trace={'v('+r+')':cols['v('+pin+')'] for r,pin in pins.items()}
        trace['time']=cols['time']
        for rail in ('VDD','VSS'):
            trace['v('+rail+')']=([entry['condition'][rail.lower()+'V']]*len(rows) if direct
                                   else cols['v('+rail.lower()+')'])
        driver='vin_ctrl' if signal==role and not direct else 'vin_'+signal.lower()
        trace['i(VIN_'+signal+')']=cols['i('+driver+')']
        trace['i(VSUP)']=cols['i(vsup)']
        measurement=analysis['measure'](trace,entry,maxgap=5.00001e-12)
        for source,column in [('vsup','i(VSUP)'),(driver,'i(VIN_'+signal+')')]:
            name=('sd_charge_' if direct else 'check_')+source
            values=re.findall(r'(?im)^'+name+r'\s*=\s*([-+.\de]+)',log.read_text())
            integral=analysis['_integral'](analysis['_interval'](trace['time'],trace[column],
                                           *entry['plan']['energyInterval'],5.00001e-12))
            require(values and all(math.isclose(float(v),integral,rel_tol=.01,abs_tol=1e-21)
                                   for v in values),'native charge mismatch: '+source)
        results[side]=dict(measurement=measurement,waveform=ref(wave),log=ref(log),deck=ref(out/(side+'.cir')))
    a,b=(r['measurement'] for r in results.values())
    differences={key:abs(a[key]-b[key])/max(abs(a[key]),abs(b[key]),1e-30)
                 for key in ('effectiveCapacitanceF','railEventEnergyJ','deembeddedEnergyJ')}
    require(all(value<=.05 for value in differences.values()),'independent benches disagree')
    return dict(event=entry['event'],entry=ref(out/'entry.json'),analyzer=ref(ANALYZER),
                results=results,relativeDifferences=differences)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('event')
    parser.add_argument('output',type=Path)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--measure',action='store_true',help='Acquire missing waveforms and compare both benches')
    mode.add_argument('--replay',action='store_true',help='Recheck existing decks and waveforms')
    args=parser.parse_args()
    entry,decks=prepare(args.request.resolve(),args.event)
    args.output.mkdir(parents=True,exist_ok=True)
    with (args.output/'acquire.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        files={'entry.json':json.dumps(entry,indent=2)+'\n',**{k+'.cir':v for k,v in decks.items()}}
        for name,body in files.items():
            path=args.output/name
            if args.replay or path.exists():
                require(path.read_text()==body,'stored input changed: '+name)
            else:
                with path.open('x') as stream:
                    stream.write(body)
        if args.measure or args.replay:
            request=read(args.request)
            for side in decks:
                work=args.output/side
                if args.measure and not work.exists():
                    attempt=Path(tempfile.mkdtemp(prefix=side+'-attempt-',dir=args.output)).resolve()
                    with (attempt/'ngspice.log').open('x') as stream:
                        subprocess.run([request['ngspice']['path'],'-b',str((args.output/(side+'.cir')).resolve())],
                            cwd=attempt,env=dict(os.environ,HOME=str(attempt),OMP_NUM_THREADS='1',
                            SPICE_SCRIPTS=str(Path(request['spinit']['path']).parent)),stdout=stream,
                            stderr=subprocess.STDOUT,check=True,timeout=600)
                    require((attempt/'waveform.dat').stat().st_size>0,'missing simulator output')
                    attempt.rename(work)
            report=analyze_case(entry,args.output)
            output=args.output/'comparison.json'
            if output.exists():
                require(read(output)==json.loads(json.dumps(report)),'stored measurement changed')
            else:
                from m02_ibex_finish_from_floorplan import save
                save(output,report)
            from m02_dff_event_windows import archive_windows
            archive_windows(args.request.resolve(),args.output.resolve())
            print(json.dumps(report['relativeDifferences']))
