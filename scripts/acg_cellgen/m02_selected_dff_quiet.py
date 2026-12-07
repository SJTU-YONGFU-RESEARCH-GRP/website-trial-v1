"""Acquire all twelve quiet states on each DFF selected in a paired-event M02 candidate."""
import argparse
import fcntl
import os
import subprocess
from pathlib import Path

from dff_producer_request import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_quiet_leakage import bench, observed, quiet_states, state_id
from m02_ibex_finish_from_floorplan import checked, save
from m02_verify_dff_quiet_leakage import integrated_power


def selected(candidate):
    delivery=read(candidate/'delivery.json')
    inputs=load(delivery['inputs'])
    qual=load(delivery['qualification'])
    release=load(qual['releaseReadback'])
    require(delivery['candidate']==qual['candidate'] and inputs['coordinate']==qual['coordinate'],
            'Different selected candidate or coordinate')
    sources={}
    for master,pair in inputs['pair'].items():
        template=pair['template']
        req=load(template)
        measurement=qual['missingTreatmentMeasurements'][master]
        comparison=load(measurement['pathComparison'])
        require(template==release['cells'][master]['template'] and master==req['master']==comparison['master']
                and load(measurement['measurement'])['request']['sha256']==template['sha256']
                and comparison['requestSha256']==template['sha256']
                and comparison['loadEvidenceSha256']==req['fullEventLoadEvidence']['sha256']
                and len(comparison['relativeDifferences'])==measurement['verifiedEnergyEvents']==36,
                'Selected request or event evidence differs')
        sources[req['function']]=dict(master=master,request=template,comparison=measurement['pathComparison'])
    require(set(sources)=={'DFF_SET','DFF_RESET'},'Expected both DFF functions')
    return dict(qualification=delivery['qualification'],candidate=qual['candidate'],cells=sources,
                protocol=ref(Path(__file__)),stimulus=ref(Path(__file__).with_name('m02_dff_quiet_leakage.py')))


def acquire(req,state,alternate,folder,lock):
    folder.mkdir(parents=True,exist_ok=True)
    deck=folder/'bench.sp'
    content=bench(req,state,alternate)
    if deck.exists() and deck.read_text()!=content:
        raise ValueError('Archived stimulus differs')
    receipt=folder/'capture.json'
    if not receipt.is_file():
        deck.write_text(content)
        with (folder/'simulator.log').open('w') as log:
            subprocess.run([checked(req['ngspice']),'-b',deck.name],cwd=folder,check=True,timeout=180,
                stdout=log,stderr=subprocess.STDOUT,pass_fds=(lock.fileno(),),
                env=dict(os.environ,HOME=str(folder),SPICE_SCRIPTS=str(checked(req['spinit']).parent),OMP_NUM_THREADS='1'))
    capture=observed(req,state,folder)
    watts=integrated_power(checked(capture['wave']),req['conditions']['vddV'])
    require(abs(watts-capture['watts'])<=.001*capture['watts'],'Waveform and simulator leakage differ')
    record=dict(capture=capture,integratedWatts=watts)
    if receipt.exists():
        require(read(receipt)==record,'Stored capture differs from measured waveform')
    else:
        save(receipt,record)
    return watts,ref(receipt)


def measure(candidate,out):
    identity=selected(candidate)
    marker=out/'inputs.json'
    if marker.exists():
        require(read(marker)==identity,'Workspace belongs to another candidate')
    else:
        save(marker,identity)
    cells={}
    with (out/'measurement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        for kind,source in identity['cells'].items():
            req=load(source['request'])
            for item in [req['extractedNetlist'],req['modelEntry'],*req['models']]:
                checked(item)
            baseline=load(req['leakageEvidence'])
            require(all(baseline[k]==req[j] for k,j in [('netlist','extractedNetlist'),('modelEntry','modelEntry'),
                        ('models','models'),('conditions','conditions')]),'Published baseline belongs to different inputs')
            control='R' if kind=='DFF_RESET' else 'S'
            original={state_id(dict(C=s['clk'],D=s['d'],Q=s['q'],**{control:1})):s['leakageWatts'] for s in baseline['states']}
            states={state_id(s):s for s in quiet_states('rising_'+req['asyncControl']['kind']+'_dff',0)}
            require(len(states)==12 and len(original)==4 and original.keys()<=states.keys(),'Unexpected state coverage')
            cells[kind]={}
            for name,state in sorted(states.items()):
                readings={}
                captures={}
                for label in ('direct','alternate'):
                    watts,record=acquire(req,state,label=='alternate',out/kind/name/label,lock)
                    if name in original:
                        require(abs(watts-original[name])<=.05*original[name],'Quiet state differs from published baseline')
                    readings[label]=watts
                    captures[label]=record
                delta=abs(readings['direct']-readings['alternate'])/max(readings.values())
                require(delta<=.05,'Different steady power for two preparations')
                cells[kind][name]=dict(state=state,watts=readings,relativeDifference=delta,captures=captures)
                save(out/'progress.json',dict(inputs=ref(marker),cells=cells))
        save(out/'quiet-states.json',dict(inputs=ref(marker),cells=cells))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    with (out/'candidate.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        measure(args.candidate.resolve(),out)
