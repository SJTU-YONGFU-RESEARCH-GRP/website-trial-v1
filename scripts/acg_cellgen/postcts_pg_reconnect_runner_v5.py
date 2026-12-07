"""One bounded reconnect diagnostic; exact request and scheduler lease required."""
import json,os,sys
from pathlib import Path
sys.path.insert(0,'/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1')
from supervisor import run
from paired_split_pdn_handoff_v5 import sha
import physical_continuation_closure_v1 as closure

def validate_allocation(a,path,expected,out,q,affinity):
 if (a.get('schemaVersion')!='acg.scheduler.allocation.v1' or a.get('operation')!='tap-replay-pg-reconnect'
     or a.get('plan')!={'path':path,'sha256':expected} or a.get('executionOutput')!=out
     or a.get('nativeOutput')!=q.get('outputDir') or a.get('threads')!=1
     or type(a.get('cpu')) is not int or set(affinity)!={a['cpu']}
     or (a.get('nativeWallSeconds'),a.get('wallSeconds'))!=(240,244)
     or a.get('geometryMutation') is not True or a.get('noRetry') is not True):
  raise ValueError('allocation/affinity mismatch')

def main(path,expected,lease,lease_sha,out):
 for p in (path,lease,out):
  if not Path(p).is_absolute():raise ValueError('absolute paths required')
 if sha(path)!=expected or sha(lease)!=lease_sha:raise ValueError('request or lease mismatch')
 q=json.loads(Path(path).read_text())
 if q.get('schema')!='acg.postcts-pg-reconnect-request.v1' or q.get('eligibleForFlow') is not False or (q.get('timeoutSeconds'),q.get('cleanupSeconds'))!=(240,4):raise ValueError('invalid request')
 validate_allocation(json.loads(Path(lease).read_text()),path,expected,out,q,os.sched_getaffinity(0))
 for p,h in q['bindings'].items():
  if sha(p)!=h:raise ValueError('binding changed '+p)
 script=str(Path(__file__).with_name('postcts_pg_reconnect_v5.py').resolve())
 closure.require(q['bindings'],[__file__,script])
 supervisor='/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py'
 if q['bindings'].get(supervisor)!=sha(supervisor):raise ValueError('unbound supervisor')
 if q['bindings'].get(script)!=sha(script) or q['bindings'].get(str(Path(__file__).resolve()))!=sha(__file__):raise ValueError('runner source mismatch')
 out=Path(out);out.mkdir(parents=True,exist_ok=False)
 env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')};env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',LC_ALL='C',ACG_RECONNECT_REQUEST=path,ACG_RECONNECT_REQUEST_SHA256=expected)
 argv=[q['openroad'],'-exit','-threads','1','-python',script]
 (out/'invocation.json').write_text(json.dumps({'argv':argv,'requestSha256':expected,'leaseSha256':lease_sha},indent=2)+'\n')
 proc=run(argv,out/'native.log',out/'process.json',240,env);errors=[]
 try:
  for p,h in q['bindings'].items():
   if sha(p)!=h:raise ValueError('post-binding mismatch '+p)
  if sha(path)!=expected or sha(lease)!=lease_sha:raise ValueError('post-request mismatch')
 except Exception as e:errors.append(repr(e))
 ok=not errors and proc.get('status')=='COMPLETED' and proc.get('exitCode')==0 and proc.get('groupAbsent') and (Path(q['outputDir'])/'result.json').is_file()
 (out/'result.json').write_text(json.dumps({'schema':'acg.postcts-pg-reconnect-execution.v1','status':'PASS' if ok else 'FAIL','eligibleForFlow':False,'process':proc,'revalidationErrors':errors},indent=2)+'\n')
 return 0 if ok else 1
if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
