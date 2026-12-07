"""Prepare selected post-route fillers from authenticated native predecessors."""
import argparse,json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha
import physical_route_runner_v5 as route
import physical_fill_runner_v5 as runner
import postfill_master_lineage_v5 as lineage
import support_role_integration_v1 as support
import physical_continuation_closure_v1 as closure
HERE=Path(__file__).resolve().parent
SUP=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')
def ref(p):
 p=Path(p).resolve();return {'path':str(p),'sha256':sha(p)}
def prepare(config_ref,work):
 c=json.loads(checked(config_ref).read_text());branch=c.get('branch')
 if c.get('schema')!='acg.physical-fill-preparation-input.v1' or branch not in ('reference','treatment'):raise ValueError('invalid filler preparation')
 prev=route.verify(**c['detailEvidence']);candidate=prev['candidate']
 if prev['stage']!='detail' or prev['branch']!=branch:raise ValueError('wrong detailed-route predecessor')
 checked(candidate);lineage.derive(c['replay']['plan'],c['replay']['receipt'],branch)
 detail=json.loads(checked(c['detailEvidence']['request_ref']).read_text())
 global_request=json.loads(checked(detail['previousRequest']).read_text())
 if detail.get('stage')!='detail' or global_request.get('stage')!='global' or global_request.get('splitEvidence',{}).get('cts')!=c['replay']:raise ValueError('fill replay differs from authenticated route lineage')
 manifest=json.loads(checked(c['manifest']).read_text());report=json.loads(checked(c['supportReport']).read_text());support.recheck(report);support.selected_support_audit(manifest,report)
 cells={x['cell'] for x in report['roles']['filler']}
 if manifest['branch']!=branch or not cells or cells!=set(c['fillerLefs']):raise ValueError('selected filler mismatch')
 selected=manifest['closureAudit']['customLefFiles']
 for r in c['fillerLefs'].values():
  checked(r)
  if r not in selected:raise ValueError('filler LEF outside selected closure')
 root=Path(work);tool=checked(c['openroad'])
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute output required')
 root.mkdir(parents=True)
 bindings=closure.closure([HERE/'physical_fill_runner_v5.py',HERE/'physical_fill_native_v5.py'])
 for p in [SUP,tool,checked(config_ref),checked(candidate),checked(c['manifest']),checked(c['supportReport'])]+[checked(r) for r in list(c['fillerLefs'].values())+c.get('extraBindings',[])]:bindings[str(p.resolve())]=sha(p)
 q={'schema':'acg.physical-fill-request.v1','branch':branch,'eligibleForFlow':False,'eligibleForPpa':False,'timeoutSeconds':c['timeoutSeconds'],'openroad':str(tool),'inputOdb':candidate,'output':str(root/'native'),'detailEvidence':c['detailEvidence'],'replay':c['replay'],'manifest':c['manifest'],'supportReport':c['supportReport'],'fillerLefs':c['fillerLefs'],'bindings':dict(sorted(bindings.items()))}
 runner.check(q)
 request=root/'request.json';request.write_text(json.dumps(q,sort_keys=True,indent=2)+'\n')
 return {'schema':'acg.physical-fill-prepared.v1','request':ref(request),'config':config_ref,'checkpoint':candidate,'eligibleForFlow':False,'eligibleForPpa':False}
def main():
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--work',required=True);a=p.parse_args();print(json.dumps(prepare(ref(a.config),a.work),sort_keys=True))
if __name__=='__main__':main()
