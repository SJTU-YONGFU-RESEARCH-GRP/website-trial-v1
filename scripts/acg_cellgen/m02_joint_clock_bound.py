"""Replay a two-direction clock limit against its original pre-width library request."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
from pathlib import Path
import subprocess

import m02_dff_reverse_capture as direct
from dff_producer import require
from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_verify_joint_clock_width import verify
from m02_verify_reverse_capture import verify_trial


def trial_at_width(binding, width, dest, timeout, original=None):
    request = load(binding['request'])
    body = direct.challenge(request, binding['level'], width,
                            load(request['timingEvidence'])['conditions']['loadFarads'])
    provenance = {}
    if original is not None:
        require(checked(read(original)['deck']).read_text() == body, 'Original deck differs')
        provenance['repeatedTrial'] = ref(original)
    dest.mkdir(parents=True, exist_ok=True)
    deck, wave, log, receipt = (dest / name for name in ('run.cir','waveform.dat','ngspice.log','trial.json'))
    if not receipt.exists():
        deck.write_text(body)
        with log.open('w') as stream:
            subprocess.run([checked(request['ngspice']), '-b', deck.name], cwd=dest, timeout=timeout, check=True,
                           env=dict(os.environ, HOME=str(dest), SPICE_SCRIPTS=str(checked(request['spinit']).parent),
                                    OMP_NUM_THREADS='1'), stdout=stream, stderr=subprocess.STDOUT)
        state = direct.classify(wave, request['asyncControl']['kind'], binding['level'], width)
        save(receipt, dict(inputs=binding, widthPs=width, state=state, deck=ref(deck), waveform=ref(wave),
                           log=ref(log), **provenance))
    row = read(receipt)
    require(row['inputs']==binding and row['widthPs']==width and row.get('repeatedTrial')==provenance.get('repeatedTrial') and deck.read_text()==body
            and checked(row['deck'])==deck and checked(row['waveform'])==wave and checked(row['log'])==log,
            'Repeated trial has different inputs')
    return receipt


def repeat_endpoint(selected, original, dest, initialization=None):
    trial = read(original)
    receipt = trial_at_width(trial['inputs'], trial['widthPs'], dest, 300, original)
    if initialization is None:
        result = verify_trial(selected, receipt, dest/'independent')
    else:
        from m02_replay_clock_initialization import verify_endpoint
        result = verify_endpoint(selected,receipt,dest/'independent',initialization,300)
    require(result['agrees'] and result['direct']==trial['state'], 'Repeated endpoint changed')
    return ref(dest/'independent/comparison.json')


def check_measurement_parent(current, original, level, widths):
    parent = dict(current)
    if 'selectedQuietEvidence' in parent and 'selectedQuietEvidence' not in original:
        proof = load(parent.pop('selectedQuietEvidence'))
        inputs = load(proof['inputs'])
        source = inputs['cells'][parent['function']]
        release = load(load(inputs['qualification'])['releaseReadback'])
        require(source['master']==parent['master'] and release['cells'][parent['master']]['template']==source['request']
                and load(source['request'])==parent,'Different quiet measurement parent')
    if 'fullEventLoadEvidence' in parent and 'fullEventLoadEvidence' not in original:
        from m02_dff_full_load_producer import inputs
        _,row,_,_ = inputs(parent)
        parent = load(row['template'])
    for annotation in ('clockWidthEvidence','selectedAssertionEvidence'):
        if annotation not in original:
            parent.pop(annotation,None)
    require(parent==original, 'Different physical or electrical parent')
    from m02_verify_reverse_capture import reverse_data
    from m02_measure_dff_clock_pulse import stimulus
    from m02_crosscheck_dff_clock_pulse import bench
    for width in widths:
        for fixture in (direct.challenge, reverse_data, stimulus, bench):
            def deck(request):
                return fixture(request,level,width,load(request['timingEvidence'])['conditions']['loadFarads'])
            require(deck(current)==deck(original),'Clock measurement stimulus changed between selected and parent')


def replay(base, folder):
    with (folder/'joint-bound.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        inputs = read(folder/'joint-source.json')
        joint_file = checked(inputs['joint'])
        joint = read(joint_file)
        selected = checked(inputs['selectedDelivery']).parent
        bracket = load(joint['reverseBracket'])
        screen = checked(bracket['screen'])
        initialization = checked(bracket['initialization']) if 'initialization' in bracket else None
        verify(selected, screen, joint_file.parent, 300, initialization)
        checked(inputs['joint'])
        master, level = joint['master'], joint['level']
        cell = load(joint['selected'])['cells'][master]
        previous = load(cell['source'])
        parent = read(base/'delivery.json')
        pair = load(parent['inputs'])['pair'][master]
        current = load(cell['template'])
        original = load(pair['template'])
        require(previous['request']==pair['template'] and previous['baseLiberty']==pair['liberty']
                and previous['candidate']==parent['candidate'] and current['clockWidthEvidence']==cell['source'],
                'Different physical or electrical parent')
        old = load(previous['bounds'][level]['source'])
        policy = old['policy']
        lo, hi = bracket['failPassBracketPs']
        check_measurement_parent(current, original, level, (lo,hi))
        require(old['repeatedStatesAgree'] and policy['passDirection']=='increasing' and policy['repeats']>=2
                and policy['constraintAcceptanceCriterion']=={'kind':'state_only'}
                and (hi-lo)*1e-12<=policy['resolutionSeconds'] and joint['passed'] and hi==joint['testedWidthPs'],
                'Bracket does not meet original measurement contract')
        def repeats(item):
            width, first = item
            original_trial = checked(load(first)['inputs']['trial'])
            return [first] + [repeat_endpoint(selected, original_trial, folder/f'repeat-{n}'/str(width),initialization)
                              for n in range(2, policy['repeats']+1)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = dict(zip(map(str,(lo,hi)), pool.map(repeats, zip((lo,hi), bracket['endpoints']))))
        result = dict(candidate=parent['candidate'], master=master, request=pair['template'], level=level,
                      policy=policy, endpointsPs=[lo,hi], endpointRepeats=rows, joint=inputs['joint'],
                      repeatedStatesAgree=True)
        proof = folder/'repeated-bounds.json'
        if proof.exists():
            require(read(proof)==result, 'Previous joint measurement differs')
        else:
            save(proof,result)
        save(folder/'workflow.json',dict(delivery=ref(base/'delivery.json'),candidate=parent['candidate'],
             master=master,level=level,status='measured',proof=ref(proof)))
        return result


def build_joint(selected, joint_file, output, other_level=None):
    from m02_dff_clock_width_view import build
    selected_widths = ref(selected/'web/dff-clock-widths.json')
    delivery = read(selected/'delivery.json')
    jobs = {}
    for file in [joint_file] + ([other_level] if other_level is not None else []):
        joint = read(file)
        level = joint['level']
        require(level in ('high','low') and level not in jobs
                and joint['passed'] and joint['candidate']==delivery['candidate']
                and joint['selected']==selected_widths, 'Different candidate or duplicate clock level')
        if jobs:
            require(joint['master']==master, 'Clock limits belong to different cells')
        master = joint['master']
        jobs[level] = file
    previous = load(load(selected_widths)['cells'][master]['source'])
    folders = {k:checked(v['source']).parent for k,v in previous['bounds'].items()}
    parents = {checked(read(folders[level]/'workflow.json')['delivery']).parent for level in jobs}
    require(len(parents)==1,'Clock bounds use different measurement parents')
    base, = parents
    for level,file in jobs.items():
        parent = output if len(jobs)==1 else output/level
        folder = parent/'bidirectional-bound'
        folder.mkdir(parents=True,exist_ok=True)
        binding = dict(selectedDelivery=ref(selected/'delivery.json'),joint=ref(file))
        source = folder/'joint-source.json'
        if source.exists():
            require(read(source)==binding,'Output belongs to another job')
        else:
            save(source,binding)
        folders[level] = folder
    build(base,master,folders.values(),output/'view')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('selected','joint','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--other-level',type=Path,help='Apply the other clock polarity correction to the same cell and Liberty')
    args=parser.parse_args()
    build_joint(args.selected.resolve(),args.joint.resolve(),args.output.resolve(),
                args.other_level.resolve() if args.other_level else None)
