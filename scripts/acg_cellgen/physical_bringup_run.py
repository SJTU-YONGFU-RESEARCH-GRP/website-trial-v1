#!/usr/bin/env python3
"""One explicitly allocated physical checkpoint; never called by public routes."""
import argparse
import json
import os
import signal
import subprocess
import time
from pathlib import Path
from physical_bringup_prepare import checked


def execute(preparation, executable, native, branch, output, timeout=120):
    if branch not in ('reference','treatment') or type(timeout) is not int or not 1 <= timeout <= 120:
        raise ValueError('one branch, <=120s checkpoint required')
    for ref in (preparation,executable,native): checked(ref)
    prepared=json.loads(checked(preparation))
    if not prepared['ready']: raise ValueError('physical package not ready')
    for ref in prepared['sourceFiles']: checked(ref)
    expected=[Path(__file__).with_name(n).resolve() for n in ('physical_bringup_prepare.py','support_role_resolver.py')]
    if [Path(r['path']).resolve() for r in prepared['sourceFiles']] != expected: raise ValueError('helper import closure mismatch')
    if Path(native['path']).resolve() != Path(__file__).with_name('physical_bringup_native.py').resolve(): raise ValueError('native helper identity mismatch')
    output=Path(output)
    if any(c in str(output) for c in '{}\n\r') or not output.is_absolute():raise ValueError('absolute safe output required')
    output.mkdir(parents=True,exist_ok=False)
    env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')}
    env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',ACG_PHYSICAL_PREPARATION=preparation['path'],
               ACG_PHYSICAL_PREPARATION_SHA256=preparation['sha256'],ACG_PHYSICAL_BRANCH=branch,
               ACG_PHYSICAL_OUTPUT=str(output/'native'))
    proc=None;start=time.monotonic();status='failed';code=None;cleanup=False
    def cancel(signum,frame):raise KeyboardInterrupt('physical checkpoint cancelled')
    previous={s:signal.getsignal(s) for s in (signal.SIGTERM,signal.SIGINT)}
    for s in previous:signal.signal(s,cancel)
    try:
        with (output/'stdout.log').open('wb') as log:
            blocked=signal.pthread_sigmask(signal.SIG_BLOCK,set(previous))
            try:
                proc=subprocess.Popen([executable['path'],'-exit','-threads','1','-python',native['path']],
                                      stdout=log,stderr=subprocess.STDOUT,env=env,start_new_session=True)
                (output/'process.json').write_text(json.dumps({'pid':proc.pid,'pgid':proc.pid})+'\n')
            finally:signal.pthread_sigmask(signal.SIG_SETMASK,blocked)
            try:
                code=proc.wait(timeout=timeout)
                status='completed' if code==0 else 'failed'
            except subprocess.TimeoutExpired:status='timeout'
    except KeyboardInterrupt:
        status='cancelled'
        raise
    finally:
        blocked=signal.pthread_sigmask(signal.SIG_BLOCK,set(previous))
        for sig in previous:signal.signal(sig,signal.SIG_IGN)
        signal.pthread_sigmask(signal.SIG_SETMASK,blocked)
        if proc is not None:
            try:os.killpg(proc.pid,signal.SIGTERM)
            except ProcessLookupError:pass
            try:proc.wait(timeout=2)
            except subprocess.TimeoutExpired:pass
            try:os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            try:proc.wait(timeout=2)
            except subprocess.TimeoutExpired:pass
            try:os.killpg(proc.pid,0)
            except ProcessLookupError:cleanup=True
        for s,handler in previous.items():signal.signal(s,handler)
        report={'status':status,'returnCode':code,'elapsedSeconds':time.monotonic()-start,
                'groupEmpty':cleanup,'diagnosticOnly':True,'eligibleForPpa':False,'eligibleForFlow':False,
                'branch':branch,'preparation':preparation,'executable':executable,'native':native}
        (output/'execution.json').write_text(json.dumps(report,indent=2)+'\n')
    for ref in (preparation,executable,native,*prepared['sourceFiles']):checked(ref)
    if status!='completed' or not cleanup:raise RuntimeError('physical checkpoint failed or process group remains')
    checkpoint=json.loads((output/'native'/'checkpoint.json').read_text())
    if checkpoint.get('branch')!=branch or checkpoint.get('eligibleForPpa') is not False or checkpoint.get('eligibleForFlow') is not False: raise ValueError('checkpoint scope mismatch')
    for name in ('floorplan.odb','floorplan.def'):
        if (output/'native'/name).stat().st_size<=0: raise ValueError('empty physical output')
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('preparation','executable','native'):
        p.add_argument('--'+name,required=True);p.add_argument('--'+name+'-sha256',required=True)
    p.add_argument('--branch',choices=('reference','treatment'),required=True)
    p.add_argument('--output',required=True,type=Path)
    a=p.parse_args();refs=[{'path':getattr(a,n),'sha256':getattr(a,n+'_sha256')} for n in ('preparation','executable','native')]
    execute(*refs,a.branch,a.output)
if __name__=='__main__':main()
