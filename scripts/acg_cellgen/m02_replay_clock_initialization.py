"""Apply a validated clock initialization to another pulse width of the same selected cell."""
import os
from pathlib import Path
import subprocess
from concurrent.futures import ThreadPoolExecutor

import m02_check_reverse_initialization as init
from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import checked, save
from dff_producer import require


def verify_endpoint(release, trial_path, output, calibration, timeout):
    source = read(calibration)
    original = checked(source['inputs']['trial'])
    require(calibration.name=='comparison.json' and source['agrees'] and source['initialClockPs']==2500,
            'Missing independently validated initialization')
    init.run(release, original, calibration.parent, timeout)
    trial = read(trial_path)
    bind = trial['inputs']
    require(read(original)['inputs']==bind, 'Initialization belongs to another candidate, cell or clock level')
    width = trial['widthPs']
    require(type(width) is int and 25<=width<=1600,'Unsupported width')
    req = load(bind['request'])
    level = bind['level']
    kind = req['asyncControl']['kind']
    cap = load(req['timingEvidence'])['conditions']['loadFarads']
    require(checked(trial['deck']).read_text()==init.direct.challenge(req,level,width,cap)
            and init.direct.classify(checked(trial['waveform']),kind,level,width)==trial['state'],
            'Direct endpoint differs')
    checked(trial['log'])
    expected = init.earlier_clock(init.reverse_data(req,level,width,cap),req['pins']['CLK'])
    output.mkdir(parents=True,exist_ok=True)
    receipt,deck,wave,log = (output/name for name in ('comparison.json','early.cir','waveform.dat','ngspice.log'))
    inputs = dict(trial=ref(trial_path),initialization=ref(calibration),executor=ref(Path(__file__).resolve()))
    if receipt.exists():
        prior = read(receipt)
        require(prior['inputs']==inputs and checked(prior['deck'])==deck and deck.read_text()==expected
                and checked(prior['waveform'])==wave and checked(prior['log'])==log,'Stored independent endpoint differs')
    else:
        deck.write_text(expected)
        with log.open('w') as stream:
            subprocess.run([checked(req['ngspice']),'-b',deck.name],cwd=output,stdout=stream,stderr=subprocess.STDOUT,
                           env=dict(os.environ,HOME=str(output),SPICE_SCRIPTS=str(checked(req['spinit']).parent),
                                    OMP_NUM_THREADS='1'),timeout=timeout,check=True)
    observed = init.classify(wave,kind=='reset',level,width)
    result = dict(inputs=inputs,request=bind['request'],widthPs=width,capture=bind['capture'],
                  deck=ref(deck),waveform=ref(wave),log=ref(log),direct=trial['state'],independent=observed,
                  agrees=observed==trial['state'])
    if receipt.exists(): require(read(receipt)==result,'Independent endpoint changed')
    else: save(receipt,result)
    return result


def verify_bracket(release, screen_file, output, calibration, timeout):
    screen=read(screen_file)
    lo,hi=screen['failPassBracketPs']
    require(0<hi-lo<=10, 'Unresolved direct bracket')
    def replay(pair):
        width,state=pair
        trial=checked(screen['trials'][str(width)])
        require(read(trial)['inputs']==screen['inputs'] and read(trial)['widthPs']==width,'Different direct endpoint')
        row=verify_endpoint(release,trial,output/str(width),calibration,timeout)
        require(row['agrees'] and row['independent']==state,'Independent bracket differs')
        return ref(output/str(width)/'comparison.json')
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows=list(pool.map(replay,[(lo,'failed-state-sequence'),(hi,'captured-held-recaptured')]))
    save(output/'endpoints.json',dict(screen=ref(screen_file),initialization=ref(calibration),
                                    failPassBracketPs=[lo,hi],endpoints=rows))
