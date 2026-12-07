"""Actual post-route, branch-selected filler application and fresh ODB readback."""
import json,os
from pathlib import Path
from paired_split_pdn_handoff_v2 import checked,sha
import physical_route_runner_v6 as route
import postfill_master_lineage_v5 as master_lineage
import physical_filler_policy_v1 as support
import physical_continuation_fill_v1 as fill
from checked_tcl_eval_v1 import evaluate as tcl

def ref(p):return {'path':str(Path(p).resolve()),'sha256':sha(p)}
def load_missing(database, design, filler, lefs):
 missing={n for n in filler if database.findMaster(n) is None}
 for lef in sorted({lefs[n]['path'] for n in missing}):
  tcl(design,'read_lef {'+lef+'}')
 if any(database.findMaster(n) is None for n in filler):raise ValueError('missing filler master after LEF import')


def run(path,expected):
 req={'path':path,'sha256':expected};q=json.loads(checked(req).read_text())
 if q.get('schema')!='acg.physical-fill-request.v1' or q.get('eligibleForFlow') is not False:raise ValueError('bad fill request')
 for p,h in q['bindings'].items():
  if sha(p)!=h:raise ValueError('changed input '+p)
 result=route.verify(**q['detailEvidence'])
 if result['stage']!='detail' or result['branch']!=q['branch'] or result['candidate']!=q['inputOdb']:raise ValueError('fill input not authenticated detailed route')
 masters=master_lineage.derive(q['replay']['plan'],q['replay']['receipt'],q['branch'])['allowedMasters']
 policy=support.verify(q['fillerPolicy'])
 if policy['plan']!=q['replay']['plan']:raise ValueError('filler policy replay differs')
 selected=policy['branches'][q['branch']];filler=sorted(selected)
 if not filler or q['fillerLefs']!={n:x['lef'] for n,x in selected.items()}:raise ValueError('filler selection mismatch')
 out=Path(q['output']);
 if not out.is_absolute() or out.exists():raise ValueError('fresh fill output required')
 from openroad import Tech,Design
 tech=Tech();design=Design(tech);tcl(design,'read_db {'+q['inputOdb']['path']+'}')
 block=design.getBlock();database=block.getDb()
 load_missing(database,design,filler,q['fillerLefs'])
 catalog=fill.catalog_from_database(database,q['fillerLefs'],{'POWER':'VDD','GROUND':'VSS'},filler,masters)
 actual=fill.apply_fill(block,database,catalog,filler)
 out.mkdir(mode=0o700);candidate=out/'filled.odb';tcl(design,'write_db {'+str(candidate)+'}')
 tech2=Tech();d2=Design(tech2);tcl(d2,'read_db {'+str(candidate)+'}')
 readback=fill.audit_readback(actual['plan']['sourceSnapshot'],fill.snapshot_block(d2.getBlock()),actual['plan'])
 for p,h in q['bindings'].items():
  if sha(p)!=h:raise ValueError('changed input after fill '+p)
 checked(req)
 (out/'result.json').write_text(json.dumps({'schema':'acg.physical-fill-result.v1','status':'PASS','branch':q['branch'],'input':q['inputOdb'],'candidate':ref(candidate),'fillerMasters':filler,'plan':actual['plan'],'readback':readback,'eligibleForFlow':False,'eligibleForPpa':False},sort_keys=True)+'\n')
if __name__=='__main__':run(os.environ['ACG_FILL_REQUEST'],os.environ['ACG_FILL_SHA256'])
