"""Replay a frozen pair of FF event benches on a selected coordinate's extracted layout."""
import argparse
import fcntl
import json
import math
import os
import pwd
from pathlib import Path
import re
import runpy
import subprocess

from dff_producer import netlist_ports, ref, require, sha, verify
from m02_7t_dff_catalog import load, read, save

# Retained inputs belong to the worker account. Jobs have a separate writable HOME.
ROOT = Path(pwd.getpwuid(os.getuid()).pw_dir) / 'dtco-m2-inputs'
AUDIT = ROOT/'ff-composed-architecture-v1/ff-model-readiness-audit-v1/energy-baseline-audit.json'
ANALYZER = ROOT/'independent-ff-events-v1/case29-finite-2p5-raw-v2/measure_v1.py'


def source_case(index):
    require(sha(AUDIT)=='803f58bef0f94347318fb725aee87eecf7c44c29e6b4099c5258a7dd9cb6c5b5','event inventory changed')
    row, = [r for r in read(AUDIT)['rows'] if r['index']==index]
    receipt = load(row['receipt'])
    if 'caseRef' in row:
        case_ref = row['caseRef']
        hashes = receipt.get('independentCompletionSnapshot',receipt)['artifacts']
    else:
        provenance = receipt['independentProvenanceAndStep']['retainedCoarseIdentity']
        shard, = [item for item in provenance['refs'] if Path(item['path']).name=='report.json']
        cohort, = [item for item in load(shard)['cases'] if item['index']==index and item['eventId']==row['event']]
        hashes = cohort['artifacts']
        case_file = Path(shard['path']).parent/f'case-{index}'/'case.json'
        case_ref = dict(path=str(case_file),sha256=hashes['case.json'])
    return case_ref, hashes


def read_sources(index):
    case_ref, hashes = source_case(index)
    case = load(case_ref)
    entry = case['entry']
    direct = Path(entry['deck']['path'])
    require(sha(direct)==entry['deck']['sha256'],'direct deck changed')
    other = Path(case_ref['path']).parent/'run/actual.cir'
    require(hashes.get('run/actual.cir')==sha(other),'missing authenticated independent event deck')
    return entry, {'direct':direct,'independent':other}


def mapped(request, entry, path, direct):
    ctrl = 'S' if entry['variant']=='set' else 'R'
    pins = dict(entry['contract']['pins'])
    new = dict(D=request['pins']['D'], C=request['pins']['CLK'], Q=request['pins']['Q'],
               VDD=request['pins']['VDD'], VSS=request['pins']['VSS'])
    new[ctrl]=request['pins']['async']
    bench = (dict(D='sd_d', C='sd_c', Q='sd_q', VDD='sd_vdd', VSS='sd_vss') if direct else
             dict(D='nd', C='nc', Q='q', VDD='vdd', VSS='vss'))
    bench[ctrl]='sd_'+ctrl.lower() if direct else 'nctrl'
    lines=path.read_text().splitlines()
    includes=[i for i,s in enumerate(lines) if s.lower().startswith('.include ')]
    require(len(includes)==2 and lines[includes[1]]=='.include "'+entry['extractedNetlist']['path']+'"','old PEX')
    require(sha(Path(entry['extractedNetlist']['path']))==entry['extractedNetlist']['sha256'],'old PEX hash')
    for i,key in zip(includes,('modelEntry','extractedNetlist')):
        lines[i]='.include "'+request[key]['path']+'"'
    i,=[i for i,s in enumerate(lines) if s.lower().startswith('xcell ')]
    tokens=lines[i].split()
    old_ports=netlist_ports(entry['extractedNetlist']['path'],tokens[-1])
    def nodes(ports, roles):
        require(len(ports)==len(roles)==6 and set(ports)==set(roles.values()),'unexpected PEX pin set')
        lookup={pin:bench[role] for role,pin in roles.items()}
        return [lookup[pin] for pin in ports]
    require(nodes(old_ports,pins)==[v.lower() for v in tokens[1:-1]],'source pin map')
    ports=netlist_ports(request['extractedNetlist']['path'],request['cellName'])
    lines[i]=' '.join(['Xcell',*nodes(ports,new),request['cellName']])
    write,=[i for i,s in enumerate(lines) if s.startswith('wrdata ')]
    lines[write]=' '.join(['wrdata','waveform.dat',*lines[write].split()[2:]])
    return '\n'.join(lines)+'\n'


