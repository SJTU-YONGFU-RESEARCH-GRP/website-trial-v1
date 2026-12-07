"""Measure a selected data arc at explicitly requested picosecond offsets using either recorded stimulus."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4
from tempfile import TemporaryDirectory

from m02_dff_data_crosscheck import direct_deck
from m02_dff_state_boundaries import trial_state
from m02_dff_pex_event import read_sources
from m02_7t_dff_catalog import ref
from research_admission import checked, read_json
from sequential_bridge_contract import expected_metrics


def probe(request, arc, offset, out, stimulus="independent", repeat=None, verify_only=False):
    binding = request['extractedDataEvidence']['baseRequest']
    base = read_json(binding)
    source = request['extractedDataEvidence']['arcs'][arc]
    scan = read_json(source)
    kind, edge = arc.split('-')
    ctrl = request['asyncControl']['kind']
    if (scan['request']!=binding or [scan['kind'],scan['direction']]!=[kind,edge]
            or any(base[k]!=request[k] for k in ('asyncControl','pins','conditions','modelEntry','extractedNetlist'))):
        raise ValueError('Selected request differs from acquisition')
    contract = read_sources({'set':0,'reset':16}[ctrl])[0]['contract']
    metric = next(m for m in expected_metrics(contract).values() if m['identity']==arc.replace('-','_D_'))
    pins = dict(Q=base['pins']['Q'], C=base['pins']['CLK'], D=base['pins']['D'])
    pins['S' if ctrl=='set' else 'R'] = base['pins']['async']
    if stimulus == 'independent':
        body = direct_deck(base,kind,edge=='rise',offset)
    elif stimulus == 'libcharx':
        from m02_extend_dff_data_baseline import retime
        origin = read_json(scan['relaxedSource']) if 'relaxedSource' in scan else scan
        if (origin['request']!=binding or [origin['kind'],origin['direction']]!=[kind,edge]
                or origin['model']!=base['modelEntry'] or origin['extracted']!=base['extractedNetlist']):
            raise ValueError('Original LibCharX stimulus does not match the selected scan')
        checked(base['modelEntry'])
        checked(base['extractedNetlist'])
        template = checked(origin['trials']['1500']['deck']).read_text()
        body = retime(template,base['pins']['D'],kind,offset)
        out = out/'libcharx'
    else:
        raise ValueError('Unknown stimulus')
    return capture_endpoint(base,binding,source,arc,offset,out,stimulus,repeat,verify_only,body,metric,pins)


def capture_endpoint(base,binding,source,arc,offset,out,stimulus,repeat,verify_only,body,metric,pins):
    simulator = checked(base['ngspice'])
    scripts = checked(base['spinit']).parent
    for model in base['models']:
        checked(model)
    if repeat is not None:
        if type(repeat) is not int or repeat<1:
            raise ValueError('Invalid repetition')
        out = out/'repetitions'/str(repeat)
    folder = out/source['sha256']/str(offset)
    folder.parent.mkdir(parents=True,exist_ok=True)
    with (folder.parent/(str(offset)+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not folder.exists():
            if verify_only:
                raise ValueError(f"Missing {stimulus} measurement at {offset} ps")
            with TemporaryDirectory(dir=folder.parent) as temp:
                scratch = Path(temp)/'capture'
                scratch.mkdir()
                (scratch/'direct.cir').write_text(body)
                with (scratch/'ngspice.log').open('w') as log:
                    completed = subprocess.run([str(simulator),'-b','direct.cir'],cwd=scratch,check=True,timeout=210,
                                   env=dict(os.environ,HOME=str(scratch),SPICE_SCRIPTS=str(scripts),OMP_NUM_THREADS='1'),
                                   stdout=log,stderr=subprocess.STDOUT)
                capture = {k:ref(scratch/name) for k,name in [
                    ('waveform','waveform.dat'),('deck','direct.cir'),('log','ngspice.log')]}
                state = trial_state(dict(capture,offsetPs=offset),metric,pins)
                for item in capture.values():
                    item['path']=str(folder/Path(item['path']).name)
                receipt=dict(request=binding,source=source,arc=arc,offsetPs=offset,state=state,**capture)
                if repeat is not None:
                    process = dict(runId=str(uuid4()),simulatorExitCode=completed.returncode,timedOut=False,
                                   simulator=base['ngspice'],startup=base['spinit'],request=binding,arc=arc,
                                   stimulus=stimulus,offsetPs=offset,repeat=repeat,**capture)
                    native = scratch/'process.json'
                    native.write_text(json.dumps(process,indent=2)+'\n')
                    receipt['nativeProcess'] = dict(ref(native),path=str(folder/'process.json'))
                (scratch/'state.json').write_text(json.dumps(receipt,indent=2)+'\n')
                scratch.rename(folder)
        receipt=json.loads((folder/'state.json').read_text())
        if (receipt['request']!=binding or receipt['source']!=source or receipt['arc']!=arc
                or receipt['offsetPs']!=offset or checked(receipt['deck']).read_text()!=body
                or any(checked(receipt[k])!=folder/name for k,name in [
                    ('deck','direct.cir'),('waveform','waveform.dat'),('log','ngspice.log')])
                or trial_state(receipt,metric,pins)!=receipt['state']):
            raise ValueError('Archived state endpoint differs from selected measurement')
        if repeat is not None:
            native = read_json(receipt['nativeProcess'])
            expected = dict(simulator=base['ngspice'],startup=base['spinit'],request=binding,arc=arc,
                            stimulus=stimulus,offsetPs=offset,repeat=repeat)
            if (checked(receipt['nativeProcess'])!=folder/'process.json' or
                    any(native[k]!=v for k,v in expected.items()) or
                    any(native[k]!=receipt[k] for k in ('waveform','deck','log')) or
                    type(native['simulatorExitCode']) is not int or native['simulatorExitCode']!=0
                    or native['timedOut'] is not False or not native['runId']):
                raise ValueError('Native process receipt differs from repeated endpoint')
        return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('arc',choices=['setup-rise','setup-fall','hold-rise','hold-fall'])
    parser.add_argument('output',type=Path)
    parser.add_argument('offset',type=int,nargs='+')
    args=parser.parse_args()
    request=json.loads(args.request.read_text())
    for offset in args.offset:
        print(json.dumps(probe(request,args.arc,offset,args.output.resolve())))
