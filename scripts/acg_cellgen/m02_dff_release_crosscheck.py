"""Acquire and compare direct and LibCharX DFF recovery constraints at a selected coordinate."""
import argparse
import json
from pathlib import Path

from dff_producer import ref, require, verify
from m02_dff_release_aperture import deck, libchar_deck, measure, observation, save


def replay_trial(req, offset, load_ff, engine, trial):
    verify(trial)
    expected = (libchar_deck if engine=='libcharx' else deck)(req,offset,load_ff)
    require(Path(trial['deck']['path']).read_text()==expected,'release stimulus differs')
    obs = observation(Path(trial['waveform']['path']),req['asyncControl']['kind'],offset,engine)
    require(obs['state']==trial['state'] and obs['clockToQSeconds']==trial['clockToQSeconds'],
            'stored delay or capture differs from waveform')
    return obs


def run(request,out,resolution,reuse):
    req=json.loads(request.read_text())
    timing=req['timingEvidence']
    verify(timing)
    load_ff=json.loads(Path(timing['path']).read_text())['conditions']['loadFarads']*1e15
    out.mkdir(exist_ok=True)
    branches={}
    for engine in ('direct','libcharx'):
        dest=out/engine
        measure(request,dest,load_ff,resolution,recovery=True,reuse=reuse.get(engine),engine=engine)
        receipt=dest/'result.json'
        result=json.loads(receipt.read_text())
        for key,trial in result['trials'].items():
            replay_trial(req,int(key),load_ff,engine,trial)
        branches[engine]=dict(result=ref(receipt),recovery=result['recovery'],states=result['status'])
    paired=dict(request=ref(request),branches=branches,independentStimulus=True,simulator=req['ngspice'],
                scope='One extracted cell at the selected nominal load and slew, shared simulator and waveform classifier.')
    if all(item['recovery'].get('recoveryTimeBracketPs') for item in branches.values()):
        a,b=[item['recovery']['recoveryTimeBracketPs'] for item in branches.values()]
        paired.update(
                      intervalGapPs=max(0,max(a[0],b[0])-min(a[1],b[1])),
                      maxEndpointDifferencePs=max(abs(x-y) for x,y in zip(a,b)))
        from m02_dff_release_constraints import constraints
        bound=dict(req,releaseEvidence={engine:item['result'] for engine,item in branches.items()})
        paired['constraints']=constraints(bound)
        paired['status']='SIGNED_RECOVERY_AND_REMOVAL_VERIFIED'
    else:
        paired.update(status='RECOVERY_UNRESOLVED')
    save(out/'comparison.json',paired)
    return paired


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--resolution-ps',type=int,default=10)
    parser.add_argument('--reuse-direct',type=Path)
    parser.add_argument('--reuse-libcharx',type=Path)
    args=parser.parse_args()
    result=run(args.request.resolve(),args.output.resolve(),args.resolution_ps,
               dict(direct=args.reuse_direct,libcharx=args.reuse_libcharx))
    print(result['status'])
