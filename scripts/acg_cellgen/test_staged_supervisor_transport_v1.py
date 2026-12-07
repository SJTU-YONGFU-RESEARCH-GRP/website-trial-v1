"""Harmless actual parent/wait/subreaper exercises; never imports EDA."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import pytest
import fresh_invocation_supervisor_v1 as supervisor
import staged_supervisor_transport_v1 as transport

PYTHON=Path('/usr/bin/python3.12')


def fixture(tmp_path,mode='success',wall=8):
    request=tmp_path/'request.json';request.write_text(json.dumps({'mode':mode}))
    lease=tmp_path/'lease.json';lease.write_text(json.dumps({'cpu':11,'threads':1}))
    runner=tmp_path/'controller.py'
    runner.write_text('''import sys,json,time,os,signal,subprocess
from pathlib import Path
mode=json.loads(Path(sys.argv[3]).read_text())['mode']
if mode=='orphan':
 child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],start_new_session=True)
 Path(sys.argv[-1]+'.orphan').write_text(str(child.pid))
 os.kill(os.getppid(),signal.SIGKILL)
 time.sleep(60)
if mode=='slow':time.sleep(60)
if mode=='fail':sys.exit(7)
''')
    with runner.open('a') as stream:
        stream.write("value={'schemaVersion':'acg.paired-staged-command-result.v1','operation':'dispatch_stage','ok':True,'value':{'execution':{'blocked':list(signal.pthread_sigmask(signal.SIG_BLOCK,set()))},'candidate':{}}}\nprint(json.dumps(value),flush=True)\n")
    value=supervisor.specification(supervisor.ref(request),supervisor.ref(lease),
        supervisor.ref(PYTHON),supervisor.ref(runner),'rtl-map',tmp_path/'native',11,
        wall,tmp_path/'supervision',{'cpu':11,'threads':1},cleanup_seconds=.5)
    spec=tmp_path/'spec.json';spec.write_text(json.dumps(value))
    return supervisor.ref(spec),tmp_path/'transport'


def launch(spec,output):
    return subprocess.Popen(['/usr/bin/taskset','-c','11',str(PYTHON),'-B',
        str(Path(transport.__file__)),spec['path'],spec['sha256'],str(output)],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)


def outcome(process,output):
    out,err=process.communicate(timeout=15)
    result=json.loads((output/'receipt.json').read_text())
    assert result['groupAbsent'] is True,(out,err,result)
    state=supervisor.stats()
    assert not any(x[1] in result['groups'] for x in state.values())
    return process.returncode,result


def test_actual_success_and_child_mask(tmp_path):
    spec,output=fixture(tmp_path)
    code,result=outcome(launch(spec,output),output)
    assert code==0 and result['status']=='VERIFIED_DISPATCH'
    assert result['supervisorCleanupVerified'] is True
    assert result['parentObservation']['exitCode']==0
    assert result['commandResult']['value']['execution']['blocked']==[]


@pytest.mark.parametrize('mode',['fail','orphan','slow'])
def test_actual_failure_cleanup(tmp_path,mode):
    spec,output=fixture(tmp_path,mode,wall=2.5)
    code,result=outcome(launch(spec,output),output)
    assert code!=0 and result['commandResult'] is None
    assert result['status']=='FAILED'
    if mode=='orphan':assert len(result['descendants'])>=3


def test_actual_cancellation(tmp_path):
    spec,output=fixture(tmp_path,'slow')
    process=launch(spec,output)
    until=time.monotonic()+3
    while not (output/'start.json').exists() and time.monotonic()<until:time.sleep(.01)
    process.send_signal(signal.SIGTERM)
    code,result=outcome(process,output)
    assert code!=0 and result['parentObservation']['cancelled'] is True


def test_exact_envelope():
    good=dict(schemaVersion='acg.paired-staged-command-result.v1',operation='dispatch_stage',ok=True,value={'execution':{},'candidate':{}})
    assert transport.command_result(json.dumps(good))==good
    for bad in [dict(good,extra=1),dict(good,ok=False),dict(good,operation='verify_stage'),dict(good,value={})]:
        with pytest.raises(ValueError):transport.command_result(json.dumps(bad))
    with pytest.raises(ValueError):transport.command_result(json.dumps(good)+'\n'+json.dumps(good))


def test_signal_queued_during_real_child_cleanup(tmp_path):
    spec,output=fixture(tmp_path,'slow')
    wrapper=tmp_path/'wrapped.py'
    wrapper.write_text('''import sys,os,signal
sys.path.insert(0,%r)
import staged_supervisor_transport_v1 as t
original=t.supervisor._signal_owned
sent=False
def injected(known,state,sig):
 global sent
 if not sent:
  sent=True
  os.kill(os.getpid(),signal.SIGTERM)
 return original(known,state,sig)
t.supervisor._signal_owned=injected
ref={'path':sys.argv[1],'sha256':sys.argv[2]}
r,value=t.run(ref,sys.argv[3])
sys.exit(0 if value['status']=='VERIFIED_DISPATCH' else 1)
'''%str(Path(transport.__file__).parent))
    process=subprocess.Popen(['/usr/bin/taskset','-c','11',str(PYTHON),'-B',str(wrapper),spec['path'],spec['sha256'],str(output)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    until=time.monotonic()+3
    while not (output/'start.json').exists() and time.monotonic()<until:time.sleep(.01)
    process.send_signal(signal.SIGTERM)
    code,result=outcome(process,output)
    assert code!=0 and result['parentObservation']['cancelled'] is True
    assert result['commandResult'] is None


def test_signal_in_spawn_registration_window(tmp_path):
    spec,output=fixture(tmp_path,'slow')
    wrapper=tmp_path/'spawn-window.py';marker=tmp_path/'window'
    wrapper.write_text('''import sys,time
sys.path.insert(0,%r)
import staged_supervisor_transport_v1 as t
original=t.subprocess.Popen
def delayed(*args,**kwargs):
 child=original(*args,**kwargs)
 open(%r,'w').write(str(child.pid))
 time.sleep(.3)
 return child
t.subprocess.Popen=delayed
r,value=t.run({'path':sys.argv[1],'sha256':sys.argv[2]},sys.argv[3])
sys.exit(0 if value['status']=='VERIFIED_DISPATCH' else 1)
'''%(str(Path(transport.__file__).parent),str(marker)))
    process=subprocess.Popen(['/usr/bin/taskset','-c','11',str(PYTHON),'-B',str(wrapper),spec['path'],spec['sha256'],str(output)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    until=time.monotonic()+3
    while not marker.exists() and time.monotonic()<until:time.sleep(.005)
    assert marker.exists()
    process.send_signal(signal.SIGTERM)
    code,result=outcome(process,output)
    assert code!=0 and result['parentObservation']['cancelled'] is True


def test_delayed_receipt_publication_never_exit_zero(tmp_path):
    spec,output=fixture(tmp_path,wall=2.5)
    wrapper=tmp_path/'late.py'
    wrapper.write_text('''import sys,time
sys.path.insert(0,%r)
import staged_supervisor_transport_v1 as t
original=t.supervisor.write_new
def delayed(path,*args,**kwargs):
 value=original(path,*args,**kwargs)
 if str(path).endswith('/transport/receipt.json'):time.sleep(4)
 return value
t.supervisor.write_new=delayed
r,value=t.run({'path':sys.argv[1],'sha256':sys.argv[2]},sys.argv[3])
sys.exit(0 if value['status']=='VERIFIED_DISPATCH' else 1)
'''%str(Path(transport.__file__).parent))
    process=subprocess.Popen(['/usr/bin/taskset','-c','11',str(PYTHON),'-B',str(wrapper),spec['path'],spec['sha256'],str(output)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    code,result=outcome(process,output)
    assert code!=0
    # An already written success seal is insufficient without actual exit zero.
    assert result['status']=='VERIFIED_DISPATCH'
