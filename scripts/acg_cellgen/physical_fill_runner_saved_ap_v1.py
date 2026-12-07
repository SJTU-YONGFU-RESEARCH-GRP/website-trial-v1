"""Scheduler-bound single native post-route filler operation."""
import json,os,sys
import physical_continuation_closure_v1 as helper_closure
import saved_ap_fill_lineage_v1 as lineage
from pathlib import Path
sys.path.insert(0,'/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1')
from supervisor import run
from paired_split_pdn_handoff_v2 import checked,sha

def check(q):
 if q.get('schema')!='acg.physical-fill-request.v1' or q.get('eligibleForFlow') is not False or q.get('eligibleForPpa') is not False or type(q.get('timeoutSeconds')) is not int or not 1<=q['timeoutSeconds']<=1200:raise ValueError('invalid fill request')
 helper_closure.require(q['bindings'],[__file__,str(Path(__file__).with_name('physical_fill_native_saved_ap_v1.py'))])
 for p,h in q['bindings'].items():
  if not Path(p).is_absolute() or sha(p)!=h:raise ValueError('binding changed '+p)
 sources=[__file__,str(Path(__file__).with_name('physical_fill_native_saved_ap_v1.py')),str(Path(__file__).with_name('physical_continuation_fill_v1.py')),'/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py',q['openroad'],q['inputOdb']['path'],q['manifest']['path'],q['supportReport']['path']]+[x['path'] for x in q['fillerLefs'].values()]
 if any(q['bindings'].get(str(Path(p).resolve()))!=sha(p) for p in sources):raise ValueError('missing fill executable/geometry binding')
 for r in [q['inputOdb'],q['manifest'],q['supportReport']]+list(q['fillerLefs'].values()):checked(r)
 if q.get('detailProtocol')!='acg.saved-ap-detail.v1':raise ValueError('wrong detail protocol')
 lineage.verify(q['detailEvidence'],q['branch'],q['replay'],q['inputOdb'])

def allocation(a,ref,q,out,affinity):
 if (a.get('schemaVersion')!='acg.scheduler.allocation.v1' or a.get('operation')!='physical-diagnostic-fill' or a.get('plan')!=ref or a.get('executionOutput')!=out or a.get('nativeOutput')!=q['output'] or a.get('threads')!=1 or type(a.get('cpu')) is not int or set(affinity)!={a['cpu']} or a.get('nativeWallSeconds')!=q['timeoutSeconds'] or a.get('wallSeconds')!=q['timeoutSeconds']+4 or a.get('noRetry') is not True):raise ValueError('fill lease mismatch')

def main(path,expected,lease,lease_sha,out):
 ref={'path':path,'sha256':expected};checked(ref);checked({'path':lease,'sha256':lease_sha});q=json.loads(Path(path).read_text());check(q)
 allocation(json.loads(Path(lease).read_text()),ref,q,out,os.sched_getaffinity(0))
 output=Path(out)
 if not output.is_absolute() or output.exists() or Path(q['output']).exists():raise ValueError('fresh output required')
 output.mkdir(parents=True);script=str(Path(__file__).with_name('physical_fill_native_saved_ap_v1.py').resolve())
 env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG')};env.update(LC_ALL='C',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',ACG_FILL_REQUEST=path,ACG_FILL_SHA256=expected)
 argv=[q['openroad'],'-no_init','-exit','-threads','1','-python',script]
 (output/'invocation.json').write_text(json.dumps({'request':ref,'lease':{'path':lease,'sha256':lease_sha},'argv':argv,'affinity':sorted(os.sched_getaffinity(0))},indent=2)+'\n')
 proc=run(argv,output/'native.log',output/'process.json',q['timeoutSeconds'],env);errors=[]
 try:
  check(q);checked(ref);checked({'path':lease,'sha256':lease_sha})
  result=json.loads((Path(q['output'])/'result.json').read_text());checked(result['candidate'])
  if proc.get('status')!='COMPLETED' or proc.get('exitCode')!=0 or proc.get('groupAbsent') is not True or result.get('status')!='PASS' or result.get('input')!=q['inputOdb']:raise ValueError('fill native failed')
 except Exception as e:errors.append(repr(e))
 (output/'result.json').write_text(json.dumps({'schema':'acg.physical-fill-execution.v1','status':'PASS' if not errors else 'FAIL','process':proc,'revalidationErrors':errors,'eligibleForFlow':False,'eligibleForPpa':False},indent=2)+'\n')
 return int(bool(errors))
if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
