"""Read-only continuation of the exact retained PDN stage readback; diagnostic only."""
import os,sys,json,time
sys.path.insert(0,'/home/duhaochen/website-trial-v1/scripts/acg_cellgen')
from pathlib import Path
from pdn_landing_generation_stage_v2 import validate,digest
from pdn_landing_generation_contract_v1 import validate_checkpoint
from pdn_landing_odb_v1 import collect
from pdn_landing_readback_v5 import verify
from checked_tcl_eval_v1 import evaluate as tcl

def check(m):
 if m.get('schema')!='acg.pdn-readback-resume.v1' or m.get('eligibleForFlow') is not False: raise ValueError('scope')
 for p,h in m['bindings'].items():
  if not Path(p).is_absolute() or digest(p)!=h: raise ValueError('binding changed: '+p)
 req=json.loads(Path(m['originalRequest']).read_text());validate(req)
 checkpoint=validate_checkpoint(req,digest(m['originalRequest']))
 if m.get('generationResult')!=str(Path(req['outputDir'])/'generation-result.json') or m['generationResult'] not in m['bindings']: raise ValueError('unbound generation result')
 for key,name in (('candidate','candidate.odb'),('striped','striped-checkpoint.odb'),('ledger','ledger.json'),('extensions','stripe-extensions.json'),('candidates','edge-candidates.json'),('rejected','rejected-stripe-extensions.json'),('operands','edge-operands-digest.json')):
  if m[key]!=str(Path(req['outputDir'])/name) or m['bindings'].get(m[key])!=checkpoint['artifacts'][m[key]]: raise ValueError('checkpoint binding mismatch: '+key)
 if m['originalRequest'] not in m['bindings'] or any(m[k] not in m['bindings'] for k in ('candidate','striped','ledger','extensions','candidates','rejected','operands','script','runner','supervisor','openroad')): raise ValueError('missing binding')
 return req

def main(path,expected):
 if digest(path)!=expected: raise ValueError('manifest changed')
 m=json.loads(Path(path).read_text()); req=check(m)
 from openroad import Tech,Design
 import odb
 out=Path(m['output']);out.mkdir(parents=True,exist_ok=False)
 ticks={}; start=time.monotonic()
 def mark(k): ticks[k]=round(time.monotonic()-start,6); (out/'progress.json').write_text(json.dumps(ticks,indent=2)+'\n')
 def load(p):
  t=Tech();d=Design(t);tcl(d,'read_db {'+p+'}');return t,d
 t1,d1=load(m['striped']);mark('striped_loaded');before=collect(d1.getBlock(),{'VDD':'POWER','VSS':'GROUND'},odb);mark('striped_collected')
 t2,d2=load(m['candidate']);mark('candidate_loaded');after=collect(d2.getBlock(),{'VDD':'POWER','VSS':'GROUND'},odb);mark('candidate_collected')
 ledger=json.loads(Path(m['ledger']).read_text()); extensions=json.loads(Path(m['extensions']).read_text()); before['wires'].extend(extensions); mark('ledger_loaded')
 proof=verify(before,ledger,after,['VDD','VSS'],req['bindings'][req['inputOdb']],req['technologyDigest'],10000);mark('verified')
 check(m)
 if digest(path)!=expected: raise ValueError('manifest changed after readback')
 mark('revalidated');(out/'result.json').write_text(json.dumps({'schema':'acg.pdn-readback-resume-result.v1','status':'PASS','eligibleForFlow':False,'manifestSha256':expected,'originalRequest':m['originalRequest'],'proof':proof,'phaseSeconds':ticks,'limitations':['diagnostic only','not DRC/LVS','not IR/reliability']},indent=2)+'\n')
if __name__=='__main__':main(os.environ['ACG_PDN_RESUME'],os.environ['ACG_PDN_RESUME_SHA256'])
