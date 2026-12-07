"""Harmless real-process lifecycle fixtures; no EDA, RTL or tool invocation."""
import copy
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import pytest
import fresh_invocation_supervisor_v1 as m
EXITS = {}


def checked(sr,rr):
    return m.verify(sr,rr,EXITS[rr['path']])


def fixture(tmp_path, code="print('complete',flush=True)", wall=4, cleanup=.6):
    request=m.write_new(tmp_path/'request.json',dict(code=code))
    cpu=next(iter(os.sched_getaffinity(0)))
    lease_value=dict(cpu=cpu,threads=1,task='harmless-test',request=request)
    lease=m.write_new(tmp_path/'lease.json',lease_value)
    runner=tmp_path/'controller.py'
    runner.write_text("import json,sys\nfrom pathlib import Path\n"
        "assert sys.argv[1]=='_controller'\n"
        "v=json.loads(Path(sys.argv[3]).read_text())\nexec(v['code'])\n")
    spec=m.specification(request,lease,m.ref(Path(sys.executable).resolve()),m.ref(runner),
        'test-stage',tmp_path/'native',cpu,wall,tmp_path/'supervisor',lease_value,cleanup_seconds=cleanup)
    sr=m.write_new(tmp_path/'spec.json',spec)
    return sr,spec


def launch(sr,spec,wrapper=None):
    argv=['/usr/bin/taskset','-c',str(spec['cpu']),sys.executable]
    if wrapper:
        argv+=['-c',wrapper,sr['path'],sr['sha256']]
    else:
        argv += [m.__file__,sr['path'],sr['sha256']]
    started=time.monotonic()
    p=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    p.observed_started=started
    return p


def finish(p,spec,timeout=10):
    out=p.communicate(timeout=timeout)[0]
    path=Path(spec['output'])/'result.json'
    assert path.exists(),out
    completion=Path(spec['output'])/'completion.json'
    assert completion.exists(),out
    rr=m.ref(completion)
    EXITS[rr['path']]=dict(argv=[spec['python']['path'],str(Path(m.__file__).absolute()),
        str(Path(spec['output']).parent/'spec.json'),json.loads(completion.read_text())['spec']['sha256']],
        exitCode=p.returncode,elapsedSeconds=time.monotonic()-p.observed_started,
        timedOut=False,cancelled=False,groupAbsent=True)
    return json.loads(path.read_text()),rr,out


def test_success_and_exact_stage_argv(tmp_path):
    sr,spec=fixture(tmp_path)
    p=launch(sr,spec);r,rr,_=finish(p,spec)
    assert p.returncode==0 and r['status']=='SUCCESS'
    assert r['controller']['argv']==m.validate(sr)[1]
    assert r['controller']['startTicks'].isdigit() and r['groupAbsent']
    assert checked(sr,rr)==r


@pytest.mark.parametrize('registered',[True,False])
def test_detached_child_survives_controller_sigkill_then_is_cleaned(tmp_path,registered):
    child="import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(20)"
    code=("import os,signal,subprocess,sys;"
          "p=subprocess.Popen([sys.executable,'-c',"+repr(child)+"],start_new_session=True);")
    if registered:code+="print(p.pid,flush=True);"
    code+="os.kill(os.getpid(),signal.SIGKILL)"
    sr,spec=fixture(tmp_path,code)
    p=launch(sr,spec);r,rr,_=finish(p,spec)
    assert p.returncode!=0 and r['status']=='FAILED' and r['groupAbsent']
    assert len(r['groups'])==2 and r['killSent']
    assert m.verify_cleanup(sr,rr,EXITS[rr['path']])==r
    assert not any(r['liveMembers'].values()) and r['timings']['totalSeconds']<4
    with pytest.raises(ValueError):checked(sr,rr)


def test_whole_timer_includes_controller_phases_and_postflight(tmp_path):
    sr,spec=fixture(tmp_path,"import time;time.sleep(20)",wall=1.5,cleanup=.5)
    p=launch(sr,spec);r,rr,_=finish(p,spec)
    assert r['status']=='TIMED_OUT' and r['groupAbsent']
    assert r['termSent'] and r['timings']['totalSeconds']<1.6
    assert m.verify_cleanup(sr,rr,EXITS[rr['path']])==r
    with pytest.raises(ValueError):checked(sr,rr)


