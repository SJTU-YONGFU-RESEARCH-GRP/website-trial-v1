"""Private, source-pinned golden checker holder. No web-controlled CPU or command."""
from __future__ import annotations
import ctypes, fcntl, hashlib, json, math, os, re, signal, subprocess, sys, time, uuid
from pathlib import Path
SCHEMA='acg.golden-pv-execution.v1'
RESULT='acg.golden-pv-execution-result.v1'
BOOTSTRAP="import hashlib,sys; p,h=sys.argv[1:3]; b=open(p,'rb').read(); hashlib.sha256(b).hexdigest()==h or sys.exit('helper hash differs'); sys.argv=[p,*sys.argv[3:]]; exec(compile(b,p,'exec'),{'__name__':'__main__','__file__':p})"
MAX_JSON=1024*1024
CANCELLED=[]
SIGNALS={signal.SIGTERM,signal.SIGINT,signal.SIGALRM}


def raw_ref(value,limit=None):
 if not isinstance(value,dict) or set(value)!={'path','sha256'} or not isinstance(value['path'],str) or not re.fullmatch('[0-9a-f]{64}',value.get('sha256','')):raise ValueError('exact hashed reference required')
 p=Path(value['path'])
 if not p.is_absolute() or str(p)!=str(p.resolve()) or p.is_symlink() or not p.is_file():raise ValueError('canonical regular reference required')
 data=bytearray();h=hashlib.sha256()
 with p.open('rb') as stream:
  while True:
   b=stream.read(1024*1024)
   if not b:break
   h.update(b)
   if limit is not None:
    data.extend(b)
    if len(data)>limit:raise ValueError('bounded document exceeded')
 if h.hexdigest()!=value['sha256']:raise ValueError('reference hash differs')
 return bytes(data) if limit is not None else p


def read_ref(value):return json.loads(raw_ref(value,MAX_JSON))
def reference(p):
 p=Path(p);h=hashlib.sha256()
 with p.open('rb') as stream:
  for b in iter(lambda:stream.read(1024*1024),b''):h.update(b)
 return {'path':str(p),'sha256':h.hexdigest()}

def directory(value):
 p=Path(value)
 if not p.is_absolute() or str(p)!=str(p.resolve()) or not p.is_dir() or p.is_symlink():raise ValueError('canonical existing directory required')
 return p

def fsync_dir(p):
 fd=os.open(str(p),os.O_RDONLY|os.O_DIRECTORY)
 try:os.fsync(fd)
 finally:os.close(fd)

def write_json(p,value):
 p=Path(p);b=(json.dumps(value,sort_keys=True,allow_nan=False)+'\n').encode();tmp=p.with_name(p.name+'.'+uuid.uuid4().hex)
 with tmp.open('xb') as stream:stream.write(b);stream.flush();os.fsync(stream.fileno())
 os.replace(tmp,p);fsync_dir(p.parent)
 return reference(p)

def identity(pid):
 try:
  fields=Path('/proc/%d/stat'%pid).read_text().rsplit(')',1)[1].split()
  return {'pid':pid,'pgid':int(fields[2]),'startTicks':int(fields[19]),'state':fields[0]}
 except OSError as e:
  if e.errno in (2,3):return None
  raise

def group_absent(pgid):
 try:os.killpg(pgid,0)
 except ProcessLookupError:return True
 return False

def cancelled():return bool(CANCELLED or (signal.sigpending()&SIGNALS))
def check(deadline,reserve=0):
 if cancelled():raise RuntimeError('cancelled')
 if time.monotonic()>=deadline-reserve:raise TimeoutError('whole deadline/cleanup reserve reached')

def enable_subreaper():
 if ctypes.CDLL(None,use_errno=True).prctl(36,1,0,0,0)!=0:raise OSError(ctypes.get_errno(),'subreaper unavailable')

def reap_group(pgid):
 while True:
  try:
   pid,_=os.waitpid(-pgid,os.WNOHANG)
   if pid==0:return
  except ChildProcessError:return

