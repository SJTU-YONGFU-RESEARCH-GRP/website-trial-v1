"""Host-only lifecycle tests. Fake Podman is a harmless Python subprocess."""
import fcntl,json,os,signal,subprocess,sys,time
from pathlib import Path
import pytest
import golden_pv_execution_v1 as m

@pytest.fixture(autouse=True)
def clean_cancel():
 m.CANCELLED.clear();yield;m.CANCELLED.clear()

def put(p,v):p.write_text(json.dumps(v));return m.reference(p)

def fixture(tmp_path,monkeypatch,mode='ok'):
 lock=tmp_path/'locks';out=tmp_path/'out';ev=tmp_path/'evidence';st=tmp_path/'storage';run=tmp_path/'run';xdg=tmp_path/'xdg'
 for p in [lock,out,ev,st,run,xdg]:p.mkdir()
 owners=[]
 for cpu in [10,12,13,14,15,16,17,18,19]:owners.append({'cpu':cpu,'owner':put(lock/('owner%d.json'%cpu),{'hostOnly':True})})
 pool=put(tmp_path/'pool.json',{'schemaVersion':'acg.fresh-stage-resource-pool.v1','allowedCPUs':list(range(10,20)),'maxConcurrent':10,'threadsPerNative':1,'lockRoot':str(lock),'externalOwners':owners})
 pod=ev/'fake-podman.py';pod.write_text('''#!/usr/bin/python3
import json,sys,pathlib
root=pathlib.Path(__file__).parent;state=root/'state.json';s=json.loads(state.read_text());a=sys.argv[5:];cid='c'*64
with (root/'calls.log').open('a') as f:f.write(json.dumps(a)+'\\n')
if s['mode']=='warning-json':print('warning: harmless fake-Podman stderr',file=sys.stderr)
def finish(code=0,value=None):
 state.write_text(json.dumps(s))
 if value is not None: print(json.dumps(value))
 sys.exit(code)
if a[:2]==['image','inspect']:
 if s['mode']=='malformed-json':print('not json');finish()
 if s['mode']=='nonzero-json':finish(2,[{'Id':'a'*64,'Digest':'b'*64}])
 if s['mode']=='image-fail':finish(2)
 finish(value=[{'Id':'a'*64,'Digest':'b'*64}])
if a[:2]==['container','exists']:finish(0 if s.get('exists') else 1)
if a[0]=='create':
 s['exists']=True;s['cidfile']=a[a.index('--cidfile')+1];pathlib.Path(s['cidfile']).write_text(cid);pathlib.Path(a[a.index('--conmon-pidfile')+1]).write_text('1073741824');finish(value=cid)
if a[:2]==['container','inspect']:
 if s['mode']=='malformed-inspect':print('not json');finish()
 if s['mode']=='nonzero-inspect':finish(2,[])
 host={'CpusetCpus':'11','CpuQuota':100000,'CpuPeriod':100000,'PidsLimit':64,'NetworkMode':'none','ReadonlyRootfs':True}
 if s['mode']=='zero-limits':host.update(CpuQuota=0,CpuPeriod=0,PidsLimit=0)
 finish(value=[{'Id':cid,'Image':'a'*64,'HostConfig':host,'Config':{'Timeout':90,'Env':['OMP_NUM_THREADS=1','OPENBLAS_NUM_THREADS=1','MKL_NUM_THREADS=1']}}])
if a[0]=='start':
 if s['mode']=='malformed-start':print('not json');finish()
 if s['mode']=='nonzero-start':finish(2,{'verified':True,'affinity':[11],'cases':3})
 if s['mode'] in ('run-fail','start-rm-fail'):finish(3)
 finish(value={'verified':True,'affinity':[11],'cases':3})
if a[0]=='rm':
 if s['mode'] in ('rm-fail','start-rm-fail'):finish(125)
 if s['mode']!='linger':
  s['exists']=False
  if s.get('cidfile'):
   pathlib.Path(s['cidfile']).unlink(missing_ok=True)
 finish()
finish(125)
''');pod.chmod(0o700)
 put(ev/'state.json',{'exists':False,'mode':mode})
 driver=ev/'driver.py';driver.write_text('# host-only driver identity')
 cases=[];expected=[]
 for cell in ['inv','nand','xor']:
  refs=[]
  for i in range(5):f=ev/(cell+str(i));f.write_text(cell+str(i));refs.append(m.reference(f))
  cases.append({'cell':cell,'expectedPorts':['A','Y'],'lvsdb':refs[0]['path'],'reference':refs[1]['path'],'extracted':refs[2]['path'],'drc':[r['path'] for r in refs[3:]],'sources':refs})
  expected.append({'cell':cell,'expectedPorts':['A','Y'],'extractedSha256':refs[2]['sha256']})
 trust={'schemaVersion':'acg.pv.regression-trust.v1','imageId':'a'*64,'imageDigest':'b'*64,'driver':m.reference(driver),'podman':m.reference(pod),'evidenceRoot':str(ev),'storageRoot':str(st),'runRoot':str(run),'xdgRuntimeDir':str(xdg),'cases':expected}
 policy=put(tmp_path/'policy.json',{'schemaVersion':m.SCHEMA,'python':m.reference(Path(sys.executable).resolve()),'helper':m.reference(Path(m.__file__).resolve()),'resourcePool':pool,'outputRoot':str(out),'cpu':11,'wholeSeconds':150,'cleanupSeconds':20,'containerSeconds':90,'pidsLimit':64})
 # Tests do not change real affinity or claim the production shared pool.
 monkeypatch.setattr(os,'sched_setaffinity',lambda *_:None);monkeypatch.setattr(os,'sched_getaffinity',lambda *_:{11})
 return policy,json.dumps({'schemaVersion':'acg.golden-pv-check-request.v1','trust':trust,'cases':cases}).encode(),lock,ev