def run(request_path,index,out,check_only):
    request=read(request_path)
    verify([request[k] for k in ('gds','extractedNetlist','extractionEvidence','modelEntry','models','ngspice','spinit','timingEvidence')])
    entry,templates=read_sources(index)
    require(request['asyncControl']['kind']==entry['variant'] and
            dict(request['conditions'],vssV=0.0)==entry['condition'],'event coordinate differs')
    timing=load(request['timingEvidence'])['conditions']
    require(math.isclose(entry['coordinates'][0],timing['fullRampSeconds']*.6,rel_tol=1e-12)
            and entry['coordinates'][1]==timing['loadFarads'],'event slew or load differs')
    require(sha(ANALYZER)=='86f55ad5289011c16537ddf46cc0c682d7f8ac74a57aa893ce608f579f26c6f5','measurement analyzer changed')
    analyze=runpy.run_path(str(ANALYZER))
    inputs=dict(request=ref(request_path),index=index,templates={k:ref(p) for k,p in templates.items()},
                analyzer=ref(ANALYZER),protocol=ref(Path(__file__).resolve()))
    # These revisions use identical benches and waveform calculations. Preserve
    # the original producer identity while replaying every other recorded field.
    if (out/'inputs.json').is_file():
        original = read(out/'inputs.json')['protocol']
        if original['path'] == inputs['protocol']['path'] and original['sha256'] in {
            '1a0caca4523f00480d896b82f6b934f980a41c1c42f7e3d2d4d59bec54a3370e',
            '73d7c97a82e49fc16393efd0f2af6179225f8c6ca6341441ba0e37c1cdbc70fc',
        }:
            inputs['protocol'] = original
    def record(path,value):
        if path.exists() or check_only:
            require(read(path)==json.loads(json.dumps(value)),'record differs: '+str(path))
        else:
            save(path,value)
    record(out/'inputs.json',inputs)
    results={}
    for label,template in templates.items():
        work=out/label
        work.mkdir(exist_ok=True)
        direct=label=='direct'
        deck=mapped(request,entry,template,direct)
        path,log,wave=(work/n for n in ('run.cir','ngspice.log','waveform.dat'))
        if path.exists() or check_only:
            require(path.read_text()==deck,'stored event deck differs')
        else:
            path.write_text(deck)
        if not wave.exists() and not check_only:
            env=dict(os.environ,HOME=str(work),SPICE_SCRIPTS=str(Path(request['spinit']['path']).parent),OMP_NUM_THREADS='1')
            with log.open('w') as stream:
                subprocess.run([request['ngspice']['path'],'-b',path.name],cwd=work,env=env,
                               stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=600)
        with wave.open() as stream:
            names=stream.readline().lower().split()
            rows=[list(map(float,line.split())) for line in stream]
        require(len(names)==len(set(names)) and all(len(r)==len(names) for r in rows),'invalid waveform')
        cols=dict(zip(names,map(list,zip(*rows))))
        role='S' if entry['variant']=='set' else 'R'
        pins=dict(D='sd_d',C='sd_c',Q='sd_q') if direct else dict(D='nd',C='nc',Q='q')
        pins[role]='sd_'+role.lower() if direct else 'nctrl'
        trace={'v('+p+')':cols['v('+n+')'] for p,n in pins.items()}
        trace['time']=cols['time']
        for supply,value in [('VDD',1.8),('VSS',0.)]:
            trace['v('+supply+')']=[value]*len(rows) if direct else cols['v('+supply.lower()+')']
        signal=entry['event']['input']
        source='vin_ctrl' if signal==role and not direct else 'vin_'+signal.lower()
        trace['i(VIN_'+signal+')']=cols['i('+source+')']
        trace['i(VSUP)']=cols['i(vsup)']
        measurement=analyze['measure'](trace,entry,maxgap=5.00001e-12)
        for src,column in [('vsup','i(VSUP)'),(source,'i(VIN_'+signal+')')]:
            name=('sd_charge_' if direct else 'check_')+src
            matches=re.findall(r'(?im)^'+name+r'\s*=\s*([-+.\de]+)',log.read_text())
            charge=analyze['_integral'](analyze['_interval'](trace['time'],trace[column],*entry['plan']['energyInterval'],5.00001e-12))
            require(matches and math.isclose(float(matches[0]),charge,rel_tol=.01,abs_tol=1e-21),'native integral differs: '+src)
        results[label]=dict(measurement=measurement,deck=ref(path),log=ref(log),waveform=ref(wave))
    a,b=[v['measurement'] for v in results.values()]
    differences={k:abs(a[k]-b[k])/max(abs(a[k]),abs(b[k]),1e-30)
                 for k in ('effectiveCapacitanceF','deembeddedEnergyJ','railEventEnergyJ')}
    report=dict(inputs=inputs,event=entry['event'],results=results,relativeDifferences=differences,
                agreed=all(x<=.05 for x in differences.values()),scope='Single event, measured finite window and rail-current baselines')
    record(out/'comparison.json',report)
    require(report['agreed'],'independent benches differ by more than 5%')
    print(json.dumps(differences))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('request',type=Path)
    p.add_argument('index',type=int)
    p.add_argument('output',type=Path)
    p.add_argument('--check-only',action='store_true')
    args=p.parse_args()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    with (out/'event.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        run(args.request.resolve(),args.index,out,args.check_only)
