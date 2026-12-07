"""Verify a reverse-limited clock width in both capture directions on the selected DFF."""
import argparse
import fcntl
import os
import subprocess
from pathlib import Path

import m02_measure_dff_clock_pulse as forward
from dff_producer import require
from m02_7t_dff_catalog import read, load, ref
from m02_crosscheck_dff_clock_pulse import check
from m02_ibex_finish_from_floorplan import checked, save
from m02_verify_reverse_capture import verify_screen


def verify(release, screen_file, output, timeout, initialization=None):
    screen = read(screen_file)
    binding = screen['inputs']
    delivery = read(release/'delivery.json')
    qualification = load(delivery['qualification'])
    selected_file = release/'web/dff-clock-widths.json'
    selected = read(selected_file)
    request = load(binding['request'])
    master, level = request['master'], binding['level']
    cell = selected['cells'][master]
    bounds = load(cell['source'])['bounds'][level]
    require(delivery['qualification']==binding['qualification'] and qualification['candidate']==selected['candidate']
            and selected['plan']==qualification['plan'] and cell['template']==binding['request']
            and selected['liberty']==binding['library']==load(qualification['plan'])['branches']['treatment']['liberty']
            and request['clockWidthEvidence']==cell['source'] and bounds['openstaPs']==cell['openstaPs'][level],
            'Selected clock-width source differs')
    path=screen_file.parent/'independent'
    if initialization is None:
        verify_screen(release,screen_file,path)
    else:
        from m02_replay_clock_initialization import verify_bracket
        path=screen_file.parent/'independent-early'
        verify_bracket(release,screen_file,path,initialization,timeout)
    endpoints=read(path/'endpoints.json')
    lo,width=endpoints['failPassBracketPs']
    require(bounds['failPassPs'][1]==cell['openstaPs'][level]<=lo<width,
            'Requires a reverse limit more restrictive than the selected forward value')
    rev=load(endpoints['endpoints'][-1])
    expected='captured-held-recaptured'
    require(rev['widthPs']==width and rev['direct']==rev['independent']==expected,'Reverse pass missing')
    timing=load(request['timingEvidence'])['conditions']
    require(timing['fullRampSeconds']==20e-12,'Unsupported slew')
    cap=timing['loadFarads']
    identity=dict(candidate=qualification['candidate'],coordinate=qualification['coordinate'],qualification=delivery['qualification'],
                  master=master,request=binding['request'],level=level,loadFarads=cap,slew20to80Ps=12,classifier=ref(Path(forward.__file__)))
    deck,wave,log,trial=(output/n for n in ('forward.cir','waveform.dat','forward.log','trial.json'))
    body=forward.stimulus(request,level,width,cap)
    if not trial.exists():
        deck.write_text(body)
        with log.open('w') as stream:
            subprocess.run([str(checked(request['ngspice'])),'-b',deck.name],cwd=output,
                           env=dict(os.environ,HOME=str(output),SPICE_SCRIPTS=str(checked(request['spinit']).parent),
                                    OMP_NUM_THREADS='1'),stdout=stream,stderr=subprocess.STDOUT,timeout=timeout,check=True)
        state=forward.observe(wave,request['asyncControl']['kind'],level,width)
        save(trial,dict(inputs=identity,widthPs=width,state=state,deck=ref(deck),waveform=ref(wave),log=ref(log)))
    prior=read(trial)
    require(prior['inputs']==identity and prior['widthPs']==width and checked(prior['deck'])==deck and deck.read_text()==body
            and checked(prior['waveform'])==wave and checked(prior['log'])==log,'Forward trial differs')
    result=check(release,trial,output/'independent')
    passed=result['widthPs']==width and result['direct']==result['independent']==expected
    save(output/'joint-width.json',dict(candidate=selected['candidate'],master=master,level=level,selectedWidthPs=cell['openstaPs'][level],
         testedWidthPs=width,passed=passed,selected=ref(selected_file),forward=ref(output/'independent/comparison.json'),
         reverse=endpoints['endpoints'][-1],reverseBracket=ref(path/'endpoints.json'),
         scope='Both capture directions at the selected load, slew and PVT.'))
    require(passed,'Forward capture failed at reverse pass endpoint')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('release','screen','output'):
        parser.add_argument(key,type=Path)
    parser.add_argument('--timeout',type=int,default=300)
    parser.add_argument('--initialization',type=Path,help='Previously validated early initialization for this exact candidate and polarity')
    args=parser.parse_args()
    out=args.output.resolve()
    out.mkdir(exist_ok=True,parents=True)
    with (out/'joint.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        verify(args.release.resolve(),args.screen.resolve(),out,args.timeout,args.initialization.resolve() if args.initialization else None)
