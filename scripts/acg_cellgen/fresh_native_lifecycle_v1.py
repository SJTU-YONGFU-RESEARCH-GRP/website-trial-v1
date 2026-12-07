"""Fresh single-session native lifecycle; controller needs an outer hard bound.

No scientific interpretation or persistent success cache. TERM/INT/ALRM cannot
interrupt child registration or group cleanup. Descendant sessions require the
separate whole-controller supervisor; this helper owns the registered group.
"""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import time

SIGNALS={signal.SIGTERM,signal.SIGINT,signal.SIGALRM}

class Cancelled(RuntimeError):pass


def live_members(pgid):
    result=[]
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields=path.read_text().rsplit(')',1)[1].split()
            if int(fields[2])==pgid and fields[0]!='Z':result.append(int(path.parent.name))
        except FileNotFoundError:continue
        except (OSError,ValueError,IndexError) as error:raise RuntimeError('incomplete live group observation') from error
    return sorted(result)


def run_native(argv,log,timeout,process):
    if not isinstance(argv,list) or not argv or not all(isinstance(x,str) for x in argv):raise ValueError('argument array required')
    if type(timeout) not in (float,int) or not math.isfinite(timeout) or timeout<=0:raise ValueError('finite positive timeout required')
    child=None;start=time.monotonic();received=[];old={};cleanup=False
    def cancel(sig,frame):
        received.append(sig)
        if not cleanup:raise Cancelled('controller received signal '+str(sig))
    original_mask=signal.pthread_sigmask(signal.SIG_BLOCK,SIGNALS)
    try:
        for sig in SIGNALS:old[sig]=signal.signal(sig,cancel)
        try:
            with Path(log).open('xb') as stream:
                child=subprocess.Popen(argv,stdout=stream,stderr=subprocess.STDOUT,
                    start_new_session=True,env=dict(os.environ,OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1'),
                    preexec_fn=lambda:signal.pthread_sigmask(signal.SIG_SETMASK,original_mask))
                process.update(pid=child.pid,pgid=child.pid,argv=list(argv),
                    affinity=sorted(os.sched_getaffinity(child.pid)))
                print(json.dumps(process),flush=True)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK,original_mask)
        process['exitCode']=child.wait(timeout=timeout)
        if process['exitCode']!=0:raise RuntimeError('native exit '+str(process['exitCode']))
    finally:
        # Set cleanup before blocking, so any signal at that boundary merely
        # records cancellation. KILL the group even if its leader already exited.
        cleanup=True
        signal.pthread_sigmask(signal.SIG_BLOCK,SIGNALS)
        try:
            if child is not None:
                for sig in (signal.SIGTERM,signal.SIGKILL):
                    try:os.killpg(child.pid,sig)
                    except ProcessLookupError:pass
                    if sig==signal.SIGTERM:time.sleep(.1)
                try:process['exitCode']=child.wait(timeout=2)
                except subprocess.TimeoutExpired:raise RuntimeError('native leader remains after KILL')
                until=time.monotonic()+1
                members=live_members(child.pid)
                while members and time.monotonic()<until:
                    time.sleep(.01);members=live_members(child.pid)
                process.update(groupAbsent=not members,liveMembers=members,
                    elapsedSeconds=time.monotonic()-start)
                if members:raise RuntimeError('native group cleanup uncertain')
        finally:
            # Deliver queued signals while our non-raising cleanup handler is
            # still installed, then restore caller handlers and mask.
            signal.pthread_sigmask(signal.SIG_SETMASK,original_mask)
            process['receivedSignals']=list(received)
            for sig,handler in old.items():signal.signal(sig,handler)
    if received:raise Cancelled('controller cancelled after protected cleanup')