def test_cancel_in_spawn_registration_window_retains_handler_until_cleanup(tmp_path):
    sr,spec=fixture(tmp_path,"import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(20)")
    wrapper=("import os,signal,sys,time;sys.path.insert(0,"+repr(str(Path(m.__file__).parent))+");"
        "import fresh_invocation_supervisor_v1 as m;"
        "real=m.subprocess.Popen;"
        "exec('def spawn(*a,**kw):\\n p=real(*a,**kw)\\n os.kill(os.getpid(),signal.SIGTERM)\\n return p');"
        "m.subprocess.Popen=spawn;"
        "r=m.run(dict(path=sys.argv[1],sha256=sys.argv[2]),started=time.monotonic());print(r)")
    p=launch(sr,spec,wrapper);r,rr,_=finish(p,spec)
    assert r['status']=='CANCELLED' and r['groupAbsent']
    assert r['cancelledSignals']==[signal.SIGTERM]
    assert r['controller']['pid']>0
    assert m.verify_cleanup(sr,rr,EXITS[rr['path']])==r
    with pytest.raises(ValueError):checked(sr,rr)


def test_changed_input_after_controller_exit_cannot_pass(tmp_path):
    code="from pathlib import Path;Path(sys.argv[3]).write_text('{}')"
    sr,spec=fixture(tmp_path,code)
    p=launch(sr,spec);r,rr,_=finish(p,spec)
    assert r['status']=='FAILED' and not r['inputsUnchanged'] and r['groupAbsent']
    assert 'hash mismatch' in r['error']
    assert m.verify_cleanup(sr,rr,EXITS[rr['path']])==r
    with pytest.raises(ValueError):checked(sr,rr)


def test_preflight_elapsed_budget_not_reset_before_spawn(tmp_path):
    sr,spec=fixture(tmp_path,wall=1.5,cleanup=.5)
    wrapper=("import sys,time;sys.path.insert(0,"+repr(str(Path(m.__file__).parent))+");"
        "import fresh_invocation_supervisor_v1 as m;"
        "m.run(dict(path=sys.argv[1],sha256=sys.argv[2]),started=time.monotonic()-1.3)")
    p=launch(sr,spec,wrapper);out=p.communicate(timeout=5)[0]
    assert p.returncode!=0 and 'no controller budget remains' in out
    assert not Path(spec['output']).exists()


@pytest.mark.parametrize('change',['lease','runner','request','cpu','stage','source','output'])
def test_frozen_spec_and_lease_rejections(tmp_path,change):
    sr,spec=fixture(tmp_path)
    if change in ('lease','runner','request','source'):
        spec[change]['sha256']='0'*64
    elif change=='cpu':spec['cpu']+=1
    elif change=='stage':spec['stage']='test; unsafe'
    elif change=='output':spec['output']=spec['nativeRoot']
    bad=m.write_new(tmp_path/'bad.json',spec)
    with pytest.raises((ValueError,OSError)):m.validate(bad)


def test_result_cannot_forge_empty_descendant_inventory(tmp_path):
    sr,spec=fixture(tmp_path);p=launch(sr,spec);r,rr,_=finish(p,spec)
    r['descendants']=[];r['groups']=[];r['liveMembers']={}
    result=Path(spec['output'])/'result.json'; result.write_text(json.dumps(r))
    completion=json.loads(Path(rr['path']).read_text());completion['result']=m.ref(result)
    Path(rr['path']).write_text(json.dumps(completion))
    with pytest.raises(ValueError,match='inventory'):checked(sr,m.ref(rr['path']))

def test_child_does_not_inherit_blocked_termination_signals(tmp_path):
    code="import signal;print('MASK',','.join(str(int(x)) for x in signal.pthread_sigmask(signal.SIG_BLOCK, [])),flush=True)"
    sr,spec=fixture(tmp_path,code)
    p=launch(sr,spec);r,rr,_=finish(p,spec)
    assert p.returncode==0
    checked(sr,rr)
    assert Path(r['log']['path']).read_text().strip()=='MASK'


def test_oversized_spec_rejected_before_hashing(tmp_path,monkeypatch):
    path=tmp_path/'huge.json';path.write_bytes(b'x'*(256*1024+1))
    monkeypatch.setattr(m,'_checked',lambda *a,**kw:pytest.fail('must size-check before hash'))
    with pytest.raises(ValueError,match='256 KiB'):
        m.validate(dict(path=str(path),sha256='0'*64))


