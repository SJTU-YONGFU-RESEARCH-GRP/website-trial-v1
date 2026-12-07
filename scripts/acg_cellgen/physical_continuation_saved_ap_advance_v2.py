"""Saved-AP detail to fill handoff. Preparation/capture only; never runs native."""
import argparse,copy,json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha
import physical_fill_prepare_saved_ap_v1 as fill_prepare
import physical_fill_provenance_saved_ap_v1 as fill_provenance
import saved_ap_detail_request_v1 as detail
import postfill_export_prepare_saved_ap_v2 as export_prepare
import postfill_export_provenance_saved_ap_v1 as export_provenance
import postfill_merge_prepare_saved_ap_v1 as merge_prepare
import postfill_merge_provenance_saved_ap_v1 as merge_provenance

def ref(path):
 p=Path(path).resolve();return {'path':str(p),'sha256':sha(p)}
def read(r):return json.loads(checked(r).read_text())
def prepare(spec_ref,work):
 s=read(spec_ref);branch=s.get('branch')
 if s.get('schema')!='acg.saved-ap-fill-advance.v1' or branch not in ('reference','treatment') or s.get('eligibleForFlow') is not False:raise ValueError('invalid saved-AP advance')
 c=read(s['baseConfig']);e=read(s['predecessorEvidence'])
 if c.get('branch')!=branch or 'detailEvidence' in c:raise ValueError('branch or predecessor override')
 c=copy.deepcopy(c);c['detailEvidence']=e
 root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute work required')
 root.mkdir(parents=True);cp=root/'config.json';cp.write_text(json.dumps(c,sort_keys=True,indent=2)+'\n')
 prepared=fill_prepare.prepare(ref(cp),str(root/'prepared'))
 out={'schema':'acg.saved-ap-fill-advanced.v1','stage':'fill','branch':branch,'spec':spec_ref,'predecessorEvidence':s['predecessorEvidence'],'config':ref(cp),'prepared':prepared,'request':prepared['request'],'nativeExecuted':False,'schedulerLeaseRequired':True,'eligibleForFlow':False,'eligibleForPpa':False}
 op=root/'advance.json';op.write_text(json.dumps(out,sort_keys=True,indent=2)+'\n');return ref(op)
def prepare_export(spec_ref,work):
 s=read(spec_ref);branch=s.get('branch')
 if s.get('schema')!='acg.saved-ap-export-advance.v1' or branch not in ('reference','treatment') or s.get('eligibleForFlow') is not False:raise ValueError('invalid saved-AP export advance')
 c=read(s['baseConfig']);e=read(s['predecessorEvidence'])
 if c.get('branch')!=branch or 'fillEvidence' in c:raise ValueError('branch or predecessor override')
 c=copy.deepcopy(c);c['fillEvidence']=e
 root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute work required')
 root.mkdir(parents=True);cp=root/'config.json';cp.write_text(json.dumps(c,sort_keys=True,indent=2)+'\n')
 prepared=export_prepare.prepare(ref(cp),str(root/'prepared'))
 out={'schema':'acg.saved-ap-export-advanced.v1','stage':'export','branch':branch,'spec':spec_ref,'predecessorEvidence':s['predecessorEvidence'],'config':ref(cp),'prepared':prepared,'request':prepared['request'],'nativeExecuted':False,'schedulerLeaseRequired':True,'eligibleForFlow':False,'eligibleForPpa':False}
 op=root/'advance.json';op.write_text(json.dumps(out,sort_keys=True,indent=2)+'\n');return ref(op)
def capture_export(advance_ref,lease_ref,run_dir,output):
 a=read(advance_ref);qref=a['request'];q=read(qref);run=Path(run_dir)
 if a.get('schema')!='acg.saved-ap-export-advanced.v1' or a.get('stage')!='export' or a.get('branch')!=q.get('branch') or a.get('nativeExecuted') is not False:raise ValueError('invalid export advance')
 if not run.is_absolute() or not run.is_dir():raise ValueError('missing execution')
 e={'request':qref,'execution':ref(run/'result.json'),'invocation':ref(run/'invocation.json'),'producer':ref(Path(q['outputDir'])/'result.json'),'lease':lease_ref}
 export_provenance.verify(**e);return write(e,output)
def prepare_merge(spec_ref,work):
 s=read(spec_ref);branch=s.get('branch')
 if s.get('schema')!='acg.saved-ap-merge-advance.v1' or branch not in ('reference','treatment') or s.get('eligibleForFlow') is not False:raise ValueError('invalid saved-AP merge advance')
 c=read(s['baseConfig']);e=read(s['predecessorEvidence'])
 if 'exportEvidence' in c:raise ValueError('predecessor override')
 request=read(e['request'])
 if request.get('branch')!=branch:raise ValueError('export branch mismatch')
 c=copy.deepcopy(c);c['exportEvidence']=e
 root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute work required')
 root.mkdir(parents=True);cp=root/'config.json';cp.write_text(json.dumps(c,sort_keys=True,indent=2)+'\n')
 prepared=merge_prepare.prepare(ref(cp),str(root/'prepared'))
 out={'schema':'acg.saved-ap-merge-advanced.v1','stage':'merge','branch':branch,'spec':spec_ref,'predecessorEvidence':s['predecessorEvidence'],'config':ref(cp),'prepared':prepared,'request':prepared['request'],'nativeExecuted':False,'schedulerLeaseRequired':True,'eligibleForFlow':False,'eligibleForPpa':False}
 op=root/'advance.json';op.write_text(json.dumps(out,sort_keys=True,indent=2)+'\n');return ref(op)