def test_success_retains_marker_for_independent_post_wait_audit(tmp_path,monkeypatch):
 policy,raw,lock,ev=fixture(tmp_path,monkeypatch);r=m.execute(policy,raw)
 assert r['verified'] and r['cleanupConfirmed'] and (lock/'cpu-11-owner.json').exists()
 assert all(p['waitObserved'] and p['groupAbsent'] for p in r['processes'])
 assert 'check_pin_bindings' in m.CHECKER_SCRIPT and 'check_named_ports' in m.CHECKER_SCRIPT
 assert not json.loads((ev/'state.json').read_text())['exists']

def test_retained_container_id_snapshot_survives_fake_rm(tmp_path,monkeypatch):
 policy,raw,lock,_=fixture(tmp_path,monkeypatch);r=m.execute(policy,raw)
 assert r['verified'] and r['cleanupConfirmed'] and (lock/'cpu-11-owner.json').exists()
 cidref=r['containerIdFile']
 assert cidref['path'].endswith('container-id-retained.txt')
 assert not Path(cidref['path']).with_name('container.cid').exists()
 assert Path(cidref['path']).read_text().strip()==r['containerId']
 assert Path(r['receipt']['path']).exists()
 sealed=json.loads(Path(r['receipt']['path']).read_text())
 assert sealed['containerIdFile']==cidref

def test_start_and_remove_failure_seal_quarantine(tmp_path,monkeypatch):
 policy,raw,lock,ev=fixture(tmp_path,monkeypatch,'start-rm-fail');r=m.execute(policy,raw)
 assert not r['verified'] and not r['cleanupConfirmed'] and r['status']=='QUARANTINED'
 assert (lock/'cpu-11-owner.json').exists() and Path(r['receipt']['path']).exists()
 assert json.loads((ev/'state.json').read_text())['exists'] is True
 assert 'native checker failed' in r['error']

def test_conmon_metadata_fault_still_seals_failed_result_and_marker(tmp_path,monkeypatch):
 policy,raw,lock,_=fixture(tmp_path,monkeypatch)
 original=m.reference
 def fail_conmon(path):
  if Path(path).name=='conmon.pid': raise RuntimeError('injected conmon metadata fault')
  return original(path)
 monkeypatch.setattr(m,'reference',fail_conmon)
 r=m.execute(policy,raw)
 assert not r['verified'] and r['status']=='QUARANTINED'
 assert (lock/'cpu-11-owner.json').exists() and Path(r['receipt']['path']).exists()
 assert 'conmon' in (r.get('error') or '').lower()
 sealed=json.loads(Path(r['receipt']['path']).read_text())
 assert not sealed['verified']

@pytest.mark.parametrize('mode',['image-fail','run-fail','zero-limits'])
def test_failures_still_clean_but_never_release_themselves(tmp_path,monkeypatch,mode):
 policy,raw,lock,_=fixture(tmp_path,monkeypatch,mode);r=m.execute(policy,raw)
 assert not r['verified'] and r['cleanupConfirmed'] and (lock/'cpu-11-owner.json').exists()


def test_cleanup_uncertain_retains_quarantine(tmp_path,monkeypatch):
 policy,raw,lock,_=fixture(tmp_path,monkeypatch,'linger');r=m.execute(policy,raw)
 assert not r['verified'] and not r['cleanupConfirmed'] and r['status']=='QUARANTINED' and (lock/'cpu-11-owner.json').exists()


