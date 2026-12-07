"""Run one scheduler-bound serialized-GDS merge, with no implicit retry."""
import json,os,sys
from pathlib import Path
sys.path.insert(0,'/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1')
from supervisor import run
from paired_split_pdn_handoff_v5 import checked,sha

def main(request,expected,lease,lease_sha,output):
 ref={'path':request,'sha256':expected};checked(ref);checked({'path':lease,'sha256':lease_sha})
 q=json.loads(Path(request).read_text());a=json.loads(Path(lease).read_text())
 if q.get('schema')!='acg.postfill-gds-merge-saved-ap-request.v1' or q.get('eligibleForFlow') is not False or q.get('exportProtocol')!='acg.saved-ap-fill.v1':raise ValueError('invalid merge request')
 if (a.get('schemaVersion')!='acg.scheduler.allocation.v1' or a.get('operation')!='postfill-gds-merge' or a.get('plan')!=ref or a.get('executionOutput')!=output or a.get('nativeOutput')!=q['outputDir'] or a.get('threads')!=1 or type(a.get('cpu')) is not int or set(os.sched_getaffinity(0))!={a['cpu']} or type(a.get('nativeWallSeconds')) is not int or not 1<=a['nativeWallSeconds']<=240 or a.get('wallSeconds')!=a['nativeWallSeconds']+4 or a.get('noRetry') is not True):raise ValueError('merge lease mismatch')
 exp=json.loads(checked(q['exportRequest']).read_text());bindings=exp['bindings']
 for p,h in bindings.items():
  if sha(p)!=h:raise ValueError('binding changed '+p)
 script=str(Path(__file__).with_name('postfill_gds_merge_saved_ap_v1.py').resolve());tool=a['klayout']
 if any(bindings.get(p)!=sha(p) for p in (script,tool,str(Path(__file__).resolve()))):raise ValueError('unbound merge executor')
 out=Path(output)
 if not out.is_absolute() or out.exists() or Path(q['outputDir']).exists():raise ValueError('fresh output required')
 out.mkdir(parents=True);argv=[tool,'-b','-r',script,'-rd','request='+request,'-rd','request_sha256='+expected]
 (out/'invocation.json').write_text(json.dumps({'request':ref,'lease':{'path':lease,'sha256':lease_sha},'argv':argv,'affinity':sorted(os.sched_getaffinity(0))},indent=2)+'\n')
 env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG')};env.update(LC_ALL='C',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
 proc=run(argv,out/'native.log',out/'process.json',a['nativeWallSeconds'],env);errors=[]
 try:
  checked(ref);checked({'path':lease,'sha256':lease_sha})
  for p,h in bindings.items():
   if sha(p)!=h:raise ValueError('post-binding changed')
  result=json.loads((Path(q['outputDir'])/'result.json').read_text());checked(result['candidate'])
  if proc.get('status')!='COMPLETED' or proc.get('exitCode')!=0 or proc.get('groupAbsent') is not True or result.get('status')!='PASS':raise ValueError('merge failed')
 except Exception as e:errors.append(repr(e))
 (out/'result.json').write_text(json.dumps({'schema':'acg.postfill-gds-merge-execution.v1','status':'FAIL' if errors else 'PASS','process':proc,'errors':errors,'eligibleForFlow':False,'eligibleForPpa':False},indent=2)+'\n')
 return int(bool(errors))
if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
