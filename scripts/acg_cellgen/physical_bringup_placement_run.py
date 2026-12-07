#!/usr/bin/env python3
"""One allocated <=120s, one-thread physical placement checkpoint; no retries."""
import argparse
import json
import os
import signal
import subprocess
import time
from pathlib import Path
from physical_bringup_placement import validate_request


def execute(ref,branch,output):
    request=validate_request(ref)
    if branch not in request['branches']:raise ValueError('unknown branch')
    output=Path(output)
    if not output.is_absolute() or any(c in str(output) for c in '{}\n\r'):raise ValueError('safe absolute output required')
    output.mkdir(parents=True,exist_ok=False)
    env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')}
    env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',ACG_PLACEMENT_REQUEST=ref['path'],
               ACG_PLACEMENT_REQUEST_SHA256=ref['sha256'],ACG_PLACEMENT_BRANCH=branch,
               ACG_PLACEMENT_OUTPUT=str(output/'native'))
    argv=[request['executable']['path'],'-exit','-threads','1','-python',request['helper']['path']]
    proc=None;code=None;status='failed';empty=False;start=time.monotonic()
    def cancel(signum,frame):raise KeyboardInterrupt('placement cancelled')
    previous={s:signal.getsignal(s) for s in (signal.SIGTERM,signal.SIGINT)}
    for s in previous:signal.signal(s,cancel)
    try:
        with (output/'stdout.log').open('wb') as log:
            blocked=signal.pthread_sigmask(signal.SIG_BLOCK,set(previous))
            try:
                proc=subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT,env=env,start_new_session=True)
                (output/'process.json').write_text(json.dumps({'pid':proc.pid,'pgid':proc.pid,'argv':argv})+'\n')
            finally:signal.pthread_sigmask(signal.SIG_SETMASK,blocked)
            try:
                code=proc.wait(timeout=request['policy']['timeoutSeconds'])
                status='completed' if code==0 else 'failed'
            except subprocess.TimeoutExpired:status='timeout'
    except KeyboardInterrupt:
        status='cancelled';raise
    finally:
        blocked=signal.pthread_sigmask(signal.SIG_BLOCK,set(previous))
        for s in previous:signal.signal(s,signal.SIG_IGN)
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
            except ProcessLookupError:empty=True
        for s,handler in previous.items():signal.signal(s,handler)
        report={'status':status,'returnCode':code,'elapsedSeconds':time.monotonic()-start,'groupEmpty':empty,
                'branch':branch,'request':ref,'eligibleForPpa':False,'eligibleForFlow':False}
        (output/'execution.json').write_text(json.dumps(report,indent=2)+'\n')
    validate_request(ref)
    if status!='completed' or not empty:raise RuntimeError('placement failed/timeout/process remains')
    result=json.loads((output/'native/result.json').read_text())
    if result.get('branch')!=branch or result.get('eligibleForPpa') is not False or result.get('eligibleForFlow') is not False:raise ValueError('placement result scope mismatch')
    for name in ('placed.odb','placed.def'):
        if (output/'native/stage'/name).stat().st_size<=0:raise ValueError('empty placed database')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request',required=True);parser.add_argument('--request-sha256',required=True)
    parser.add_argument('--branch',choices=('reference','treatment'),required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();execute({'path':args.request,'sha256':args.request_sha256},args.branch,args.output)
