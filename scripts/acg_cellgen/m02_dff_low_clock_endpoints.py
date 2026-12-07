"""Verify an edge-relative low-clock screen against independent and repeated extracted trials."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess

from dff_producer import require
from m02_7t_dff_catalog import read, ref
import m02_crosscheck_dff_clock_pulse as independent
import m02_dff_low_clock_window as direct
from m02_ibex_finish_from_floorplan import checked, save


def run_trial(request, identity, width, side, work):
    work.mkdir(exist_ok=True, parents=True)
    deck, wave, log = (work/name for name in ('run.cir','waveform.dat','ngspice.log'))
    kind=request['asyncControl']['kind']
    load=identity['loadFarads']
    contents=(direct.aligned_deck(request,width,load) if side=='direct' else
              independent.bench(request,'low',width,load))
    source=direct if side=='direct' else independent
    inputs=dict(request=identity['request'],widthPs=width,side=side,implementation=ref(Path(source.__file__)))
    if side=='independent':
        inputs['engine']=ref(Path(independent.engine.__file__))
    path=work/'trial.json'
    if path.exists():
        old=read(path)
        require(old['inputs']==inputs and checked(old['deck'])==deck and deck.read_text()==contents
                and checked(old['waveform'])==wave and checked(old['log'])==log,'Endpoint inputs changed')
    else:
        deck.write_text(contents)
        with log.open('w') as stream:
            subprocess.run([checked(request['ngspice']),'-b',deck.name],cwd=work,timeout=150,check=True,
                env=dict(os.environ,HOME=str(work),SPICE_SCRIPTS=str(checked(request['spinit']).parent),
                         OMP_NUM_THREADS='1'),stdout=stream,stderr=subprocess.STDOUT)
    outcome=(direct.state(wave,kind,width) if side=='direct' else independent.classify(wave,kind,'low',width))
    record=dict(inputs=inputs,deck=ref(deck),waveform=ref(wave),log=ref(log),state=outcome)
    if path.exists(): require(old==record,'Endpoint replay differs')
    else: save(path,record)
    return ref(path)


def verify(release, folder):
    # The original, inconclusive run establishes the release, netlist, stimulus and negative control.
    original=read(folder/'workflow.json')
    delivery=read(release/'delivery.json')
    require(original['delivery']==ref(release/'delivery.json') and original['candidate']==delivery['candidate']
            and original['level']=='low' and original['status']=='unresolved','Different original low-clock workflow')
    identity=read(checked(original['stages']['direct']))['inputs']
    request=read(checked(identity['request']))
    require(identity['qualification']==delivery['qualification'] and original['master']==identity['master']
            and read(checked(delivery['inputs']))['pair'][identity['master']]['template']==identity['request'],
            'Different selected request')
    work=folder/'edge-relative'
    direct.measure(folder)
    with (work/'endpoints.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        screen=read(work/'screen.json')
        require(screen['original']==original['stages']['independent'],'Different original measurements')
        bounds=screen['directFailPassPs']
        root=Path(__file__).resolve().parents[2]/'evidence/acg-m02-four-coordinate-release-v1/dff-release-aperture-v1'
        registry=read(root/'clock-width-contracts.json')
        case=registry['cells'][request['asyncControl']['kind']]
        audit=read(checked(registry['audit']))
        row,=[r for r in audit['rows'] if r['index']==case['index'] and r['variant']==request['asyncControl']['kind']]
        require(row['caseRef']==case['case'],'Different clock contract')
        contract=read(checked(case['case']))['entry']['contract']
        policy=contract['bracketPolicies']['pulse_C_low']
        require(contract['kind']=='rising_'+request['asyncControl']['kind']+'_dff'
                and contract['conditions']==[dict(request['conditions'],vssV=0.)]
                and contract['grids']['loadsFarads']==[identity['loadFarads']]
                and contract['grids']['slewsSeconds']==[identity['slew20to80Ps']*1e-12]
                and policy['constraintAcceptanceCriterion']=={'kind':'state_only'}
                and policy['passDirection']=='increasing' and policy['repeats']>=2,'Different low-clock conditions')
        rows={}
        agreed=False
        if bounds:
            require(0<bounds[0]<bounds[1] and (bounds[1]-bounds[0])*1e-12<=policy['resolutionSeconds'],
                    'Direct bracket exceeds the selected resolution')
            agreed=True
            for width,expected in zip(bounds,('failed-state-sequence','captured-held-recaptured')):
                first=screen['trials'][str(width)]
                require(read(checked(first))['state']==expected,'Direct endpoint differs')
                rows[str(width)]=records=[]
                for n in range(policy['repeats']):
                    dest=work/'endpoints'/str(width)/str(n+1)
                    a=first if n==0 else run_trial(request,identity,width,'direct',dest/'direct')
                    b=run_trial(request,identity,width,'independent',dest/'independent')
                    records.append(dict(direct=a,independent=b))
                    if not all(read(checked(binding))['state']==expected for binding in (a,b)):
                        agreed=False
                        break
        result=dict(candidate=delivery['candidate'],coordinate=identity['coordinate'],master=identity['master'],
            request=identity['request'],metric='pulse_C_low',screen=ref(work/'screen.json'),contract=case['case'],
            endpointsPs=bounds,policy=policy,endpointRepeats=rows,repeatedStatesAgree=agreed)
        dest=work/'repeated-bounds.json'
        if dest.exists(): require(read(dest)==result,'Existing aligned endpoint proof differs')
        else: save(dest,result)
        save(work/'workflow.json',dict(delivery=original['delivery'],candidate=delivery['candidate'],
            master=identity['master'],level='low',status='measured' if agreed else 'unresolved',proof=ref(dest)))
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('release','folder'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    print(verify(args.release.resolve(),args.folder.resolve())['repeatedStatesAgree'])
