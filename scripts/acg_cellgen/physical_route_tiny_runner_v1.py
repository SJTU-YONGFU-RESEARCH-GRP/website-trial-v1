"""Lease-bound tiny ORFS capability, serial native processes and hard deadline."""
import hashlib,json,os,sys,time
from pathlib import Path
sys.path.insert(0,'/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1')
from supervisor import run

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def main(request,digest,lease,lease_digest,execution):
 if sha(request)!=digest or sha(lease)!=lease_digest:raise ValueError('identity mismatch')
 q=json.loads(Path(request).read_text());a=json.loads(Path(lease).read_text());ref={'path':request,'sha256':digest}
 if q.get('schema')!='acg.tiny-orfs-route-capability.v1' or q.get('eligibleForFlow') is not False or q.get('timeoutSeconds')!=180 or q.get('cleanupSeconds')!=4:raise ValueError('bad fixture')
 if (a.get('schemaVersion')!='acg.scheduler.allocation.v1' or a.get('operation')!='tiny-orfs-route-capability' or a.get('plan')!=ref or a.get('executionOutput')!=execution or a.get('nativeOutput')!=q['output'] or a.get('nativeWallSeconds')!=180 or a.get('wallSeconds')!=184 or a.get('threads')!=1 or type(a.get('cpu')) is not int or set(os.sched_getaffinity(0))!={a['cpu']} or a.get('noRetry') is not True):raise ValueError('bad lease')
 for p,h in q['bindings'].items():
  if sha(p)!=h:raise ValueError('binding mismatch '+p)
 out=Path(execution);native=Path(q['output'])
 if not out.is_absolute() or out.exists() or native.exists():raise ValueError('fresh output required')
 out.mkdir(parents=True);(native/'results').mkdir(parents=True);(native/'reports').mkdir()
 env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'HOME':os.environ['HOME'],**q['env']};deadline=time.monotonic()+180;results=[];error=None
 (out/'invocation.json').write_text(json.dumps({'request':ref,'lease':{'path':lease,'sha256':lease_digest},'affinity':sorted(os.sched_getaffinity(0)),'actions':q['actions']},indent=2)+'\n')
 try:
  for i,action in enumerate(q['actions']):
   remaining=int(deadline-time.monotonic())
   if remaining<=0:raise TimeoutError('total deadline')
   argv=[q['tool'],'-no_init','-exit','-threads','1',action]
   proc=run(argv,out/f'{i}.log',out/f'{i}.json',remaining,env);results.append(proc)
   if proc.get('status')!='COMPLETED' or proc.get('exitCode')!=0 or proc.get('groupAbsent') is not True:raise RuntimeError('stage failed '+str(i))
  for p in (native/'results/5_1_grt.odb',native/'results/5_2_route.odb',native/'reports/drt_antennas.log'):
   if not p.is_file():raise ValueError('missing actual output '+str(p))
 except Exception as e:error=repr(e)
 try:
  if sha(request)!=digest or sha(lease)!=lease_digest:raise ValueError('request/lease changed')
  for p,h in q['bindings'].items():
   if sha(p)!=h:raise ValueError('post-binding mismatch '+p)
 except Exception as e:error=(error+'; ' if error else '')+repr(e)
 (out/'result.json').write_text(json.dumps({'schema':'acg.tiny-orfs-route-execution.v1','status':'FAIL' if error else 'PASS','error':error,'processes':results,'eligibleForFlow':False,'eligibleForPpa':False},indent=2)+'\n')
 return int(error is not None)
if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