def test_owned_monitor_cost_is_recorded_and_small(tmp_path):
    sr,spec=fixture(tmp_path,"import time;time.sleep(1)")
    p=launch(sr,spec);r,rr,_=finish(p,spec)
    checked(sr,rr)
    assert 5 <= r['timings']['monitorPolls'] <= 30
    assert r['timings']['monitorCpuSeconds'] < .1
    done=json.loads(Path(rr['path']).read_text())
    assert done['totalSeconds'] >= r['timings']['totalSeconds']


def test_stream_hash_checks_deadline_between_chunks(tmp_path):
    path=tmp_path/'log';path.write_bytes(b'x'*(3*1024*1024))
    calls=[]
    def guard():
        calls.append(True)
        if len(calls)==2:raise TimeoutError('deadline')
    with pytest.raises(TimeoutError):m.ref(path,guard)
    assert len(calls)==2

def test_final_result_serialization_consumes_same_deadline(tmp_path):
    sr,spec=fixture(tmp_path,wall=1.5,cleanup=.5)
    fn="def slow(path,value,*a,**kw):\n r=real(path,value,*a,**kw)\n if str(path).endswith('result.json'):time.sleep(1.5)\n return r"
    wrapper=("import sys,time;sys.path.insert(0,"+repr(str(Path(m.__file__).parent))+");"
        "import fresh_invocation_supervisor_v1 as m;real=m.write_new;"
        "exec("+repr(fn)+");m.write_new=slow;m.main()")
    p=launch(sr,spec,wrapper);r,rr,out=finish(p,spec)
    done=json.loads(Path(rr['path']).read_text())
    assert p.returncode!=0 and done['status']=='TIMED_OUT'
    assert done['totalSeconds']>spec['wallSeconds']
    with pytest.raises(ValueError):checked(sr,rr)


def test_existing_unrelated_child_is_never_adopted(tmp_path):
    sr,spec=fixture(tmp_path)
    wrapper=("import subprocess,sys,time;sys.path.insert(0,"+repr(str(Path(m.__file__).parent))+");"
        "import fresh_invocation_supervisor_v1 as m;"
        "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(5)']);"
        "exec('try:\\n m.main()\\nfinally:\\n assert p.poll() is None\\n p.terminate()\\n p.wait()')")
    p=launch(sr,spec,wrapper);r,rr,_=finish(p,spec)
    assert p.returncode!=0 and 'exclusive child-free' in r['error']
    assert r['controller'] is None and r['descendants']==[]

@pytest.mark.parametrize('function',[m.stats,lambda:m.owned_stats({}),lambda:m._identity(os.getpid())])
def test_proc_permission_errors_are_not_absence(monkeypatch,function):
    original=Path.read_text
    def denied(path,*args,**kwargs):
        if str(path).startswith('/proc/'):raise PermissionError(13,'permission denied')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'read_text',denied)
    with pytest.raises(PermissionError):function()

def test_late_completion_cannot_authorize_without_clean_parent_exit(tmp_path):
    sr,spec=fixture(tmp_path,wall=1.5,cleanup=.5)
    fn="def slow(path,value,*a,**kw):\n r=real(path,value,*a,**kw)\n if str(path).endswith('completion.json'):time.sleep(1.5)\n return r"
    wrapper=("import sys,time;sys.path.insert(0,"+repr(str(Path(m.__file__).parent))+");"
        "import fresh_invocation_supervisor_v1 as m;real=m.write_new;"
        "exec("+repr(fn)+");m.write_new=slow;m.main()")
    p=launch(sr,spec,wrapper);r,rr,_=finish(p,spec)
    assert r['status']=='SUCCESS' and p.returncode!=0
    with pytest.raises(TypeError):m.verify(sr,rr)
    with pytest.raises(ValueError,match='exit witness'):checked(sr,rr)


@pytest.mark.parametrize('field,value',[('exitCode',-9),('elapsedSeconds',999),
    ('timedOut',True),('cancelled',True),('groupAbsent',False),('argv',[])])
def test_parent_exit_witness_is_mandatory_and_exact(tmp_path,field,value):
    sr,spec=fixture(tmp_path);p=launch(sr,spec);r,rr,_=finish(p,spec)
    proof=copy.deepcopy(EXITS[rr['path']]);proof[field]=value
    with pytest.raises(ValueError):m.verify(sr,rr,proof)

