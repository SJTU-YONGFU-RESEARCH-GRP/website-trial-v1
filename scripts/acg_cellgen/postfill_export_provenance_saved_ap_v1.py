"""Verify source-bound post-fill export execution; not a flow qualification."""
import json
from pathlib import Path
from paired_split_pdn_handoff_v1 import checked,sha
import physical_fill_provenance_saved_ap_v1 as fill_proof
import postfill_export_runner_saved_ap_v1 as runner

def load(ref):return json.loads(checked(ref).read_text())
def verify(request,producer,invocation,execution,lease):
 q=load(request);r=load(producer);i=load(invocation);e=load(execution);checked(lease)
 proof=fill_proof.verify(**q['fillEvidence'])
 if proof['candidate']['path']!=q['inputOdb']:raise ValueError('export input not authenticated fill')
 if q.get('fillProtocol')!='acg.saved-ap-fill.v1' or q.get('schema')!='acg.postfill-native-export-request.v2' or q.get('eligibleForFlow') is not False:raise ValueError('bad export request')
 for p,h in q['bindings'].items():
  if not Path(p).is_absolute() or sha(p)!=h:raise ValueError('export binding changed')
 script=str(Path(__file__).with_name('postfill_native_export_saved_ap_v1.py').resolve())
 runner_path=str(Path(__file__).with_name('postfill_export_runner_saved_ap_v1.py').resolve())
 if any(q['bindings'].get(p)!=sha(p) for p in (script,runner_path,q['openroad'],q['inputOdb'])):raise ValueError('missing executable/source/input binding')
 if i.get('requestSha256')!=request['sha256'] or i.get('leaseSha256')!=lease['sha256'] or i.get('argv')!=[q['openroad'],'-exit','-threads','1','-python',script]:raise ValueError('export invocation mismatch')
 run_dir=Path(execution['path']).parent
 if Path(invocation['path'])!=run_dir/'invocation.json' or Path(execution['path'])!=run_dir/'result.json':raise ValueError('execution files mismatch')
 runner.validate_allocation(load(lease),request['path'],request['sha256'],str(run_dir),q,i.get('affinity',[]))
 p=e.get('process',{})
 if json.loads((run_dir/'process.json').read_text())!=p or e.get('schema')!='acg.postfill-native-export-execution.v2' or e.get('status')!='PASS' or e.get('eligibleForFlow') is not False or e.get('revalidationErrors')!=[] or p.get('status')!='COMPLETED' or p.get('exitCode')!=0 or p.get('groupAbsent') is not True:raise ValueError('export execution failed')
 out=Path(q['outputDir'])
 if producer['path']!=str(out/'result.json') or r.get('schema')!='acg.postfill-native-export-result.v1' or r.get('status')!='PASS' or r.get('eligibleForFlow') is not False or r.get('requestSha256')!=request['sha256'] or r.get('branch')!=q['branch'] or r.get('inputOdb')!={'path':q['inputOdb'],'sha256':q['bindings'][q['inputOdb']]}:raise ValueError('producer mismatch')
 for key,name in [('def','final.def'),('inventory','inventory.json')]:
  if r[key]['path']!=str(out/name):raise ValueError('unexpected export output')
  checked(r[key])
 return {'request':request,'producer':producer,'invocation':invocation,'execution':execution,'lease':lease,'inputOdb':r['inputOdb'],'def':r['def'],'inventory':r['inventory'],'eligibleForFlow':False}
