"""Check both ends of a completed PEX clock pulse search against independent LibCharX trials."""
import argparse
import fcntl
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import read, ref
from m02_crosscheck_dff_clock_pulse import check
from m02_ibex_finish_from_floorplan import checked, save


def verify(release, folder):
    with (folder/'paired-endpoints.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return verify_locked(release,folder)


def verify_locked(release,folder):
    screen_path=folder/'screen.json'
    screen=read(screen_path)
    bracket=screen['failPassBracketPs']
    widths=screen['evaluatedEndpointsPs']
    require(isinstance(widths,list) and len(widths)==2 and 0<widths[0]<widths[1],
            'invalid direct endpoint widths')
    if bracket is None:
        require(widths==[25,1600], 'unexpected bounds for inconclusive direct search')
    else:
        require(widths==bracket and bracket[1]-bracket[0]<=10, 'direct bracket wider than 10 ps')
    rows={}
    for width in widths:
        path=checked(screen['trials'][str(width)])
        trial=read(path)
        wanted=trial['state']
        require(trial['inputs']==screen['inputs'] and trial['widthPs']==width and
                wanted in ('failed-state-sequence','captured-held-recaptured'),'direct endpoint differs')
        output=folder/f'independent-{width}'
        comparison=check(release,path,output)
        rows[str(width)]={'direct':wanted,'independent':comparison['independent'],'receipt':ref(output/'comparison.json')}
    has_transition=[row['direct'] for row in rows.values()]==['failed-state-sequence','captured-held-recaptured']
    require(has_transition==(bracket is not None), 'direct bracket and endpoint states disagree')
    same=all(row['direct']==row['independent'] for row in rows.values())
    dest=folder/'paired-endpoints.json'
    existing=read(dest) if dest.exists() else None
    observed=dict(rows)
    for width_key,binding in screen['trials'].items():
        w=int(width_key)
        directory=folder/f'independent-{w}'
        if existing is not None and width_key not in existing['pairedTrials']:
            continue
        if w==0 or width_key in observed or not (directory/'comparison.json').is_file():
            continue
        trial_path=checked(binding)
        require(read(trial_path)['inputs']==screen['inputs'] and read(trial_path)['widthPs']==w,
                'auxiliary trial does not match the direct search')
        comparison=check(release,trial_path,directory)
        observed[width_key]=dict(direct=comparison['direct'],independent=comparison['independent'],
                                 receipt=ref(directory/'comparison.json'))
    failed=[int(w) for w,r in observed.items() if r['direct']==r['independent']=='failed-state-sequence']
    passed=[int(w) for w,r in observed.items() if r['direct']==r['independent']=='captured-held-recaptured']
    shared=None
    if failed and passed and max(failed)<min(passed):
        shared=[max(failed),min(passed)]
    result=dict(candidate=screen['inputs']['candidate'], coordinate=screen['inputs']['coordinate'],
                master=screen['inputs']['master'], level=screen['inputs']['level'],screen=ref(screen_path),
                directFailPassPs=bracket, endpoints=rows, pairedTrials=observed, sharedObservedFailPassPs=shared, endpointStatesAgree=same, bothPathsBracketed=has_transition and same,
                scope='One model, PVT, load, slew and capture direction. Endpoint trials use the same simulator.')
    if existing is not None:
        require(existing==result,'previous endpoint comparison differs')
    else: save(dest,result)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('release',type=Path)
    p.add_argument('screen_directory',type=Path)
    a=p.parse_args()
    print(verify(a.release.resolve(),a.screen_directory.resolve())['bothPathsBracketed'])