def capture_merge(advance_ref,lease_ref,run_dir,output):
 a=read(advance_ref);qref=a['request'];q=read(qref);run=Path(run_dir)
 if a.get('schema')!='acg.saved-ap-merge-advanced.v1' or a.get('stage')!='merge' or a.get('nativeExecuted') is not False:raise ValueError('invalid merge advance')
 if read(q['exportRequest']).get('branch')!=a.get('branch') or not run.is_absolute() or not run.is_dir():raise ValueError('merge branch or execution mismatch')
 inv=ref(run/'invocation.json')
 if read(inv).get('lease')!=lease_ref:raise ValueError('merge lease mismatch')
 e={'request_ref':qref,'result_ref':ref(Path(q['outputDir'])/'result.json'),'invocation_ref':inv,'process_ref':ref(run/'process.json')}
 merge_provenance.verify(**e);return write(e,output)
def capture_detail(request_ref,execution_ref,invocation_ref,result_ref,branch,output):
 evidence=locals().copy();evidence.pop('branch');evidence.pop('output')
 result=detail.verify(**evidence)
 if branch not in ('reference','treatment') or result.get('branch')!=branch:raise ValueError('detail branch mismatch')
 return write(evidence,output)
def capture_fill(advance_ref,lease_ref,run_dir,output):
 a=read(advance_ref);qref=a['request'];q=read(qref);run=Path(run_dir)
 if a.get('schema')!='acg.saved-ap-fill-advanced.v1' or a.get('stage')!='fill' or a.get('branch')!=q.get('branch') or a.get('nativeExecuted') is not False:raise ValueError('invalid fill advance')
 if not run.is_absolute() or not run.is_dir():raise ValueError('missing execution')
 e={'request':qref,'execution':ref(run/'result.json'),'invocation':ref(run/'invocation.json'),'result':ref(Path(q['output'])/'result.json'),'lease':lease_ref}
 fill_provenance.verify(**e);return write(e,output)
def write(e,path):
 p=Path(path)
 if not p.is_absolute() or p.exists():raise ValueError('fresh absolute evidence output required')
 p.write_text(json.dumps(e,sort_keys=True,indent=2)+'\n');return ref(p)
def main():
 p=argparse.ArgumentParser();p.add_argument('--spec');p.add_argument('--work');p.add_argument('--capture-detail');p.add_argument('--execution');p.add_argument('--invocation');p.add_argument('--result');p.add_argument('--branch');p.add_argument('--capture-fill');p.add_argument('--capture-export');p.add_argument('--capture-merge');p.add_argument('--export',action='store_true');p.add_argument('--merge',action='store_true');p.add_argument('--lease');p.add_argument('--run-dir');p.add_argument('--output');a=p.parse_args()
 if a.capture_merge:
  if any((a.spec,a.work,a.capture_detail,a.capture_fill,a.capture_export,a.execution,a.invocation,a.result,a.branch,a.export,a.merge)) or not all((a.lease,a.run_dir,a.output)):p.error('capture merge requires advance, lease, run-dir, output')
  result=capture_merge(ref(a.capture_merge),ref(a.lease),a.run_dir,a.output)
 elif a.capture_export:
  if any((a.spec,a.work,a.capture_detail,a.capture_fill,a.execution,a.invocation,a.result,a.branch,a.export)) or not all((a.lease,a.run_dir,a.output)):p.error('capture export requires advance, lease, run-dir, output')
  result=capture_export(ref(a.capture_export),ref(a.lease),a.run_dir,a.output)
 elif a.capture_detail:
  if any((a.spec,a.work,a.capture_fill,a.lease,a.run_dir)) or not all((a.execution,a.invocation,a.result,a.branch,a.output)):p.error('capture detail requires request, execution, invocation, result, branch, output')
  result=capture_detail(ref(a.capture_detail),ref(a.execution),ref(a.invocation),ref(a.result),a.branch,a.output)
 elif a.capture_fill:
  if any((a.spec,a.work,a.execution,a.invocation,a.result,a.branch)) or not all((a.lease,a.run_dir,a.output)):p.error('capture requires advance, lease, run-dir, output')
  result=capture_fill(ref(a.capture_fill),ref(a.lease),a.run_dir,a.output)
 else:
  if not a.spec or not a.work or any((a.lease,a.run_dir,a.output,a.execution,a.invocation,a.result,a.branch)):p.error('prepare requires spec and work')
  if a.export and a.merge:p.error('select one stage')
  result=(prepare_merge if a.merge else prepare_export if a.export else prepare)(ref(a.spec),a.work)
 print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
