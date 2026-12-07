"""Measure a second long assertion when 812 ps is too short to observe output slew."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess

from m02_7t_dff_catalog import load,read,ref
from m02_async_output_arc import add_arc, measure, sta_assertion
from m02_ibex_finish_from_floorplan import checked,save
from m02_measure_async_pulse import stimulus
from m02_pulse_recapture import classify_recapture
from m02_verify_async_pulse import verify_sweep


def acquire(request_path,output):
    request=read(request_path)
    binding=request['extractedPulseEvidence']
    original=load(load(binding)['request'])
    policy=verify_sweep(original,binding)
    output.mkdir(parents=True,exist_ok=True)
    with (output/'acquire.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        record=output/'wide-trial.json'
        if record.exists():
            extra=read(record)
        else:
            deck,wave,log=(output/n for n in ('run.cir','waveform.dat','ngspice.log'))
            deck.write_text(stimulus(original,1200,policy['loadFf']))
            env=dict(os.environ,HOME=str(output),SPICE_SCRIPTS=str(checked(original['spinit']).parent),OMP_NUM_THREADS='1')
            with log.open('w') as stream:
                subprocess.run([checked(original['ngspice']),'-b',deck.name],cwd=output,env=env,
                               stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=120)
            state=classify_recapture(wave,1200,request['asyncControl']['kind']=='set')
            extra=dict(sweep=binding,widthPs=1200,trial=dict(state=state,deck=ref(deck),waveform=ref(wave),log=ref(log)))
        observed=measure(request,extra)
        if not record.exists():
            save(record,extra)
        result=dict(request=ref(request_path),extra=ref(record),measurement=observed)
        path=output/'assertion.json'
        if path.exists() and read(path)!=result:
            raise ValueError('Stored wide-assertion measurement changed')
        save(path,result)
        publication=request_path.parent/'published-check.json'
        if publication.is_file():
            proof=read(publication)
            if load(proof['characterization'])['request']['sha256'] != ref(request_path)['sha256']:
                raise ValueError('Different platform characterization')
            lib=output/'candidate.lib'
            text=add_arc(request,checked(proof['liberty']),observed)
            if lib.exists() and lib.read_text()!=text:
                raise ValueError('Different archived assertion view')
            lib.write_text(text)
            sta=sta_assertion(request,lib,observed,output/'sta')
            save(output/'opensta-readback.json',dict(source=ref(record),base=proof['liberty'],
                 library=ref(lib),readback=sta))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    acquire(args.request.resolve(),args.output.resolve())
