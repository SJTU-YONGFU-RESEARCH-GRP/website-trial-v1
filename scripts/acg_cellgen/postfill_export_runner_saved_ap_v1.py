"""Bounded one-process native post-fill export; requires scheduler lease."""
import json,os,sys
from pathlib import Path
sys.path.insert(0,'/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1')
from supervisor import run
from paired_split_pdn_handoff_v1 import sha
import physical_fill_provenance_saved_ap_v1 as fill_proof
import physical_continuation_closure_v1 as closure

def validate_allocation(a,path,expected,out,q,affinity):
 if (a.get('schemaVersion')!='acg.scheduler.allocation.v1' or a.get('operation')!='postfill-native-export' or a.get('plan')!={'path':path,'sha256':expected} or a.get('executionOutput')!=out or a.get('nativeOutput')!=q['outputDir'] or a.get('threads')!=1 or type(a.get('cpu')) is not int or set(affinity)!={a['cpu']} or a.get('nativeWallSeconds')!=q['timeoutSeconds'] or a.get('wallSeconds')!=q['timeoutSeconds']+4 or a.get('noRetry') is not True):raise ValueError('export lease/affinity mismatch')

def main(path,expected,lease,lease_sha,out):
 if any(not Path(p).is_absolute() for p in (path,lease,out)) or sha(path)!=expected or sha(lease)!=lease_sha:raise ValueError('request/lease mismatch')
 q=json.loads(Path(path).read_text())
 if q.get('schema')!='acg.postfill-native-export-request.v2' or q.get('eligibleForFlow') is not False or not 1<=q.get('timeoutSeconds',0)<=240:raise ValueError('invalid request')
 validate_allocation(json.loads(Path(lease).read_text()),path,expected,out,q,os.sched_getaffinity(0))
 if q.get('fillProtocol')!='acg.saved-ap-fill.v1':raise ValueError('wrong fill protocol')
 closure.require(q['bindings'],[__file__,str(Path(__file__).with_name('postfill_native_export_saved_ap_v1.py'))])
 if fill_proof.verify(**q['fillEvidence'])['candidate']['path']!=q['inputOdb']:raise ValueError('export fill mismatch')
 for p,h in q['bindings'].items():
  if sha(p)!=h:raise ValueError('binding changed '+p)
 script=str(Path(__file__).with_name('postfill_native_export_saved_ap_v1.py').resolve());runner=str(Path(__file__).resolve())
 if any(q['bindings'].get(p)!=sha(p) for p in (script,runner,q['openroad'],q['inputOdb'])):raise ValueError('missing executable/source/input binding')
 output=Path(out);output.mkdir(parents=True,exist_ok=False)
 env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')};env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',LC_ALL='C',ACG_POSTFILL_EXPORT_REQUEST=path,ACG_POSTFILL_EXPORT_SHA256=expected)
 argv=[q['openroad'],'-exit','-threads','1','-python',script]
 (output/'invocation.json').write_text(json.dumps({'argv':argv,'requestSha256':expected,'leaseSha256':lease_sha,'affinity':sorted(os.sched_getaffinity(0))},indent=2)+'\n')
 proc=run(argv,output/'native.log',output/'process.json',q['timeoutSeconds'],env);errors=[]
 try:
  for p,h in q['bindings'].items():
   if sha(p)!=h:raise ValueError('post-binding mismatch '+p)
  if sha(path)!=expected or sha(lease)!=lease_sha:raise ValueError('post-request mismatch')
  if fill_proof.verify(**q['fillEvidence'])['candidate']['path']!=q['inputOdb']:raise ValueError('post-export fill mismatch')
 except Exception as ex:errors.append(repr(ex))
 ok=not errors and proc.get('status')=='COMPLETED' and proc.get('exitCode')==0 and proc.get('groupAbsent') is True and (Path(q['outputDir'])/'result.json').is_file()
 (output/'result.json').write_text(json.dumps({'schema':'acg.postfill-native-export-execution.v2','status':'PASS' if ok else 'FAIL','eligibleForFlow':False,'process':proc,'revalidationErrors':errors},indent=2)+'\n')
 return 0 if ok else 1
if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
