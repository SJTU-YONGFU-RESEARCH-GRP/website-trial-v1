"""Repeat a two-path DFF clock bracket under the selected contract's endpoint policy."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import subprocess

from dff_producer import require
from m02_7t_dff_catalog import read, ref
from m02_crosscheck_dff_clock_pulse import check

from m02_ibex_finish_from_floorplan import checked, save
from m02_measure_dff_clock_pulse import observe, stimulus
from m02_verify_dff_clock_bounds import verify


def direct_trial(original, dest, probe_width=None):
    trial=read(original)
    identity=trial['inputs']
    req=read(checked(identity['request']))
    level=identity['level']
    require(checked(trial['deck']).read_text()==stimulus(req,level,trial['widthPs'],identity['loadFarads']),'input deck differs')
    width=trial['widthPs'] if probe_width is None else probe_width
    origin='repeatedTrial' if probe_width is None else 'sourceTrial'
    contents=stimulus(req,level,width,identity['loadFarads'])
    dest.mkdir(parents=True,exist_ok=True)
    deck,wave,log=(dest/n for n in ('run.cir','waveform.dat','ngspice.log'))
    receipt=dest/'trial.json'
    if receipt.exists():
        old=read(receipt)
        require(old['inputs']==identity and old['widthPs']==width and old[origin]==ref(original) and
                checked(old['deck'])==deck and deck.read_text()==contents and checked(old['waveform'])==wave and
                checked(old['log'])==log,'repeat inputs changed')
    else:
        deck.write_text(contents)
        with log.open('w') as fp:
            subprocess.run([checked(req['ngspice']),'-b',deck.name],cwd=dest,timeout=150,check=True,
                env=dict(os.environ,HOME=str(dest),SPICE_SCRIPTS=str(checked(req['spinit']).parent),OMP_NUM_THREADS='1'),
                stdout=fp,stderr=subprocess.STDOUT)
    state=observe(wave,req['asyncControl']['kind'],level,width)
    result=dict(inputs=identity,widthPs=width,state=state,deck=ref(deck),waveform=ref(wave),log=ref(log),
                **{origin:ref(original)})
    if receipt.exists():require(old==result,'repeat waveform classification changed')
    else:save(receipt,result)
    return receipt


def repeat(release,folder,shared=False):
    target=folder/'shared-screen' if shared else folder
    target.mkdir(exist_ok=True)
    with (target/'repeat.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        pair=verify(release,folder)
        if not shared:
            require(pair['bothPathsBracketed'],'independent endpoints do not verify the direct bracket')
        screen=read(checked(pair['screen']))
        identity=screen['inputs']
        req=read(checked(identity['request']))
        kind=req['asyncControl']['kind']
        index_file=Path(__file__).resolve().parents[2]/'evidence/acg-m02-four-coordinate-release-v1/dff-release-aperture-v1/clock-width-contracts.json'
        binding=read(index_file)
        audit=checked(binding['audit'])
        require(binding['audit']['sha256']=='803f58bef0f94347318fb725aee87eecf7c44c29e6b4099c5258a7dd9cb6c5b5','different event inventory')
        record=binding['cells'][kind]
        row,=[r for r in read(audit)['rows'] if r['index']==record['index'] and r['variant']==kind]
        require(row['caseRef']==record['case'],'different case for selected clock contract')
        c=read(checked(record['case']))['entry']['contract']
        key='pulse_C_'+pair['level']
        policy=c['bracketPolicies'][key]
        require(c['kind']==f'rising_{kind}_dff' and c['conditions']==[dict(req['conditions'],vssV=0.)]
            and c['grids']['loadsFarads']==[identity['loadFarads']] and
            c['grids']['slewsSeconds']==[identity['slew20to80Ps']*1e-12] and
            policy['constraintAcceptanceCriterion']=={'kind':'state_only'} and policy['passDirection']=='increasing',
            'protocol conditions differ')
        lo,hi=pair['directFailPassPs']
        endpoints=dict(pair['endpoints'])
        first_trials=dict(screen['trials'])
        if shared:
            failed,passed='failed-state-sequence','captured-held-recaptured'
            require(not pair['bothPathsBracketed'] and endpoints[str(hi)]['direct']==endpoints[str(hi)]['independent']==passed
                    and endpoints[str(lo)]['direct']==failed and endpoints[str(lo)]['independent']==passed,
                    'Expected disagreement at the original failure endpoint only')
            # Prefer existing trials, then test the lowest width permitted by the resolution once.
            candidates=sorted(int(w) for w,r in screen['trials'].items()
                              if 0<int(w)<lo and (hi-int(w))*1e-12<=policy['resolutionSeconds']
                              and read(checked(r))['state']==failed)
            limit = max(25,hi-math.floor(policy['resolutionSeconds']*1e12+1e-10))
            if limit < lo and str(limit) not in first_trials:
                candidates.append(limit)
            tested={}
            for width in candidates:
                if str(width) not in first_trials:
                    first_trials[str(width)] = ref(direct_trial(checked(first_trials[str(lo)]),target/str(width)/'direct',width))
                first=checked(first_trials[str(width)])
                require(read(first)['inputs']==identity and read(first)['widthPs']==width,'Different shared trial')
                directory=target/str(width)
                comparison=check(release,first,directory)
                tested[str(width)]=ref(directory/'comparison.json')
                if comparison['direct']==comparison['independent']==failed:
                    lo=width
                    endpoints[str(lo)]=dict(direct=failed,receipt=ref(directory/'comparison.json'))
                    break
            else:
                unresolved=dict(candidate=pair['candidate'],master=pair['master'],level=pair['level'],
                                original=ref(folder/'paired-endpoints.json'),resolutionSeconds=policy['resolutionSeconds'],
                                lowerLimitPs=limit,upperPassPs=hi,tested=tested,repeatedStatesAgree=False,endpointsPs=None)
                save(target/'unresolved.json',unresolved)
                return unresolved
        require((hi-lo)*1e-12<=policy['resolutionSeconds'] and policy['repeats']>=2,'endpoint resolution or repeats')
        rows={}
        for width in (lo,hi):
            first=checked(first_trials[str(width)])
            checks=[endpoints[str(width)]['receipt']]
            for n in range(2,policy['repeats']+1):
                dest=target/f'repeat-{n}'/str(width)
                receipt=direct_trial(first,dest/'direct')
                check(release,receipt,dest/'independent')
                checks.append(ref(dest/'independent/comparison.json'))
            rows[str(width)]=checks
        verified=all(all(read(checked(x))['agrees'] and read(checked(x))['direct']==endpoints[w]['direct']
                     for x in reports) for w,reports in rows.items())
        result=dict(candidate=pair['candidate'],coordinate=pair['coordinate'],master=pair['master'],metric=key,
                    pair=ref(folder/'paired-endpoints.json'),policy=policy,endpointsPs=[lo,hi],
                    endpointRepeats=rows,repeatedStatesAgree=verified,scope='Selected PVT, slew, load and capture direction.')
        output=target/'repeated-bounds.json'
        if output.exists():require(read(output)==result,'previous repeat evidence differs')
        else:save(output,result)
        if shared:
            workflow = target/'workflow.json'
            entry = dict(delivery=ref(release/'delivery.json'), candidate=pair['candidate'],
                         master=pair['master'], level=pair['level'],
                         status='measured' if verified else 'unresolved', proof=ref(output))
            if workflow.exists():
                prior = read(workflow)
                original = read(checked(prior['delivery']))
                require(original['candidate'] == pair['candidate']
                        and original['qualification'] == identity['qualification']
                        and read(checked(original['inputs']))['pair'][pair['master']]['template'] == identity['request']
                        and prior == dict(entry, delivery=prior['delivery']), 'Different shared width workflow')
            else:
                save(workflow, entry)
        return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('release',type=Path)
    p.add_argument('screen_directory',type=Path)
    a=p.parse_args()
    print(repeat(a.release.resolve(),a.screen_directory.resolve())['repeatedStatesAgree'])
