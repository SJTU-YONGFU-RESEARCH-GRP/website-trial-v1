"""Derive scalar asynchronous constraints from selected extracted release waveforms."""
import hashlib
import json
import math
from pathlib import Path

from dff_producer import require, verify
from m02_dff_release_crosscheck import replay_trial


def read_evidence(binding,label):
    require(isinstance(binding,dict) and set(binding)=={'path','sha256'},'invalid '+label+' binding')
    path=Path(binding['path'])
    require(path.is_absolute(),label+' requires an absolute path')
    raw=path.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==binding['sha256'],label+' digest differs')
    return json.loads(raw)


def constraints(request):
    sources=request['releaseEvidence']
    require(isinstance(sources,dict) and set(sources) in ({'direct'},{'direct','libcharx'}),
            'expected selected direct or paired release measurements')
    require(request.get('timingSource')=='measured-on-source' and not request.get('asyncEvidence')
            and not request.get('pulseEvidence') and request['asyncControl']['activeLevel']=='low',
            'unsupported or overlapping release constraints')
    original={k:v for k,v in request.items() if k!='releaseEvidence'}
    verify([original[k] for k in ('extractedNetlist','modelEntry','models')])
    policy=read_evidence(original['timingEvidence'],'timing policy')['conditions']
    branches={}
    for engine,binding in sources.items():
        result=read_evidence(binding,'release measurement')
        require(read_evidence(result['request'],'original DFF request')==original and result['engine']==engine
                and result['extracted']==original['extractedNetlist'] and result['model']==original['modelEntry']
                and result['activePin']==original['pins']['async'] and result['master']==original['master'],
                'release source differs from selected DFF')
        load=result['loadFf']
        require(math.isclose(load*1e-15,policy['loadFarads'],rel_tol=1e-12)
                and result['fullRampPs']==20 and policy['maxClockToQDegradation']==0.1,
                'release load, slew or delay policy differs')
        trials={int(k):replay_trial(original,int(k),load,engine,t) for k,t in result['trials'].items()}
        require(trials[-1500]['state']==trials[-1000]['state']=='captured' and trials[1000]['state']=='retained',
                'release endpoints do not distinguish capture and retention')
        baseline=trials[-1500]['clockToQSeconds']
        require(baseline>0 and abs(trials[-1000]['clockToQSeconds']-baseline)<=5e-12,'unstable early-release baseline')
        limit=baseline*(1+policy['maxClockToQDegradation'])
        captures=[k for k,v in trials.items() if v['state']=='captured']
        retained=[k for k,v in trials.items() if v['state']=='retained']
        timely=[k for k in captures if trials[k]['clockToQSeconds']<=limit]
        require(-1000 in timely,'early release exceeds the delay limit')
        removal=[max(k for k in trials if k not in retained),min(retained)]
        if result.get('removal'):
            require(result['removal']['status']=='REMOVAL_BRACKETED' and
                    result['removal']['removalTimeBracketPs']==removal,'removal bracket differs from measured waveforms')
        else:
            require(len(captures)+len(retained)==len(trials) and result['status']=='STATE_BOUNDARY_BRACKETED'
                    and result['bracketPs']==removal,'release brackets differ from measured waveforms')
        recovery=[-min(k for k in trials if k not in timely),-max(timely)]
        require(all(0<hi-lo<=10 for lo,hi in (recovery,removal)) and
                result['recovery']['recoveryTimeBracketPs']==recovery,'release brackets differ from measured waveforms')
        branches[engine]=dict(recovery=recovery,removal=removal)
    values={}
    for kind in ('recovery','removal'):
        intervals=[v[kind] for v in branches.values()]
        require(max(p[0] for p in intervals)<=min(p[1] for p in intervals),
                'release measurement paths have disjoint '+kind+' intervals')
        values[kind]=max(p[1] for p in intervals)*1e-12
    return dict(passSeconds=values,intervalsPs=branches,evidence=sources,
                scope='Scalar constraints at the measured load and slew, TT 1.8 V 25 C.')
