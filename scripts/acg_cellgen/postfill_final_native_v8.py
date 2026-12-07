"""Fresh-ODB post-fill geometry checker. Diagnostic; never grants flow admission."""
import json, os, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from paired_split_pdn_handoff_v1 import checked,sha
from postfill_final_audit_v10 import audit_block
from checked_tcl_eval_v1 import evaluate as tcl
import physical_fill_provenance_v5 as fill_proof
import postfill_master_lineage_v5 as master_lineage

def validate_fill_identity(proof, final_odb, manifest):
 if proof['candidate']!=final_odb or set(manifest['finalAllowedMasters'])!=set(proof['allowedMasters']):raise ValueError('final ODB/master lineage mismatch')

REFS=('finalOdb','mergeRequest','mergeResult','mergeInvocation','mergeProcess','manifest','supportReport')
def run(path,expected):
 if not Path(path).is_absolute() or sha(path)!=expected:raise ValueError('request identity mismatch')
 q=json.loads(Path(path).read_text())
 if q.get('schema')!='acg.postfill-final-native-request.v2' or q.get('eligibleForFlow') is not False:raise ValueError('invalid request')
 for p,h in q['bindings'].items():
  if not Path(p).is_absolute() or sha(p)!=h:raise ValueError('binding changed '+p)
 if q['bindings'].get(str(Path(__file__).resolve()))!=sha(__file__):raise ValueError('unbound producer')
 for r in q['fillEvidence'].values():
  checked(r)
  if q['bindings'].get(r['path'])!=r['sha256']:raise ValueError('unbound fill evidence')
 for k in REFS:
  r=q[k];checked(r)
  if q['bindings'].get(r['path'])!=r['sha256']:raise ValueError('unbound '+k)
 output=Path(q['output'])
 if not output.is_absolute() or output.exists():raise ValueError('fresh output required')
 from openroad import Tech,Design
 import odb
 tech=Tech();design=Design(tech);tcl(design,'read_db {'+q['finalOdb']['path']+'}')
 manifest=json.loads(checked(q['manifest']).read_text());proof=fill_proof.verify(**q['fillEvidence'])
 validate_fill_identity(proof,q['finalOdb'],manifest)
 support=json.loads(checked(q['supportReport']).read_text())
 fill_request=json.loads(checked(q['fillEvidence']['request']).read_text())
 base=master_lineage.derive(fill_request['replay']['plan'],fill_request['replay']['receipt'],fill_request['branch'])
 selected=json.loads(checked(fill_request['replay']['plan']).read_text())['branches'][fill_request['branch']]['allowedMasters']
 physical=sorted(set(base['allowedMasters'])-set(selected))
 result=audit_block(design.getBlock(),odb,q['finalOdb'],q['mergeRequest'],q['mergeResult'],q['mergeInvocation'],q['mergeProcess'],manifest,support,physical)
 for p,h in q['bindings'].items():
  if sha(p)!=h:raise ValueError('post-binding changed '+p)
 if sha(path)!=expected:raise ValueError('request changed')
 output.mkdir(mode=0o700)
 (output/'result.json').write_text(json.dumps({'schema':'acg.postfill-final-native-result.v2','status':'PASS','requestSha256':expected,'proof':result,'eligibleForFlow':False,'eligibleForPpa':False},sort_keys=True,indent=2)+'\n')
if __name__=='__main__':run(os.environ['ACG_POSTFILL_FINAL_REQUEST'],os.environ['ACG_POSTFILL_FINAL_SHA256'])
