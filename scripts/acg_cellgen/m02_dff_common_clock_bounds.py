"""Check a common low-pulse bracket within the selected DFF contract's resolution."""
from m02_dff_low_clock_endpoints import verify, run_trial, read, ref, checked, save, require
import fcntl
import math


def shared(release, folder):
    prior=verify(release,folder)
    require(not prior['repeatedStatesAgree'] and prior['endpointsPs'],'Expected disagreement at an endpoint')
    out=folder/'edge-relative/common-bracket'
    out.mkdir(exist_ok=True)
    with (out/'shared.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        first,hi=prior['endpointsPs']
        upper=prior['endpointRepeats'][str(hi)]
        policy=prior['policy']
        lo=hi-math.floor(policy['resolutionSeconds']*1e12+1e-10)
        identity=read(folder/'screen.json')['inputs']
        request=read(checked(identity['request']))
        passed='captured-held-recaptured'
        agree=(25<=lo<first and len(upper)==policy['repeats']
               and all(read(checked(r[side]))['state']==passed for r in upper for side in ('direct','independent')))
        lower=[]
        if agree:
            for n in range(policy['repeats']):
                trial=out/str(lo)
                if n: trial=trial/str(n+1)
                row={}
                lower.append(row)
                for side in ('independent','direct'):
                    row[side]=run_trial(request,identity,lo,side,trial/side)
                    if read(checked(row[side]))['state']!='failed-state-sequence':
                        agree=False
                        break
                if not agree: break
        result=dict(prior,original=ref(folder/'edge-relative/repeated-bounds.json'),endpointsPs=[lo,hi],
                    repeatedStatesAgree=agree,endpointRepeats={str(lo):lower,str(hi):upper})
        dest=out/'repeated-bounds.json'
        if dest.exists(): require(read(dest)==result,'Common bracket differs on replay')
        else: save(dest,result)
        save(out/'workflow.json',dict(delivery=ref(release/'delivery.json'),candidate=result['candidate'],
             master=result['master'],level='low',status='measured' if agree else 'unresolved',proof=ref(dest)))
        return result
