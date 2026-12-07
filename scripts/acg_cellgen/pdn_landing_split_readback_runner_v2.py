"""One authorized, bounded read-only PDN serialized readback."""
import os,sys,json
from pathlib import Path
sys.path.insert(0,'/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1')
sys.path.insert(0,'/home/duhaochen/website-trial-v1/scripts/acg_cellgen')
from supervisor import run
from pdn_landing_generation_stage_v1 import digest
from pdn_landing_split_readback_v1 import check

def main(path,sha,lease,lease_sha,out):
 for p in (path,lease,out):
  if not Path(p).is_absolute(): raise ValueError('absolute path required')
 if digest(path)!=sha or digest(lease)!=lease_sha: raise ValueError('binding mismatch')
 m=json.loads(Path(path).read_text());check(m)
 a=json.loads(Path(lease).read_text())
 if (a.get('schemaVersion')!='acg.scheduler.allocation.v1' or a.get('operation')!='tap-replay-pdn-readback' or a.get('plan')!={'path':path,'sha256':sha} or a.get('executionOutput')!=out or a.get('nativeOutput')!=m['output'] or a.get('threads')!=1 or type(a.get('cpu')) is not int or set(os.sched_getaffinity(0))!={a['cpu']} or a.get('nativeWallSeconds')!=1200 or a.get('wallSeconds')!=1204 or a.get('geometryMutation') is not False or a.get('noRetry') is not True):raise ValueError('readback allocation/affinity mismatch')
 if m['runner']!=str(Path(__file__).resolve()) or m['script']!=str(Path(__file__).with_name('pdn_landing_split_readback_v1.py').resolve()):raise ValueError('executable mismatch')
 out=Path(out);out.mkdir(parents=True,exist_ok=False)
 env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')};env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',LC_ALL='C',ACG_PDN_RESUME=path,ACG_PDN_RESUME_SHA256=sha)
 argv=[m['openroad'],'-exit','-threads','1','-python',m['script']]
 (out/'invocation.json').write_text(json.dumps({'argv':argv,'manifestSha256':sha,'leaseSha256':lease_sha,'affinity':sorted(os.sched_getaffinity(0)),'threadEnvironment':{k:env[k] for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','LC_ALL')}},indent=2)+'\n')
 p=run(argv,out/'native.log',out/'process.json',1200,env); errors=[]
 try:
  check(m)
  if digest(path)!=sha or digest(lease)!=lease_sha: raise ValueError('post-binding mismatch')
 except Exception as e:errors.append(repr(e))
 ok=not errors and p['status']=='COMPLETED' and p.get('exitCode')==0 and p.get('groupAbsent') and Path(m['output'],'result.json').exists()
 (out/'result.json').write_text(json.dumps({'status':'PASS' if ok else 'FAIL','process':p,'revalidationErrors':errors,'eligibleForFlow':False},indent=2)+'\n');return 0 if ok else 1
if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