def test_foreign_marker_and_real_competing_flock_prevent_all_commands(tmp_path,monkeypatch):
 policy,raw,lock,ev=fixture(tmp_path,monkeypatch)
 marker=lock/'cpu-11-owner.json';marker.write_text('{"foreign":true}');before=marker.read_bytes()
 r=m.execute(policy,raw);assert r['status']=='BUSY' and marker.read_bytes()==before and not (ev/'calls.log').exists()
 marker.unlink()
 with (lock/'cpu-11.lock').open('a+') as held:
  fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB);r=m.execute(policy,raw)
 assert r['status']=='BUSY' and not (ev/'calls.log').exists()


def test_changed_case_source_is_rejected_before_claim(tmp_path,monkeypatch):
 policy,raw,lock,ev=fixture(tmp_path,monkeypatch);value=json.loads(raw);Path(value['cases'][0]['lvsdb']).write_text('changed')
 r=m.execute(policy,raw);assert not r['verified'] and not (lock/'cpu-11-owner.json').exists() and not (ev/'calls.log').exists()


def test_zero_or_unknown_effective_limits_fail_closed():
 with pytest.raises(ValueError):m.validate_limits({'Id':'c'*64,'Image':'a'*64,'HostConfig':{'CpusetCpus':'11','PidsLimit':0},'Config':{'Timeout':90}},{'imageId':'a'*64},'c'*64)


def test_real_pending_term_during_log_open_causes_zero_spawn(tmp_path,monkeypatch):
 path=tmp_path/'log';original=Path.open;called=[];old=signal.signal(signal.SIGTERM,lambda sig,_:m.CANCELLED.append(sig))
 def opened(self,*a,**kw):
  stream=original(self,*a,**kw)
  if self==path:os.kill(os.getpid(),signal.SIGTERM)
  return stream
 monkeypatch.setattr(Path,'open',opened);monkeypatch.setattr(subprocess,'Popen',lambda *_a,**_k:called.append(True))
 try:
  with pytest.raises(RuntimeError):m.run_cmd(['unused'],{},1,time.monotonic()+30,path,[])
  assert called==[]
 finally:signal.signal(signal.SIGTERM,old)


def test_exhausted_reserve_never_spawns(tmp_path,monkeypatch):
 called=[];monkeypatch.setattr(subprocess,'Popen',lambda *_a,**_k:called.append(True))
 with pytest.raises(TimeoutError):m.run_cmd(['unused'],{},1,time.monotonic()+1,tmp_path/'log',[])
 assert not called


def test_actual_exited_leader_stubborn_descendant_is_killed_and_reaped(tmp_path):
 m.enable_subreaper();records=[]
 code,text=m.run_cmd([sys.executable,'-c',"import os,signal,time; p=os.fork(); signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(10) if p==0 else time.sleep(.1)"],{'PATH':'/usr/bin:/bin'},2,time.monotonic()+30,tmp_path/'process.log',records)
 assert code==0 and records[0]['waitObserved'] and records[0]['groupAbsent'] and m.group_absent(records[0]['pgid'])


def test_independent_audit_rejects_live_holder_and_missing_actual_wait(tmp_path,monkeypatch):
 policy,raw,_,_=fixture(tmp_path,monkeypatch);r=m.execute(policy,raw);owner=m.read_ref(r['claim'])['owner']
 parent={**{k:owner[k] for k in ['pid','pgid','startTicks']},'argv':[],'exitCode':0,'signal':None,'waitObserved':False,'groupsAbsent':True}
 request={'schemaVersion':'acg.golden-pv-cleanup-request.v1','execution':r['receipt'],'parent':parent}
 with pytest.raises(ValueError):m.audit_cleanup(policy,json.dumps(request).encode())
 parent['waitObserved']=True
 with pytest.raises(ValueError):m.audit_cleanup(policy,json.dumps(request).encode())


def test_registration_error_after_real_popen_still_kills_waits_and_probes(tmp_path,monkeypatch):
 original=m.identity;records=[]
 def identity(pid):
  if pid!=os.getpid():raise PermissionError('injected registration read error')
  return original(pid)
 monkeypatch.setattr(m,'identity',identity)
 with pytest.raises(PermissionError):m.run_cmd([sys.executable,'-c','import time;time.sleep(30)'],{'PATH':'/usr/bin:/bin'},2,time.monotonic()+30,tmp_path/'held.log',records)
 assert records[0]['pid'] and records[0]['waitObserved'] and records[0]['groupAbsent']
 assert m.group_absent(records[0]['pgid'])


