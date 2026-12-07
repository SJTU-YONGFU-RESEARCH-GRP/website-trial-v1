"""Exercise the exact clock width read back by OpenSTA on the selected library."""
import argparse
import fcntl
import os
import subprocess
from pathlib import Path

import m02_dff_reverse_capture as protocol
from m02_verify_reverse_capture import verify_screen, verify_trial
from m02_ibex_finish_from_floorplan import checked, save
from m02_7t_dff_catalog import read, load, ref
from dff_producer import require


def exercise(release, screen, output, timeout):
    qualification = read(release/'delivery.json')['qualification']
    candidate = load(qualification)
    selected = read(release/'web/dff-clock-widths.json')
    binding = read(screen)['inputs']
    request = load(binding['request'])
    master, level = request['master'], binding['level']
    cell = selected['cells'][master]
    require(qualification==binding['qualification'] and candidate['candidate']==selected['candidate']
            and selected['plan']==candidate['plan'] and selected['liberty']==binding['library']
            and selected['liberty']==load(candidate['plan'])['branches']['treatment']['liberty']
            and cell['source']==request['clockWidthEvidence'] and cell['template']==binding['request'],
            'Clock readback belongs to another candidate')
    verify_screen(release, screen, screen.parent/'independent')
    width = cell['openstaPs'][level]
    require(width==load(cell['source'])['bounds'][level]['openstaPs'] and int(width)==width
            and 25<=width<=1600,'Unsupported or mismatched selected pulse width')
    width = int(width)
    deck, wave, log, trial = (output/name for name in ('run.cir','waveform.dat','ngspice.log','trial.json'))
    body = protocol.challenge(request,level,width,load(request['timingEvidence'])['conditions']['loadFarads'])
    if not trial.exists():
        deck.write_text(body)
        with log.open('w') as stream:
            subprocess.run([str(checked(request['ngspice'])),'-b',deck.name],cwd=output,
                           env=dict(os.environ,HOME=str(output),SPICE_SCRIPTS=str(checked(request['spinit']).parent),
                                    OMP_NUM_THREADS='1'),stdout=stream,stderr=subprocess.STDOUT,timeout=timeout,check=True)
        state = protocol.classify(wave,request['asyncControl']['kind'],level,width)
        save(trial,dict(inputs=binding,widthPs=width,state=state,deck=ref(deck),waveform=ref(wave),log=ref(log)))
    prior = read(trial)
    require(prior['inputs']==binding and prior['widthPs']==width and checked(prior['deck'])==deck
            and deck.read_text()==body and checked(prior['waveform'])==wave and checked(prior['log'])==log,
            'Archived exact-width trial differs')
    result = verify_trial(release,trial,output/'independent')
    passed = result['agrees'] and result['direct']=='captured-held-recaptured'
    save(output/'selected-width.json',dict(candidate=candidate['candidate'], master=master,level=level,
         selectedWidthPs=width,webReadback=ref(release/'web/dff-clock-widths.json'),endpoints=ref(screen.parent/'independent/endpoints.json'),
         comparison=ref(output/'independent/comparison.json'),executor=ref(Path(__file__).resolve()),passed=passed))
    require(passed,'Selected width failed the reverse capture test')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('release','screen','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--timeout',type=int,default=300)
    args=parser.parse_args()
    if args.timeout<=0:
        parser.error('timeout must be positive')
    root=args.output.resolve()
    root.mkdir(parents=True,exist_ok=True)
    with (root/'selected-width.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        exercise(args.release.resolve(),args.screen.resolve(),root,args.timeout)