def kill_session(proc,grace=0.3):
 # Always target the owned session, including when its leader already exited.
 for sig,seconds in ((signal.SIGTERM,grace),(signal.SIGKILL,1.5)):
  try:os.killpg(proc.pid,sig)
  except ProcessLookupError:pass
  until=time.monotonic()+seconds
  while time.monotonic()<until:
   proc.poll();reap_group(proc.pid)
   if group_absent(proc.pid):break
   time.sleep(.02)
 try:proc.wait(timeout=.5)
 except subprocess.TimeoutExpired:pass
 return group_absent(proc.pid)


def run_cmd(argv,env,seconds,deadline,output,records,cleanup=False):
 reserve=0 if cleanup else 20
 if not cleanup:check(deadline,reserve)
 if deadline-time.monotonic()<.2:raise TimeoutError('no process cleanup budget')
 proc=None;record={'argv':argv,'pid':None,'exitCode':None,'waitObserved':False,'groupAbsent':False};records.append(record)
 old=signal.pthread_sigmask(signal.SIG_BLOCK,SIGNALS)
 try:
  with Path(output).open('xb') as stream, Path(str(output)+'.stderr').open('xb') as stderr_stream:
   # The guard is adjacent to Popen, after potentially blocking log open.
   if not cleanup:check(deadline,reserve)
   if time.monotonic()>=deadline-.2:raise TimeoutError('no spawn cleanup reserve')
   proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=stream,stderr=stderr_stream,env=env,start_new_session=True,preexec_fn=lambda:signal.pthread_sigmask(signal.SIG_SETMASK,old))
   record.update({'pid':proc.pid,'pgid':proc.pid,'startTicks':None})
   actual=identity(proc.pid)
   if actual is None:raise RuntimeError('child identity registration unavailable')
   record.update(actual)
  signal.pthread_sigmask(signal.SIG_SETMASK,old)
  until=min(deadline-reserve,time.monotonic()+seconds)
  while proc.poll() is None:
   if (not cleanup and cancelled()) or time.monotonic()>=until or Path(output).stat().st_size+Path(str(output)+'.stderr').stat().st_size>4*MAX_JSON:raise TimeoutError('owned process cancelled/deadline/output limit')
   time.sleep(.04)
  record['exitCode']=proc.wait();record['waitObserved']=True
 finally:
  # Handlers only record cancellation, so unmask cannot interrupt receipt cleanup.
  signal.pthread_sigmask(signal.SIG_SETMASK,old)
  if proc is not None:
   record['groupAbsent']=kill_session(proc)
   record['exitCode']=proc.returncode;record['waitObserved']=proc.returncode is not None
  if Path(output).is_file():record['output']=reference(output)
  if Path(str(output)+'.stderr').is_file():record['stderr']=reference(str(output)+'.stderr')
 if not record['groupAbsent']:raise RuntimeError('owned process cleanup uncertain')
 return record['exitCode'],Path(output).read_text()


def validate_policy(policy_ref):
 value=read_ref(policy_ref)
 names={'schemaVersion','python','helper','resourcePool','outputRoot','cpu','wholeSeconds','cleanupSeconds','containerSeconds','pidsLimit'}
 if not isinstance(value,dict) or set(value) not in (names,names|{'cpuContainment'}) or value['schemaVersion']!=SCHEMA:raise ValueError('exact execution policy required')
 if 'cpuContainment' in value and value['cpuContainment']!='entry-affinity':raise ValueError('unsupported explicit CPU containment')
 if any(type(value[k]) is not int or value[k]!=n for k,n in [('cpu',11),('wholeSeconds',150),('cleanupSeconds',20),('containerSeconds',90),('pidsLimit',64)]):raise ValueError('unreviewed bounds')
 raw_ref(value['python']);raw_ref(value['helper'])
 if Path(value['helper']['path'])!=Path(__file__).resolve() or Path(value['python']['path'])!=Path(sys.executable).resolve():raise ValueError('actual interpreter/helper identity differs')
 pool=read_ref(value['resourcePool'])
 if set(pool)!={'schemaVersion','allowedCPUs','maxConcurrent','threadsPerNative','lockRoot','externalOwners'} or pool['schemaVersion']!='acg.fresh-stage-resource-pool.v1' or pool['allowedCPUs']!=list(range(10,20)) or pool['maxConcurrent']!=10 or pool['threadsPerNative']!=1:raise ValueError('pool differs')
 owners=pool['externalOwners']
 if not isinstance(owners,list) or len(owners)!=9 or any(set(x)!={'cpu','owner'} or type(x['cpu']) is not int for x in owners) or {x['cpu'] for x in owners}!={10,12,13,14,15,16,17,18,19}:raise ValueError('CPU11 must be only available CPU')
 for x in owners:raw_ref(x['owner'])
 return value,directory(value['outputRoot']),directory(pool['lockRoot'])