def test_effective_limit_rejection_is_before_container_start(tmp_path,monkeypatch):
 policy,raw,_,ev=fixture(tmp_path,monkeypatch,'zero-limits');r=m.execute(policy,raw)
 calls=[json.loads(line) for line in (ev/'calls.log').read_text().splitlines()]
 assert any(c[0]=='create' for c in calls) and any(c[:2]==['container','inspect'] for c in calls)
 assert not any(c[0]=='start' for c in calls) and not r['verified']


def audit_fixture(tmp_path,monkeypatch):
 # Synthetic dead owner/wait fixture tests audit binding only. It is deliberately
 # not a real parent-observed execution or production resource release witness.
 policy,raw,lock,_=fixture(tmp_path,monkeypatch);r=m.execute(policy,raw)
 claim=m.read_ref(r['claim']);claim['owner']={'pid':1073741824,'pgid':1073741824,'startTicks':1,'state':'S'}
 r['claim']=put(Path(r['claim']['path']),claim)
 r['marker']=put(lock/'cpu-11-owner.json',{'schemaVersion':'acg.golden-pv-quarantine.v1','claim':r['claim']})
 parent={**{k:claim['owner'][k] for k in ['pid','pgid','startTicks']},'argv':[m.read_ref(policy)['python']['path'],'-I','-B','-c',m.BOOTSTRAP,m.__file__,m.reference(m.__file__)['sha256'],policy['path'],policy['sha256']],'exitCode':0,'signal':None,'waitObserved':True,'groupsAbsent':True}
 def request():
  execution=put(Path(r['receipt']['path']),{k:v for k,v in r.items() if k!='receipt'})
  return json.dumps({'schemaVersion':'acg.golden-pv-cleanup-request.v1','execution':execution,'parent':parent}).encode()
 return policy,r,parent,request,lock

@pytest.mark.parametrize('mutation',['request','cid','name','argv'])
def test_separate_audit_rejects_exact_request_cid_name_or_argv_mismatch(tmp_path,monkeypatch,mutation):
 policy,r,parent,request,lock=audit_fixture(tmp_path,monkeypatch)
 if mutation=='request':r['requestSha256']='0'*64
 elif mutation=='cid':r['containerId']='d'*64
 elif mutation=='name':r['containerName']='acg-golden-foreign'
 else:parent['argv'][4]='unverified bootstrap'
 with pytest.raises(ValueError):m.audit_cleanup(policy,request())
 assert (lock/'cpu-11-owner.json').exists()


def test_only_separate_audit_removes_matching_marker_in_synthetic_host_fixture(tmp_path,monkeypatch):
 policy,r,parent,request,lock=audit_fixture(tmp_path,monkeypatch)
 result=m.audit_cleanup(policy,request())
 assert result['cleanupConfirmed'] and not (lock/'cpu-11-owner.json').exists()
 release=m.read_ref(result['release']);assert release['parent']==parent and release['containerAbsent'] and release['groupsAbsent']


@pytest.mark.parametrize('fault',['affinity','driver','source'])
def test_actual_optimized_checker_script_cannot_skip_security_checks(tmp_path,fault):
 driver=tmp_path/'driver.py';driver.write_text("def check_named_ports(*a):return {'pass':True,'expected':['A','Y']}\ndef check_pin_bindings(*a):return {'pass':True}\n")
 source=tmp_path/'source';source.write_text('original');source_ref=m.reference(source)
 report=tmp_path/'report.xml';report.write_text('<report-database><items/></report-database>')
 cases=[{'cell':'test','sources':[source_ref],'reference':str(source),'extracted':str(source),'lvsdb':str(source),'expectedPorts':['A','Y'],'drc':[str(report)]}]
 digest=m.reference(driver)['sha256']
 if fault=='driver':driver.write_text('raise RuntimeError("untrusted side effect")')
 if fault=='source':source.write_text('changed')
 affinity='{12}' if fault=='affinity' else '{11}'
 wrapper='import os,sys;os.sched_getaffinity=lambda _:'+affinity+';sys.argv='+repr(['checker',str(driver),digest,json.dumps(cases)])+';exec(compile('+repr(m.CHECKER_SCRIPT)+',"checker","exec"))'
 actual=subprocess.run([sys.executable,'-I','-B','-O','-c',wrapper],capture_output=True,text=True,timeout=5)
 assert actual.returncode!=0
 expected={'affinity':'container affinity differs','driver':'driver bytes differ','source':'case source bytes differ'}[fault]
 assert expected in actual.stderr and 'untrusted side effect' not in actual.stderr


