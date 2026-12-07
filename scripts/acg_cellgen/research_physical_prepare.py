"""Offline platform cache publisher. Requires fresh owner GO; never invoked by HTTP."""
import argparse,json,os,signal,subprocess,tempfile,time,hashlib
from pathlib import Path
from research_admission import checked,read_json,exact
from research_physical_registry import load_request,key_for,validate_witness

class Cancelled(Exception):pass

def cancel(signum,frame):raise Cancelled('signal '+str(signum))

def execute(request_ref,owner_ref,output):
    request=load_request(request_ref)
    go=read_json(owner_ref)
    exact(go,('schemaVersion','request','operation','wallSeconds','threads'),'physical owner GO')
    if go!={'schemaVersion':'acg.latch-physical-owner-go.v1','request':request_ref,
           'operation':'read-only-geometry-and-retained-lvsdb','wallSeconds':30,'threads':1}:
        raise ValueError('fresh exact physical owner GO required')
    output=Path(output)
    if not output.is_absolute() or output.exists() or str(output.parent.resolve())!=str(output.parent):
        raise ValueError('new canonical private output directory required')
    output.mkdir(mode=0o700)
    tool=request['tool']['path'];checker=Path(__file__).with_name('research_physical_latch.py')
    argv=[tool,'-b','-r',str(checker),'-rd','request='+request_ref['path'],'-rd','request_sha256='+request_ref['sha256']]
    environment={'PATH':'/usr/bin:/bin','HOME':str(output),'LC_ALL':'C','QT_QPA_PLATFORM':'offscreen',
        'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1','KLAYOUT_NUM_THREADS':'1'}
    cpu=min(os.sched_getaffinity(0))
    started=time.monotonic();proc=None;cleanup={'groupEmpty':False};error=None;witness=None
    previous={s:signal.signal(s,cancel) for s in (signal.SIGTERM,signal.SIGINT)}
    try:
        with (output/'checker.log').open('xb') as log:
            blocked=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT})
            try:
                proc=subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT,env=environment,start_new_session=True,preexec_fn=lambda:os.sched_setaffinity(0,{cpu}))
            finally:signal.pthread_sigmask(signal.SIG_SETMASK,blocked)
            (output/'process.json').write_text(json.dumps({'pid':proc.pid,'pgid':proc.pid,'argv':argv,'threads':1,'cpuAffinity':[cpu]})+'\n')
            code=proc.wait(timeout=max(.01,25-(time.monotonic()-started)))
        if code:raise ValueError('read-only checker exit '+str(code))
        log=(output/'checker.log').read_bytes()
        if len(log)>1024*1024:raise ValueError('checker output bound exceeded')
        lines=[line[len('ACG_PHYSICAL_WITNESS='):] for line in log.decode().splitlines() if line.startswith('ACG_PHYSICAL_WITNESS=')]
        if len(lines)!=1:raise ValueError('one concrete physical witness required')
        witness=validate_witness(json.loads(lines[0]),request)
        load_request(request_ref);checked(owner_ref)
    except BaseException as exc:
        error=type(exc).__name__+': '+str(exc)
    finally:
        # Repeated signals cannot interrupt exact owned-group cleanup/persistence.
        for sig in previous:signal.signal(sig,signal.SIG_IGN)
        if proc is not None:
            try:os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            except OSError as exc:cleanup['killError']=str(exc)
            try:proc.wait(timeout=max(.01,30-(time.monotonic()-started)))
            except BaseException as exc:cleanup['reapError']=str(exc)
            try:os.killpg(proc.pid,0)
            except ProcessLookupError:cleanup['groupEmpty']=True
            except OSError as exc:cleanup['queryError']=str(exc)
        else:cleanup['groupEmpty']=True
        completion={'schemaVersion':'acg.latch-physical-execution.v1','request':request_ref,'ownerGo':owner_ref,
            'requestKey':key_for(request),'argv':argv,'elapsedSeconds':time.monotonic()-started,'error':error,
            'pid':proc.pid if proc else None,'cleanup':cleanup,'published':False}
        try:(output/'completion.json').write_text(json.dumps(completion,indent=2)+'\n')
        finally:
            for sig,handler in previous.items():signal.signal(sig,handler)
    if error or not cleanup['groupEmpty'] or completion['elapsedSeconds']>30:
        raise ValueError('physical preparation failed; retained completion and no registry published')
    # A registry is platform output, not an input PASS document or browser cache.
    def save(name,value):
        path=output/name
        with path.open('x') as f:json.dump(value,f,indent=2);f.write('\n')
        os.chmod(path,0o600)
        return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    load_request(request_ref)
    witness_ref=save('witness.json',witness)
    registry={'schemaVersion':'acg.platform-physical-registry.v1','records':[{'key':key_for(request),'request':request_ref,'witness':witness_ref}]}
    registry_ref=save('registry.json',registry)
    completion['published']=True;completion['registry']=registry_ref
    (output/'completion.json').write_text(json.dumps(completion,indent=2)+'\n')
    return registry_ref

def main():
    p=argparse.ArgumentParser()
    for name in ('request','request-sha256','owner-go','owner-go-sha256','output'):p.add_argument('--'+name,required=True)
    a=p.parse_args()
    print(json.dumps(execute({'path':a.request,'sha256':a.request_sha256},{'path':a.owner_go,'sha256':a.owner_go_sha256},a.output)))
if __name__=='__main__':main()