def validate_request(value):
 if not isinstance(value,dict) or set(value)!={'schemaVersion','trust','cases'} or value['schemaVersion']!='acg.golden-pv-check-request.v1':raise ValueError('request shape differs')
 trust=value['trust'];names={'schemaVersion','imageId','imageDigest','driver','podman','evidenceRoot','storageRoot','runRoot','xdgRuntimeDir','cases'}
 if not isinstance(trust,dict) or set(trust)!=names or trust['schemaVersion']!='acg.pv.regression-trust.v1':raise ValueError('trust shape differs')
 for key in ['imageId','imageDigest']:
  if not re.fullmatch('[0-9a-f]{64}',trust.get(key,'')):raise ValueError('image hash differs')
 for key in ['driver','podman']:raw_ref(trust[key])
 roots={k:directory(trust[k]) for k in ['evidenceRoot','storageRoot','runRoot','xdgRuntimeDir']}
 evidence=roots['evidenceRoot']
 if evidence not in Path(trust['driver']['path']).parents:raise ValueError('driver outside evidence')
 expected=trust['cases'];cases=value['cases']
 if not isinstance(expected,list) or len(expected)!=3 or not isinstance(cases,list) or len(cases)!=3 or len({c['cell'] for c in cases})!=3:raise ValueError('three distinct controls required')
 for c,e in zip(cases,expected):
  if set(c)!={'cell','expectedPorts','lvsdb','reference','extracted','drc','sources'} or c['cell']!=e['cell'] or c['expectedPorts']!=e['expectedPorts'] or not re.fullmatch('[A-Za-z_][A-Za-z0-9_$]*',c['cell']):raise ValueError('case identity differs')
  if not isinstance(c['drc'],list) or len(c['drc'])!=2:raise ValueError('two DRC reports required')
  paths=[c[k] for k in ['lvsdb','reference','extracted']]+c['drc']
  if len(c['sources'])!=5 or len({r['path'] for r in c['sources']})!=5 or {r['path'] for r in c['sources']}!=set(paths):raise ValueError('case source inventory differs')
  for r in c['sources']:
   raw_ref(r)
   if evidence not in Path(r['path']).parents:raise ValueError('case outside evidence')
  if next(r['sha256'] for r in c['sources'] if r['path']==c['extracted'])!=e['extractedSha256']:raise ValueError('extracted source differs')
 return trust,cases


# Preserve production driver's named-port, pin-binding and native XML checks.
CHECKER_SCRIPT="""import hashlib,json,os,sys,types,xml.etree.ElementTree as ET
from pathlib import Path
mode=sys.argv[4] if len(sys.argv)==5 else 'oci-cpu'
if mode not in ('oci-cpu','entry-affinity'):raise RuntimeError('unknown CPU containment')
if mode=='entry-affinity':os.sched_setaffinity(0,{11})
if sorted(os.sched_getaffinity(0))!=[11]:raise RuntimeError('container affinity differs')
p,h=sys.argv[1:3]; b=Path(p).read_bytes()
if hashlib.sha256(b).hexdigest()!=h:raise RuntimeError('driver bytes differ')
m=types.ModuleType('verified_driver');m.__file__=p;sys.modules[m.__name__]=m;exec(compile(b,p,'exec'),m.__dict__)
checks=json.loads(sys.argv[3]);ok=True
for c in checks:
 for r in c['sources']:
  if hashlib.sha256(Path(r['path']).read_bytes()).hexdigest()!=r['sha256']:raise RuntimeError('case source bytes differ')
 ports=m.check_named_ports(Path(c['reference']).read_text(),Path(c['extracted']).read_text(),c['cell'])
 pins=m.check_pin_bindings(Path('/usr/bin/klayout'),Path(c['lvsdb']),c['cell'],c['expectedPorts'],20)
 ok=ok and ports.get('pass') is True and ports.get('expected')==c['expectedPorts'] and pins.get('pass') is True
 for report in c['drc']:
  root=ET.parse(report).getroot();ok=ok and root.tag=='report-database' and root.find('items') is not None and len(root.findall('./items/item'))==0
 for r in c['sources']:
  if hashlib.sha256(Path(r['path']).read_bytes()).hexdigest()!=r['sha256']:raise RuntimeError('case source bytes differ')
print(json.dumps({'verified':ok,'affinity':sorted(os.sched_getaffinity(0)),'cases':len(checks)}))
"""


