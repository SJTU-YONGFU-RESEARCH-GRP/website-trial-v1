"""Bounded one-process launcher; requires an immutable request and scheduler lease."""
import os,sys,json,hashlib
from pathlib import Path
S=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1')
sys.path.insert(0,str(S))
from supervisor import run
from pdn_landing_generation_stage_v1 import validate,digest
from pdn_landing_generation_contract_v1 import validate_checkpoint

def main(request, expected_hash, lease, lease_hash, runner_dir):
 request=Path(request); lease=Path(lease); runner_dir=Path(runner_dir)
 if not all(p.is_absolute() for p in (request,lease,runner_dir)): raise ValueError('absolute paths required')
 if digest(request)!=expected_hash or digest(lease)!=lease_hash: raise ValueError('request or lease changed')
 req=json.loads(request.read_text()); validate(req)
 allocation=json.loads(lease.read_text());affinity=sorted(os.sched_getaffinity(0))
 if (allocation.get('schemaVersion')!='acg.scheduler.allocation.v1' or allocation.get('operation')!='tap-replay-pdn-generation' or allocation.get('plan')!={'path':str(request),'sha256':expected_hash} or allocation.get('executionOutput')!=str(runner_dir) or allocation.get('nativeOutput')!=req.get('outputDir') or allocation.get('threads')!=1 or type(allocation.get('cpu')) is not int or affinity!=[allocation['cpu']] or (allocation.get('nativeWallSeconds'),allocation.get('wallSeconds'))!=(1200,1204) or allocation.get('geometryMutation') is not True or allocation.get('noRetry') is not True):raise ValueError('generation allocation/affinity mismatch')
 if req.get('runnerPath')!=str(Path(__file__).resolve()) or req.get('stagePath')!=str(Path(__file__).with_name('pdn_landing_generation_stage_v1.py').resolve()): raise ValueError('source path mismatch')
 for p in (req['runnerPath'],req['stagePath'],str(S/'supervisor.py'),req['openroadExecutable']):
  if p not in req['bindings']: raise ValueError('unbound executable or helper')
 if req.get('timeoutSeconds')!=1200 or req.get('cleanupSeconds')!=4: raise ValueError('unsupported resource envelope')
 runner_dir.mkdir(parents=True,exist_ok=False)
 env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')}; env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',LC_ALL='C',ACG_PDN_REQUEST=str(request),ACG_PDN_REQUEST_SHA256=expected_hash)
 argv=[req['openroadExecutable'],'-exit','-threads','1','-python',req['stagePath']]
 (runner_dir/'invocation.json').write_text(json.dumps({'argv':argv,'requestSha256':expected_hash,'leaseSha256':lease_hash,'affinity':affinity,'threadEnvironment':{k:env[k] for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','LC_ALL','ACG_PDN_REQUEST','ACG_PDN_REQUEST_SHA256')}},indent=2)+'\n')
 proc=run(argv,runner_dir/'native.log',runner_dir/'process.json',1200,env)
 errors=[]
 try:
  validate(req)
  if digest(request)!=expected_hash or digest(lease)!=lease_hash: raise ValueError('request or lease changed')
 except Exception as e: errors.append(repr(e))
 try:
  validate_checkpoint(req,expected_hash)
 except Exception as e: errors.append(repr(e))
 ok=not errors and proc['status']=='COMPLETED' and proc.get('exitCode')==0 and proc.get('groupAbsent')
 (runner_dir/'result.json').write_text(json.dumps({'schema':'acg.placed-pdn-stage-execution.v1','status':'PASS' if ok else 'FAIL','process':proc,'revalidationErrors':errors,'eligibleForFlow':False},indent=2)+'\n')
 return 0 if ok else 1
if __name__=='__main__':
 if len(sys.argv)!=6: raise ValueError('request request-sha lease lease-sha fresh-runner-dir required')
 sys.exit(main(*sys.argv[1:]))