@pytest.mark.parametrize('fault',['missing','malformed','extant'])
def test_separate_audit_retains_marker_when_started_conmon_identity_is_unavailable(tmp_path,monkeypatch,fault):
 policy,r,_,request,lock=audit_fixture(tmp_path,monkeypatch)
 path=Path(r['conmonPidFile']['path'])
 if fault=='missing':path.unlink();r['conmonPidFile']=None
 else:path.write_text('not-a-pid' if fault=='malformed' else str(os.getpid()));r['conmonPidFile']=m.reference(path)
 with pytest.raises(ValueError):m.audit_cleanup(policy,request())
 assert (lock/'cpu-11-owner.json').exists()


def test_warning_stderr_does_not_pollute_json_stdout(tmp_path,monkeypatch):
 policy,raw,lock,ev=fixture(tmp_path,monkeypatch,'warning-json');r=m.execute(policy,raw)
 assert r['verified'] and r['cleanupConfirmed']
 p=r['processes'][0]
 assert json.loads(Path(p['output']['path']).read_text())[0]['Id']=='a'*64
 assert 'warning: harmless' in Path(p['stderr']['path']).read_text()
 assert m.reference(p['stderr']['path'])==p['stderr']
 assert all('warning: harmless' in Path(row['stderr']['path']).read_text() for row in r['processes'])

@pytest.mark.parametrize('mode',['malformed-json','nonzero-json','malformed-inspect','nonzero-inspect','malformed-start','nonzero-start'])
def test_malformed_stdout_or_nonzero_json_rejected_at_exact_stage(tmp_path,monkeypatch,mode):
 policy,raw,lock,ev=fixture(tmp_path,monkeypatch,mode);r=m.execute(policy,raw)
 assert not r['verified'] and r['cleanupConfirmed']
 calls=[json.loads(line) for line in (ev/'calls.log').read_text().splitlines()]
 if mode.endswith('-json'):assert not any(c[0]=='create' for c in calls)
 elif mode.endswith('-inspect'):assert any(c[0]=='create' for c in calls) and not any(c[0]=='start' for c in calls)
 else:assert any(c[0]=='start' for c in calls)
 assert all('stderr' in p for p in r['processes'])


def test_explicit_entry_affinity_policy_preserves_other_limits(tmp_path,monkeypatch):
 policy,raw,lock,ev=fixture(tmp_path,monkeypatch)
 value=m.read_ref(policy);value['cpuContainment']='entry-affinity';policy=put(Path(policy['path']),value)
 r=m.execute(policy,raw)
 assert r['verified'] and r['cpuContainment']=='entry-affinity'
 calls=[json.loads(x) for x in (ev/'calls.log').read_text().splitlines()]
 create=next(c for c in calls if c[0]=='create')
 assert '--cpuset-cpus=11' not in create and '--cpus=1' not in create
 assert '--pids-limit=64' in create and '--timeout=90' in create and create[-1]=='entry-affinity'
 assert (lock/'cpu-11-owner.json').exists()


def test_cpu_mode_is_explicit_and_default_still_requires_oci_limits():
 info={'Id':'c'*64,'Image':'a'*64,'HostConfig':{'PidsLimit':64,'NetworkMode':'none','ReadonlyRootfs':True},'Config':{'Timeout':90,'Env':['OMP_NUM_THREADS=1','OPENBLAS_NUM_THREADS=1','MKL_NUM_THREADS=1']}}
 with pytest.raises(ValueError):m.validate_limits(info,{'imageId':'a'*64},'c'*64)
 m.validate_limits(info,{'imageId':'a'*64},'c'*64,'entry-affinity')
 info['HostConfig']['PidsLimit']=0
 with pytest.raises(ValueError):m.validate_limits(info,{'imageId':'a'*64},'c'*64,'entry-affinity')


def test_entry_affinity_real_checker_sets_affinity_before_driver(tmp_path):
 driver=tmp_path/'driver.py';driver.write_text("import os\nif sorted(os.sched_getaffinity(0)) != [11]:raise RuntimeError('driver was not pinned')\n")
 code="import sys;sys.argv="+repr(['checker',str(driver),m.hashlib.sha256(driver.read_bytes()).hexdigest(),'[]','entry-affinity'])+";exec(compile("+repr(m.CHECKER_SCRIPT)+",'checker','exec'))"
 result=subprocess.run([sys.executable,'-I','-B','-c',code],capture_output=True,text=True,timeout=5)
 assert result.returncode==0,result.stderr
 assert json.loads(result.stdout)['affinity']==[11]