def validate_limits(info,trust,cid,mode='oci-cpu'):
 if str(info.get('Id','')).removeprefix('sha256:')!=cid or str(info.get('Image','')).removeprefix('sha256:')!=trust['imageId']:raise ValueError('container/image identity differs')
 host=info.get('HostConfig',{});config=info.get('Config',{})
 period=host.get('CpuPeriod',0);quota=host.get('CpuQuota',0);nano=host.get('NanoCpus',0)
 one_cpu=(type(period) is int and type(quota) is int and period>0 and quota==period) or nano==1000000000
 if mode not in ('oci-cpu','entry-affinity'):raise ValueError('unknown CPU containment')
 if mode=='oci-cpu' and (host.get('CpusetCpus')!='11' or not one_cpu):raise ValueError('effective OCI CPU limits differ/unavailable')
 if host.get('PidsLimit')!=64 or host.get('NetworkMode')!='none' or host.get('ReadonlyRootfs') is not True or config.get('Timeout')!=90:raise ValueError('effective OCI safety limits differ/unavailable')
 for item in ['OMP_NUM_THREADS=1','OPENBLAS_NUM_THREADS=1','MKL_NUM_THREADS=1']:
  if item not in config.get('Env',[]):raise ValueError('thread environment differs')


def execute(policy_ref,raw):
 began=time.monotonic();deadline=began+150;records=[];lock=None;marker=None;marker_ref=None;output=None;trust=None;env=None;owned_container=False;name=None;cid=None;cid_ref=None;confirmed=False;verified=False;error=None;status='FAILED';number=0;start_attempted=False
 old_handlers={s:signal.signal(s,lambda sig,_:CANCELLED.append(sig)) for s in SIGNALS}
 def command(args,seconds=10,clean=False):
  nonlocal number
  number+=1
  return run_cmd(args,env,seconds,deadline,output/('%02d-command.log'%number),records,clean)
 try:
  if len(raw)>MAX_JSON:raise ValueError('request too large')
  policy,root,lockroot=validate_policy(policy_ref);enable_subreaper();check(deadline,20)
  trust,cases=validate_request(json.loads(raw));check(deadline,20)
  output=root/uuid.uuid4().hex;output.mkdir()
  with (output/'request.json').open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
  request_ref=reference(output/'request.json')
  lock_path=lockroot/'cpu-11.lock';marker=lockroot/'cpu-11-owner.json'
  if lock_path.is_symlink():raise ValueError('lock symlink forbidden')
  lock=lock_path.open('a+')
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:status='BUSY';raise RuntimeError('CPU11 busy')
  if marker.exists() or marker.is_symlink():status='BUSY';raise RuntimeError('CPU11 prior ownership requires authenticated cleanup')
  name='acg-golden-'+output.name
  claim=write_json(output/'claim.json',{'schemaVersion':'acg.golden-pv-cpu-claim.v1','policy':policy_ref,'owner':identity(os.getpid()),'cpu':11,'containerName':name,'requestSha256':hashlib.sha256(raw).hexdigest()})
  marker_ref=write_json(marker,{'schemaVersion':'acg.golden-pv-quarantine.v1','claim':claim})
  os.sched_setaffinity(0,{11})
  if os.sched_getaffinity(0)!={11}:raise RuntimeError('holder affinity differs')
  env={'PATH':'/usr/bin:/bin','HOME':trust['xdgRuntimeDir'],'XDG_RUNTIME_DIR':trust['xdgRuntimeDir'],'LC_ALL':'C','OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
  common=[trust['podman']['path'],'--root',trust['storageRoot'],'--runroot',trust['runRoot']]
  code,text=command(common+['image','inspect','sha256:'+trust['imageId']])
  if code!=0:raise RuntimeError('image inspect failed')
  image=json.loads(text)[0]
  if str(image.get('Id','')).removeprefix('sha256:')!=trust['imageId'] or str(image.get('Digest','')).removeprefix('sha256:')!=trust['imageDigest']:raise ValueError('pinned image differs')
  code,_=command(common+['container','exists',name])
  if code!=1:raise RuntimeError('fresh container name unavailable or existence check failed')
  owned_container=True
  cidfile=output/'container.cid'
  mode=policy.get('cpuContainment','oci-cpu')
  cpu_args=['--cpuset-cpus=11','--cpus=1'] if mode=='oci-cpu' else []
  args=common+['create','--name',name,'--cidfile',str(cidfile),'--conmon-pidfile',str(output/'conmon.pid'),'--network=none','--read-only']+cpu_args+['--pids-limit=64','--timeout=90','--tmpfs','/tmp:rw,mode=1777','--env','HOME=/tmp','--env','OMP_NUM_THREADS=1','--env','OPENBLAS_NUM_THREADS=1','--env','MKL_NUM_THREADS=1','--volume',trust['evidenceRoot']+':'+trust['evidenceRoot']+':ro','sha256:'+trust['imageId'],'/usr/bin/python3','-I','-B','-c',CHECKER_SCRIPT,trust['driver']['path'],trust['driver']['sha256'],json.dumps(cases),mode]
  code,_=command(args)
  if code!=0:raise RuntimeError('container create failed')
  cid=cidfile.read_text().strip()
  if not re.fullmatch('[0-9a-f]{64}',cid):raise ValueError('actual container ID missing')
  # Podman removes --cidfile on rm; preserve its exact bytes before cleanup.
  retained_cid=output/'container-id-retained.txt'
  with retained_cid.open('xb') as stream:stream.write(cidfile.read_bytes());stream.flush();os.fsync(stream.fileno())
  fsync_dir(output)
  cid_ref=reference(retained_cid)
  if raw_ref(cid_ref,128).decode().strip()!=cid:raise ValueError('retained container ID differs')
  code,text=command(common+['container','inspect',cid])
  if code!=0:raise RuntimeError('container inspect failed')
  validate_limits(json.loads(text)[0],trust,cid,mode)
  start_attempted=True
  code,text=command(common+['start','--attach',cid],90)
  if code!=0:raise RuntimeError('native checker failed')
  observed=json.loads(text)
  if set(observed)!={'verified','affinity','cases'} or observed['verified'] is not True or observed['affinity']!=[11] or observed['cases']!=3:raise ValueError('actual golden checks/affinity failed')
  validate_request(json.loads(raw));raw_ref(policy_ref)
  verified=True
 except Exception as exc:error=type(exc).__name__+': '+str(exc)
 finally:
  # No scientific success is required for cleanup. Never delete a foreign marker.
  try:
   if owned_container:
    target=cid or name
    code,_=command(common+['rm','--force',target],8,True)
    # Existence exit 1 means absent; 125/other errors remain unknown.
    absent_code,_=command(common+['container','exists',target],4,True)
    name_code,_=command(common+['container','exists',name],4,True)
    confirmed=code==0 and absent_code==1 and name_code==1
   else:confirmed=all(r['groupAbsent'] for r in records)
   confirmed=confirmed and all(r['groupAbsent'] for r in records)
   if marker_ref:
    raw_ref(marker_ref)
    if confirmed:
     write_json(output/'cleanup.json',{'schemaVersion':'acg.golden-pv-cleanup.v1','claim':claim,'containerId':cid,'containerName':name,'groupsAbsent':True,'processes':records})
     # Marker remains until a separate post-wait audit process confirms cleanup.
  except Exception as exc:confirmed=False;error=(error or '')+'; cleanup: '+str(exc)
  if lock:lock.close()
  for sig,handler in old_handlers.items():signal.signal(sig,handler)
 if CANCELLED:verified=False
 if time.monotonic()>=deadline:verified=False;error=(error or '')+'; whole deadline exceeded'
 # Receipt metadata failure must not erase the primary failure or cleanup record.
 conmon_ref=None
 try:
  if output is not None and (output/'conmon.pid').is_file():conmon_ref=reference(output/'conmon.pid')
  if cid is not None and cid_ref is None:raise ValueError('retained container ID witness unavailable')
 except Exception as exc:
  verified=False;confirmed=False;error=(error or '')+'; receipt metadata: '+type(exc).__name__+': '+str(exc)
 status='VERIFIED' if verified and confirmed else ('QUARANTINED' if marker_ref and not confirmed else status)
 value={'schemaVersion':RESULT,'policy':policy_ref,'requestSha256':hashlib.sha256(raw).hexdigest(),'verified':status=='VERIFIED','cleanupConfirmed':confirmed,'status':status,'cpuContainment':policy.get('cpuContainment','oci-cpu') if 'policy' in locals() else None,'startAttempted':start_attempted,'conmonPidFile':conmon_ref,'containerId':cid,'containerIdFile':cid_ref,'containerName':name,'claim':claim if marker_ref else None,'marker':marker_ref,'request':request_ref if output else None,'processes':records,'elapsedSeconds':time.monotonic()-began,'error':error}
 if output:value['receipt']=write_json(output/'result.json',value)
 return value


def audit_cleanup(policy_ref,raw):
 # Independent process, called only with the bridge's own actual parent wait.
 started=time.monotonic();deadline=started+15
 policy,root,lockroot=validate_policy(policy_ref);enable_subreaper()
 value=json.loads(raw)
 if set(value)!={'schemaVersion','execution','parent'} or value['schemaVersion']!='acg.golden-pv-cleanup-request.v1':raise ValueError('cleanup request differs')
 execution=value['execution'];r=read_ref(execution);parent=value['parent']
 if set(parent)!={'argv','pid','pgid','startTicks','exitCode','signal','waitObserved','groupsAbsent'} or parent['waitObserved'] is not True or parent['groupsAbsent'] is not True or type(parent['exitCode']) is not int or parent['signal'] is not None:raise ValueError('actual completed parent wait required')
 if r['policy']!=policy_ref or r['schemaVersion']!=RESULT or r.get('claim') is None or r.get('marker') is None:raise ValueError('no owned execution seal')
 out=Path(execution['path']).parent
 if out.parent!=root or Path(execution['path']).name!='result.json':raise ValueError('execution outside private fresh output')
 claim=read_ref(r['claim']);owner=claim['owner']
 if r['claim']['path']!=str(out/'claim.json') or claim['policy']!=policy_ref or claim['cpu']!=11:raise ValueError('claim differs')
 if r.get('containerName')!=claim.get('containerName') or claim['containerName']!='acg-golden-'+out.name:raise ValueError('container name differs from original claim')
 cid=r.get('containerId')
 if cid is not None:
  if not isinstance(cid,str) or not re.fullmatch('[0-9a-f]{64}',cid) or r.get('containerIdFile',{}).get('path')!=str(out/'container-id-retained.txt') or raw_ref(r['containerIdFile'],128).decode().strip()!=cid:raise ValueError('container ID differs from actual retained cidfile')
 elif r.get('containerIdFile') is not None:raise ValueError('unexpected container ID witness')
 if any(parent[k]!=owner[k] for k in ['pid','pgid','startTicks']) or parent['pid']!=parent['pgid']:raise ValueError('parent identity differs from actual holder')
 argv=parent['argv']
 if not isinstance(argv,list) or len(argv)!=9 or argv[:3]!=[policy['python']['path'],'-I','-B'] or argv[3]!='-c' or argv[4]!=BOOTSTRAP or argv[5:]!=[policy['helper']['path'],policy['helper']['sha256'],policy_ref['path'],policy_ref['sha256']]:raise ValueError('parent argv differs')
 # Do not revalidate scientific inputs merely to release a failed attempt.
 now=identity(owner['pid'])
 if (now and now['startTicks']==owner['startTicks']) or not group_absent(owner['pgid']):raise ValueError('holder still present')
 for record in r['processes']:
  if record.get('pid') is None:continue
  now=identity(record['pid'])
  if (now and now['startTicks']==record['startTicks']) or not group_absent(record['pgid']):raise ValueError('owned child still present')
 lockpath=lockroot/'cpu-11.lock';marker=lockroot/'cpu-11-owner.json'
 if lockpath.is_symlink():raise ValueError('lock symlink forbidden')
 with lockpath.open('a+') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  if r['marker']['path']!=str(marker):raise ValueError('marker path differs')
  mark=read_ref(r['marker'])
  if mark!={'schemaVersion':'acg.golden-pv-quarantine.v1','claim':r['claim']}:raise ValueError('canonical marker no longer matches exact claim')
  conmon=out/'conmon.pid'
  if type(r.get('startAttempted')) is not bool:raise ValueError('start-attempt witness unavailable')
  if conmon.exists():
   if not isinstance(r.get('conmonPidFile'),dict) or r['conmonPidFile'].get('path')!=str(conmon):raise ValueError('conmon witness binding unavailable')
   text=raw_ref(r['conmonPidFile'],128).decode().strip()
   if not text.isdigit() or int(text)<=1:raise ValueError('conmon identity unavailable')
   if identity(int(text)) is not None:raise ValueError('conmon still present or identity uncertain')
  elif r['startAttempted'] or r.get('conmonPidFile') is not None:raise ValueError('started container conmon identity unavailable')
  request=read_ref(r['request'])
  if r['request']['path']!=str(out/'request.json') or r['request']['sha256']!=r['requestSha256'] or claim['requestSha256']!=r['requestSha256']:raise ValueError('retained execution request differs')
  trust=request['trust'];raw_ref(trust['podman'])
  env={'PATH':'/usr/bin:/bin','HOME':trust['xdgRuntimeDir'],'XDG_RUNTIME_DIR':trust['xdgRuntimeDir'],'LC_ALL':'C'}
  common=[trust['podman']['path'],'--root',trust['storageRoot'],'--runroot',trust['runRoot']];records=[]
  # Both exact container ID and the preclaimed unique name must be absent.
  for i,target in enumerate(dict.fromkeys(x for x in [r['containerId'],r['containerName']] if x)):
   code,_=run_cmd(common+['container','exists',target],env,4,deadline,out/('audit-%d.log'%i),records,cleanup=True)
   if code!=1:raise ValueError('container absence unavailable')
  raw_ref(policy_ref);raw_ref(r['marker'])
  release={'schemaVersion':'acg.golden-pv-cleanup-audit.v1','execution':execution,'policy':policy_ref,'parent':parent,'claim':r['claim'],'processes':records,'containerAbsent':True,'groupsAbsent':True,'elapsedSeconds':time.monotonic()-started}
  release_ref=write_json(out/'release.json',release)
  if time.monotonic()>=deadline:raise TimeoutError('independent cleanup audit deadline')
  marker.unlink();fsync_dir(marker.parent)
 return {'schemaVersion':'acg.golden-pv-cleanup-audit-result.v1','cleanupConfirmed':True,'release':release_ref}


def main():
 if len(sys.argv) not in (3,4):raise ValueError('policy path/hash required')
 raw=sys.stdin.buffer.read(MAX_JSON+1)
 policy_ref={'path':sys.argv[1],'sha256':sys.argv[2]}
 if len(sys.argv)==4:
  if sys.argv[3]!='--audit-cleanup':raise ValueError('unknown private operation')
  value=audit_cleanup(policy_ref,raw)
  print(json.dumps(value,allow_nan=False));return 0
 value=execute(policy_ref,raw)
 print(json.dumps({k:value[k] for k in ['schemaVersion','verified','cleanupConfirmed','status','receipt'] if k in value},allow_nan=False))
 return 0 if value['verified'] else 1
if __name__=='__main__':raise SystemExit(main())

