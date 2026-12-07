"""Locate state-only recovery and removal endpoints in a web candidate's archived DFF trials."""
import argparse
import fcntl
import json
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_pex_event import read_sources
from m02_dff_release_crosscheck import replay_trial
from m02_dff_state_boundaries import state_bounds, trial_state
from m02_ibex_finish_from_floorplan import save
from sequential_bridge_contract import expected_metrics


def screen(source):
    web = read(source)
    selection = load(web['releaseReadback'])
    chain = load(web['chain'])
    require(chain['view']['data']['id']==web['candidate'] and
            selection['coordinate']==chain['coordinate']==web['coordinate'], 'Wrong web selection')
    plan = load(web['plan'])
    require(selection['liberty']==plan['branches']['treatment']['liberty'],'Wrong selected Liberty')
    cells = {}
    roles = set()
    for master, selected in selection['cells'].items():
        req = load(selected['template'])
        role = req['asyncControl']['kind']
        require(role not in roles and req['master']==master and req['function']=='DFF_'+role.upper(),
                'Unexpected selected DFF')
        roles.add(role)
        control = {'reset':'R','set':'S'}[role]
        contract = read_sources({'reset':16,'set':0}[role])[0]['contract']
        metrics = {m['identity']:m for m in expected_metrics(contract).values()}
        pins = dict(C=req['pins']['CLK'], D=req['pins']['D'], Q=req['pins']['Q'])
        pins[control] = req['pins']['async']
        paths = {}
        require(set(req['releaseEvidence'])=={'direct','libcharx'}, 'Missing release stimulus')
        timing = load(req['timingEvidence'])['conditions']
        for engine, binding in req['releaseEvidence'].items():
            scan = load(binding)
            base = load(scan['request'])
            require(scan['engine']==engine and scan['master']==master==req['master'] and
                    all(k in req and req[k]==v for k,v in base.items())
                    and scan['loadFf']==timing['loadFarads']*1e15 and scan['fullRampPs']==timing['fullRampSeconds']*1e12
                    and scan['extracted']==req['extractedNetlist'] and scan['model']==req['modelEntry'],
                    'Wrong selected release scan')
            for key, trial in scan['trials'].items():
                replay_trial(base,int(key),scan['loadFf'],engine,trial)
            arcs = {}
            for kind in ('recovery','removal'):
                metric = metrics[kind+'_'+control]
                require(metric['bracketPolicy']['constraintAcceptanceCriterion']=={'kind':'state_only'}
                        and metric['bracketPolicy']['passDirection']=='increasing','Unsupported criterion')
                states = {}
                for key, trial in scan['trials'].items():
                    coord = -int(key) if kind=='recovery' else int(key)
                    states[coord] = trial_state(dict(trial,offsetPs=coord),metric,pins)
                bounds = state_bounds(states,metric['bracketPolicy']['resolutionSeconds']*1e12)
                arcs[kind] = dict(**bounds,states=states)
            paths[engine] = dict(scan=binding,arcs=arcs)
        cells[master] = dict(request=selected['template'],paths=paths)
    require(roles=={'reset','set'},'Expected both selected DFFs')
    return dict(qualification=ref(source),candidate=web['candidate'],coordinate=web['coordinate'],
                scope='Archived endpoint screening; no repeated-run qualification.',cells=cells)


def archive_screen(output, audit):
    # Concurrent roles can reach the same candidate before either starts sampling.
    with output.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if output.exists():
            require(read(output)==json.loads(json.dumps(audit)), 'Archived release screen differs from replay')
        else:
            save(output,audit)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    save(args.output,screen(args.qualification.resolve()))
