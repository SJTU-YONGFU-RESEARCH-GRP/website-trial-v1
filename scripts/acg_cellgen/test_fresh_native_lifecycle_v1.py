import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import pytest
import fresh_native_lifecycle_v1 as native


def test_quick_exit_and_original_child_mask(tmp_path):
    p={};log=tmp_path/'log'
    code='import signal;print(sorted(int(x) for x in signal.pthread_sigmask(signal.SIG_BLOCK,set())))'
    native.run_native([sys.executable,'-c',code],log,2,p)
    assert p['exitCode']==0 and p['groupAbsent'] and not p['liveMembers']
    assert log.read_text().strip()=='[]'


def test_timeout_cleans_registered_group(tmp_path):
    p={}
    with pytest.raises(subprocess.TimeoutExpired):
        native.run_native([sys.executable,'-c','import time;time.sleep(10)'],tmp_path/'log',.05,p)
    assert p['groupAbsent'] and native.live_members(p['pgid'])==[]


def test_registration_failure_still_cleans(tmp_path):
    class Broken(dict):
        def update(self,*args,**kwargs):
            if 'pid' in kwargs:raise RuntimeError('registration fixture')
            super().update(*args,**kwargs)
    p=Broken()
    with pytest.raises(RuntimeError,match='registration fixture'):
        native.run_native([sys.executable,'-c','import time;time.sleep(10)'],tmp_path/'log',2,p)
    assert p['groupAbsent']


def test_leader_exit_still_kills_descendant(tmp_path):
    p={};code='import os,time\nif os.fork()==0: time.sleep(10)\nelse: os._exit(0)'
    native.run_native([sys.executable,'-c',code],tmp_path/'log',2,p)
    assert p['groupAbsent'] and native.live_members(p['pgid'])==[]


def test_second_signal_during_cleanup_cannot_interrupt_it(tmp_path):
    script=tmp_path/'fixture.py';result=tmp_path/'result';phase=tmp_path/'phase'
    script.write_text('''import json,os,signal,sys,time
from pathlib import Path
import fresh_native_lifecycle_v1 as n
p={};real=n.os.killpg
def kill(pg,sig):
    if sig==signal.SIGTERM:
        Path(sys.argv[2]).write_text('cleanup')
        time.sleep(.35)
    return real(pg,sig)
n.os.killpg=kill
try:n.run_native([sys.executable,'-c','import time;time.sleep(20)'],sys.argv[3],5,p)
except BaseException as e:p['error']=type(e).__name__;p['errorMessage']=str(e)
finally:Path(sys.argv[1]).write_text(json.dumps(p))
''')
    env=dict(os.environ,PYTHONPATH=str(Path(native.__file__).parent))
    child=subprocess.Popen([sys.executable,str(script),str(result),str(phase),str(tmp_path/'log')],env=env,stdout=subprocess.PIPE)
    try:
        line=child.stdout.readline();assert b'pgid' in line
        os.kill(child.pid,signal.SIGTERM)
        until=time.monotonic()+3
        while not phase.exists() and time.monotonic()<until:time.sleep(.005)
        assert phase.exists()
        os.kill(child.pid,signal.SIGINT);os.kill(child.pid,signal.SIGALRM)
        assert child.wait(timeout=4)==0
        actual=json.loads(result.read_text())
        assert actual['error']=='Cancelled' and actual['groupAbsent'],actual
        assert signal.SIGTERM in actual['receivedSignals']
        assert signal.SIGINT in actual['receivedSignals'] and signal.SIGALRM in actual['receivedSignals']
        assert native.live_members(actual['pgid'])==[]
    finally:
        if child.poll() is None:child.kill();child.wait()