def test_descendant_spawned_by_worker_thread_is_observed(tmp_path):
    child="import time;time.sleep(.6)"
    code=("import subprocess,threading,sys,time;"
        "t=threading.Thread(target=lambda:subprocess.Popen([sys.executable,'-c',"+repr(child)+"],start_new_session=True).wait());"
        "t.start();time.sleep(.2);t.join()")
    sr,spec=fixture(tmp_path,code);p=launch(sr,spec);r,rr,_=finish(p,spec)
    checked(sr,rr)
    assert len(r['groups'])==2


def test_proc_directory_permission_error_is_not_absence(monkeypatch):
    def denied(*args,**kwargs):raise PermissionError(13,'permission denied')
    monkeypatch.setattr(m.os,'scandir',denied)
    with pytest.raises(PermissionError):m.stats()


@pytest.mark.parametrize('field,value',[('argv',[]),('groupAbsent',False),('elapsedSeconds',float('nan'))])
def test_cleanup_rejects_forged_parent_witness(tmp_path,field,value):
    sr,spec=fixture(tmp_path,"raise RuntimeError('failed stage')")
    p=launch(sr,spec);r,rr,_=finish(p,spec)
    assert m.verify_cleanup(sr,rr,EXITS[rr['path']])==r
    proof=copy.deepcopy(EXITS[rr['path']]);proof[field]=value
    with pytest.raises(ValueError):m.verify_cleanup(sr,rr,proof)


def test_cleanup_requires_original_spec_and_live_absence(tmp_path,monkeypatch):
    sr,spec=fixture(tmp_path);p=launch(sr,spec);r,rr,_=finish(p,spec)
    controller=r['controller']
    monkeypatch.setattr(m,'stats',lambda:{controller['pid']:(controller['parentPid'],controller['pgid'],controller['startTicks'])})
    with pytest.raises(ValueError,match='still live'):m.verify_cleanup(sr,rr,EXITS[rr['path']])
    Path(sr['path']).write_text('{}')
    with pytest.raises(ValueError,match='hash mismatch'):m.verify_cleanup(sr,rr,EXITS[rr['path']])

@pytest.mark.parametrize('mode',['cancel','deadline'])
def test_log_open_fence_prevents_late_controller_spawn(tmp_path,mode):
    sr,spec=fixture(tmp_path,wall=2,cleanup=.5)
    action="os.kill(os.getpid(),signal.SIGTERM)" if mode=='cancel' else 'time.sleep(1.6)'
    fn="def opened(p,*a,**kw):\n f=real(p,*a,**kw)\n if p.name=='controller.log':"+action+"\n return f"
    wrapper=("import os,signal,sys,time;sys.path.insert(0,"+repr(str(Path(m.__file__).parent))+");"
        "import fresh_invocation_supervisor_v1 as m;real=m.Path.open;"
        "exec("+repr(fn)+");m.Path.open=opened;m.main()")
    p=launch(sr,spec,wrapper);r,rr,_=finish(p,spec)
    assert p.returncode!=0 and r['controller'] is None
    assert r['status']==('CANCELLED' if mode=='cancel' else 'TIMED_OUT')
    assert Path(spec['output'],'controller.log').read_bytes()==b''


def test_unregistered_session_dead_leader_stubborn_child_is_killed(tmp_path):
    marker=tmp_path/'child.pid'
    child="import os,signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);open(%r,'w').write(str(os.getpid()));time.sleep(20)"%str(marker)
    code="import subprocess,sys,time;subprocess.Popen([sys.executable,'-c',%r]);time.sleep(20)"%child
    sr,spec=fixture(tmp_path,code,wall=4,cleanup=1)
    fn="def identity(pid):\n if pid!=os.getpid():\n  deadline=time.monotonic()+1\n  while not os.path.exists(%r) and time.monotonic()<deadline:time.sleep(.01)\n  return None,None\n return real(pid)"%str(marker)
    wrapper=("import os,sys,time;sys.path.insert(0,"+repr(str(Path(m.__file__).parent))+");"
        "import fresh_invocation_supervisor_v1 as m;real=m._identity;exec("+repr(fn)+");m._identity=identity;m.main()")
    p=launch(sr,spec,wrapper);r,rr,out=finish(p,spec)
    assert marker.exists(),out
    assert p.returncode!=0 and r['status']=='FAILED' and r['killSent']
    pid=int(marker.read_text())
    with pytest.raises(ProcessLookupError):os.kill(pid,0)
