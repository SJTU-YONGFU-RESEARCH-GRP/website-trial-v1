"""Authenticate actual post-route filler execution and master-role lineage."""
import json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha
import physical_fill_runner_v5 as runner
import physical_route_runner_v5 as route
import postfill_master_lineage_v5 as lineage
import support_role_integration_v1 as support

def load(r):return json.loads(checked(r).read_text())
def verify(request,execution,invocation,result,lease):
 q=load(request);x=load(execution);i=load(invocation);r=load(result);a=load(lease);runner.check(q)
 prev=route.verify(**q['detailEvidence'])
 if prev['stage']!='detail' or prev['branch']!=q['branch'] or prev['candidate']!=q['inputOdb']:raise ValueError('fill route lineage differs')
 detail=load(q['detailEvidence']['request_ref']);global_request=load(detail['previousRequest'])
 if detail.get('stage')!='detail' or global_request.get('stage')!='global' or global_request.get('splitEvidence',{}).get('cts')!=q['replay']:raise ValueError('fill replay differs from route lineage')
 base=lineage.derive(q['replay']['plan'],q['replay']['receipt'],q['branch'])
 manifest=load(q['manifest']);report=load(q['supportReport']);support.recheck(report);support.selected_support_audit(manifest,report)
 fillers=sorted({x['cell'] for x in report['roles']['filler']})
 if manifest['branch']!=q['branch'] or not fillers or set(q['fillerLefs'])!=set(fillers):raise ValueError('filler catalog mismatch')
 selected=manifest['closureAudit']['customLefFiles']
 for lef in q['fillerLefs'].values():
  if lef not in selected:raise ValueError('filler LEF outside selected closure')
 out=Path(execution['path']).parent;p=x.get('process',{})
 expected=[q['openroad'],'-no_init','-exit','-threads','1','-python',str(Path(__file__).with_name('physical_fill_native_v5.py').resolve())]
 if (Path(invocation['path'])!=out/'invocation.json' or Path(execution['path'])!=out/'result.json' or Path(result['path'])!=Path(q['output'])/'result.json' or i.get('request')!=request or i.get('lease')!=lease or i.get('argv')!=expected or x.get('schema')!='acg.physical-fill-execution.v1' or x.get('status')!='PASS' or x.get('revalidationErrors')!=[] or x.get('eligibleForFlow') is not False or json.loads((out/'process.json').read_text())!=p or p.get('status')!='COMPLETED' or p.get('exitCode')!=0 or p.get('groupAbsent') is not True):raise ValueError('fill process not authenticated')
 runner.allocation(a,request,q,str(out),i.get('affinity',[]))
 candidate=r.get('candidate');checked(candidate)
 if (r.get('schema')!='acg.physical-fill-result.v1' or r.get('status')!='PASS' or r.get('branch')!=q['branch'] or r.get('input')!=q['inputOdb'] or candidate['path']!=str(Path(q['output'])/'filled.odb') or r.get('fillerMasters')!=fillers or r.get('readback',{}).get('status')!='ACTUAL_GAPS_FILLED' or r.get('eligibleForFlow') is not False):raise ValueError('fill result mismatch')
 return {'schema':'acg.physical-fill-authenticated.v1','candidate':candidate,'allowedMasters':sorted(set(base['allowedMasters'])|set(fillers)),'fillerMasters':fillers,'eligibleForFlow':False,'eligibleForPpa':False}
