"""One bounded buffer-native stage; platform-only exact plan and owner GO."""
import argparse,hashlib,json,os,signal,subprocess,time
from pathlib import Path

def ref(path):return {'path':str(Path(path).resolve()),'sha256':hashlib.sha256(Path(path).read_bytes()).hexdigest()}
def checked(r):
    if type(r)!=dict or set(r)!={'path','sha256'} or not Path(r['path']).is_absolute() or Path(r['path']).is_symlink() or ref(r['path'])!=r:raise ValueError('pinned regular artifact differs')
    return Path(r['path'])
def read(r):return json.loads(checked(r).read_text())

class Cancelled(Exception):pass
def cancel(*_):raise Cancelled('controller signal')

def validate(plan):
    if set(plan)!={'schemaVersion','operation','argv','refs','nativeSeconds','cleanupSeconds','threads','outputs','logDirectory'} or plan['schemaVersion']!='acg.buffer.native-plan.v1':raise ValueError('exact native plan required')
    if (plan['operation'],plan['nativeSeconds'],plan['cleanupSeconds'],plan['threads']) not in [('route',120,5,1),('merge-audit',25,5,1)]:raise ValueError('unsupported bounded operation')
    for r in plan['refs']:checked(r)
    tool=plan['argv'][0]
    if tool not in ('/usr/bin/klayout','/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad') or tool not in [r['path'] for r in plan['refs']]:raise ValueError('pinned tool required')
    if any(not isinstance(x,str) or '\x00' in x for x in plan['argv']):raise ValueError('invalid argv')

def cleanup(proc,deadline):
    result={'pgid':proc.pid if proc else None,'groupEmpty':proc is None,'errors':[]}
    if proc is None:return result
    try:os.killpg(proc.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    except BaseException as error:result['errors'].append('kill:'+repr(error))
    try:proc.wait(timeout=max(.01,deadline-time.monotonic()))
    except BaseException as error:result['errors'].append('reap:'+repr(error))
    try:os.killpg(proc.pid,0)
    except ProcessLookupError:result['groupEmpty']=True
    except BaseException as error:result['errors'].append('query:'+repr(error))
    return result

def execute(plan_ref,go_ref):
    plan=read(plan_ref);validate(plan)
    expected={'schemaVersion':'acg.buffer.owner-go.v1','plan':plan_ref,'operation':plan['operation'],'wallSeconds':plan['nativeSeconds']+plan['cleanupSeconds'],'threads':1}
    if read(go_ref)!=expected:raise ValueError('exact fresh owner GO required')
    if any(Path(p).exists() for p in plan['outputs']):raise ValueError('native output already exists')
    directory=Path(plan['logDirectory'])
    if not directory.is_absolute() or directory.exists() or str(directory.parent.resolve())!=str(directory.parent):raise ValueError('new canonical log directory required')
    directory.mkdir(mode=0o700);(directory/'home').mkdir()
    cpu=min(os.sched_getaffinity(0));environment={'PATH':'/usr/bin:/bin','HOME':str(directory/'home'),'LC_ALL':'C','QT_QPA_PLATFORM':'offscreen','OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1','KLAYOUT_NUM_THREADS':'1'}
    started=time.monotonic();proc=None;error=None;code=None;outcome={}
    previous={s:signal.signal(s,cancel) for s in (signal.SIGTERM,signal.SIGINT)}
    try:
        with (directory/'native.log').open('xb') as log:
            blocked=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT})
            try:proc=subprocess.Popen(plan['argv'],stdout=log,stderr=subprocess.STDOUT,env=environment,start_new_session=True,preexec_fn=lambda:os.sched_setaffinity(0,{cpu}))
            finally:signal.pthread_sigmask(signal.SIG_SETMASK,blocked)
            (directory/'process.json').write_text(json.dumps({'pid':proc.pid,'pgid':proc.pid,'cpuAffinity':[cpu],'threads':1,'argv':plan['argv']})+'\n')
            code=proc.wait(timeout=max(.01,plan['nativeSeconds']-(time.monotonic()-started)))
        if code:raise ValueError('native exit '+str(code))
        validate(plan);checked(go_ref)
        if (directory/'native.log').stat().st_size>16*1024*1024:raise ValueError('native log bound exceeded')
        for path in plan['outputs']:
            if not Path(path).is_file() or Path(path).stat().st_size>32*1024*1024:raise ValueError('expected bounded output missing')
        if plan['operation']=='route':
            drc=[Path(p) for p in plan['outputs'] if p.endswith('route-drc.rpt')]
            if len(drc)!=1 or drc[0].read_text().strip():raise ValueError('native router retains DRC markers')
    except BaseException as exc:error=type(exc).__name__+': '+str(exc)
    finally:
        for sig in previous:signal.signal(sig,signal.SIG_IGN)
        try:
            clean=cleanup(proc,started+plan['nativeSeconds']+plan['cleanupSeconds'])
            outcome={'schemaVersion':'acg.buffer.native-completion.v1','plan':plan_ref,'ownerGo':go_ref,'pid':proc.pid if proc else None,'pgid':proc.pid if proc else None,'nativeReturnCode':code,'elapsedSeconds':time.monotonic()-started,'error':error,'cleanup':clean,'success':False}
            outcome['success']=not error and code==0 and clean['groupEmpty'] and not clean['errors'] and outcome['elapsedSeconds']<=plan['nativeSeconds']+plan['cleanupSeconds']
            if outcome['success']:outcome['outputs']=[ref(p) for p in plan['outputs']]
            (directory/'completion.json').write_text(json.dumps(outcome,indent=2)+'\n')
        finally:
            for sig,handler in previous.items():signal.signal(sig,handler)
    return outcome

def main():
    parser=argparse.ArgumentParser()
    for name in ('plan','plan-sha256','owner-go','owner-go-sha256'):parser.add_argument('--'+name,required=True)
    a=parser.parse_args();outcome=execute({'path':a.plan,'sha256':a.plan_sha256},{'path':a.owner_go,'sha256':a.owner_go_sha256})
    print(json.dumps(outcome));return 0 if outcome['success'] else 1
if __name__=='__main__':raise SystemExit(main())
