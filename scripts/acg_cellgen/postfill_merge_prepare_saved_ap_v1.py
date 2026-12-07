"""Prepare source-frame GDS merge from a verified actual native export."""
import argparse,json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha
import postfill_export_provenance_saved_ap_v1 as export

def ref(p):
 p=Path(p).resolve();return {'path':str(p),'sha256':sha(p)}
def prepare(config_ref,work):
 c=json.loads(checked(config_ref).read_text())
 if c.get('schema')!='acg.postfill-merge-preparation-input.v1':raise ValueError('invalid merge preparation')
 e=c['exportEvidence'];actual=export.verify(**e);inventory=json.loads(checked(actual['inventory']).read_text())
 if set(inventory['masterCounts'])!=set(c['masters']):raise ValueError('actual master closure differs')
 for r in [c['technology'],c['layerMap'],c['frameAuditRequest']]+c['lefFiles']:checked(r)
 for master in c['masters'].values():
  for r in [master['gds'],master['lef']]+([master['frameEvidence']] if 'frameEvidence' in master else [])+list(master.get('frameProvenance',{}).values()):checked(r)
 q0=json.loads(checked(e['request']).read_text());bindings=q0['bindings']
 for r in (c['klayout'],c['mergeScript']):
  checked(r)
  if bindings.get(r['path'])!=r['sha256']:raise ValueError('unbound merge executable')
 if Path(c['mergeScript']['path']).name!='postfill_gds_merge_saved_ap_v1.py':raise ValueError('wrong merge implementation')
 root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute output required')
 root.mkdir(parents=True)
 q={'schema':'acg.postfill-gds-merge-saved-ap-request.v1','eligibleForFlow':False,'exportProtocol':'acg.saved-ap-fill.v1','frameAuditRequest':c['frameAuditRequest'],'exportRequest':e['request'],'exportResult':e['producer'],'exportInvocation':e['invocation'],'exportExecution':e['execution'],'exportLease':e['lease'],'technology':c['technology'],'layerMap':c['layerMap'],'lefFiles':c['lefFiles'],'masters':c['masters'],'outputDir':str(root/'native')}
 request=root/'request.json';request.write_text(json.dumps(q,sort_keys=True,indent=2)+'\n')
 return {'schema':'acg.postfill-merge-prepared.v1','request':ref(request),'config':config_ref,'actualMasters':inventory['masterCounts'],'eligibleForFlow':False,'eligibleForPpa':False}
def main():
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--work',required=True);a=p.parse_args();print(json.dumps(prepare(ref(a.config),a.work),sort_keys=True))
if __name__=='__main__':main()
