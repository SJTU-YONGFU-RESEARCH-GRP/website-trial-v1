"""Authenticate actual post-route filler execution and master-role lineage."""
import json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha
import physical_fill_runner_v6 as runner
import physical_route_runner_v6 as route
import postfill_master_lineage_v5 as lineage
import physical_filler_policy_v1 as support

def load(r):return json.loads(checked(r).read_text())
def verify(request,execution,invocation,result,lease):
 q=load(request);x=load(execution);i=load(invocation);r=load(result);a=load(lease);runner.check(q)
 prev=route.verify(**q['detailEvidence'])
 if prev['stage']!='detail' or prev['branch']!=q['branch'] or prev['candidate']!=q['inputOdb']:raise ValueError('fill route lineage differs')
 detail=load(q['detailEvidence']['request_ref']);global_request=load(detail['previousRequest'])
 if detail.get('stage')!='detail' or global_request.get('stage')!='global' or global_request.get('splitEvidence',{}).get('cts')!=q['replay']:raise ValueError('fill replay differs from route lineage')
 base=lineage.derive(q['replay']['plan'],q['replay']['receipt'],q['branch'])
 policy=support.verify(q['fillerPolicy'])
 if policy['plan']!=q['replay']['plan']:raise ValueError('filler policy replay differs')
 selected=policy['branches'][q['branch']];fillers=sorted(selected)
 if not fillers or q['fillerLefs']!={n:x['lef'] for n,x in selected.items()}:raise ValueError('filler selection mismatch')
 out=Path(execution['path']).parent;p=x.get('process',{})
 expected=[q['openroad'],'-no_init','-exit','-threads','1','-python',str(Path(__file__).with_name('physical_fill_native_v6.py').resolve())]
 if (Path(invocation['path'])!=out/'invocation.json' or Path(execution['path'])!=out/'result.json' or Path(result['path'])!=Path(q['output'])/'result.json' or i.get('request')!=request or i.get('lease')!=lease or i.get('argv')!=expected or x.get('schema')!='acg.physical-fill-execution.v1' or x.get('status')!='PASS' or x.get('revalidationErrors')!=[] or x.get('eligibleForFlow') is not False or json.loads((out/'process.json').read_text())!=p or p.get('status')!='COMPLETED' or p.get('exitCode')!=0 or p.get('groupAbsent') is not True):raise ValueError('fill process not authenticated')
 runner.allocation(a,request,q,str(out),i.get('affinity',[]))
 candidate=r.get('candidate');checked(candidate)
 if (r.get('schema')!='acg.physical-fill-result.v1' or r.get('status')!='PASS' or r.get('branch')!=q['branch'] or r.get('input')!=q['inputOdb'] or candidate['path']!=str(Path(q['output'])/'filled.odb') or r.get('fillerMasters')!=fillers or r.get('readback',{}).get('status')!='ACTUAL_GAPS_FILLED' or r.get('eligibleForFlow') is not False):raise ValueError('fill result mismatch')
 return {'schema':'acg.physical-fill-authenticated.v1','candidate':candidate,'allowedMasters':sorted(set(base['allowedMasters'])|set(fillers)),'fillerMasters':fillers,'eligibleForFlow':False,'eligibleForPpa':False}
