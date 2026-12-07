"""Replay a selected extracted DFF pulse sweep before using its passing pulse width."""
import argparse
import json
import math
from pathlib import Path

from dff_producer import ref, require, verify
from m02_dff_release_constraints import read_evidence
from m02_measure_async_pulse import classify, stimulus


def replay(request, load, width, trial, classifier=classify):
    require(set(trial)=={'state','deck','waveform','log'}, 'incomplete pulse trial')
    verify(trial)
    require(Path(trial['deck']['path']).read_text()==stimulus(request,width,load),
            'pulse trial deck differs from selected request or width')
    state=classifier(Path(trial['waveform']['path']),width,request['asyncControl']['kind']=='set')
    require(state==trial['state'],'pulse state differs from waveform')
    return state


def verify_sweep(request, binding):
    result=read_evidence(binding,'pulse measurement')
    require(result['status']=='sampled-bracket' and result['control']==request['asyncControl']
            and read_evidence(result['request'],'pulse request')==request,'unresolved pulse or different DFF')
    verify([request[k] for k in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models')])
    policy=read_evidence(request['timingEvidence'],'timing policy')['conditions']
    load=policy['loadFarads']*1e15
    classifier=classify
    legacy=ref(Path(__file__).with_name('m02_measure_async_pulse.py').resolve())
    calibrated=ref(Path(__file__).with_name('m02_pulse_recapture.py').resolve())
    if result['protocol']==calibrated:
        from m02_pulse_recapture import classify_recapture
        original=read_evidence(result['originalSweep'],'original pulse sweep')
        require(original['protocol']==legacy and original['status']=='unbracketed'
                and original['request']==result['request'], 'Incorrect original pulse sweep')
        for width in ('0','25','1600'):
            baseline=original['trials'][width]
            replay(request,load,int(width),baseline)
            require(all(baseline[k]==result['trials'][width][k] for k in ('deck','waveform','log')),
                    'Calibration must reuse the original control waveforms')
        classifier=classify_recapture
    require(result['protocol'] in (legacy,calibrated)
            and policy['fullRampSeconds']==20e-12 and result['edgeSlew20to80Ps']==12
            and math.isfinite(load) and load>0 and result['loadFf']==load,'pulse policy differs')
    states={}
    for key,sample in result['trials'].items():
        width=int(key)
        require(str(width)==key and (width==0 or 25<=width<=1600),'invalid pulse width')
        states[width]=replay(request,load,width,sample,classifier)
    require(states.get(0)=='control-pass' and states.get(25)=='pulse-failed'
            and states.get(1600)=='retained-and-recaptured','missing pulse controls')
    fail=max(w for w,s in states.items() if s=='pulse-failed')
    passed=min(w for w,s in states.items() if s=='retained-and-recaptured')
    require(0<passed-fail<=10 and result['endpointsPs']==[fail,passed],
            'nonmonotone, unresolved or incorrect measured bracket')
    return dict(control=request['asyncControl'],failPs=fail,passPs=passed,loadFf=load,
                slew20to80Ps=12,condition=request['conditions'],trialCount=len(states),evidence=binding)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('result',type=Path)
    args=parser.parse_args()
    print(json.dumps(verify_sweep(json.loads(args.request.read_text()),ref(args.result.resolve())),indent=2))
