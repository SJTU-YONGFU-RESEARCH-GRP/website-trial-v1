"""Create a fresh source-bound PDN request; never invokes native tools."""
import argparse,hashlib,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
SUPERVISOR=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')
MODULES=['pdn_landing_planner_v1.py','pdn_landing_audit_v1.py','pdn_landing_pg_graph_v2.py',
 'pdn_landing_typed_pg_v2.py','pdn_landing_odb_v1.py','pdn_landing_readback_v5.py','pdn_landing_stage_policy_v4.py',
 'pdn_landing_generation_stage_v2.py','pdn_landing_generation_runner_v3.py','pdn_landing_generation_contract_v1.py','pdn_landing_obstructions_v2.py','common_site_pdn.py','checked_tcl_eval_v1.py']
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def prepare(placed,technology,source_manifest,openroad,output,request_path,max_candidates,timeout_seconds=1200):
 paths=[Path(p) for p in (placed,technology,source_manifest,openroad,output,request_path)]
 if any(not p.is_absolute() for p in paths): raise ValueError('absolute paths required')
 placed,technology,source_manifest,openroad,output,request_path=paths
 if output.exists() or request_path.exists(): raise FileExistsError('fresh output and request required')
 manifest=json.loads(source_manifest.read_text())
 refs=manifest.get('bindings')
 if not isinstance(refs,dict) or not refs: raise ValueError('source manifest requires bindings')
 for p,h in refs.items():
  if not Path(p).is_absolute() or sha(p)!=h: raise ValueError('source binding changed: '+p)
 if str(placed) not in refs or str(technology) not in refs: raise ValueError('placed ODB and technology must be source-bound')
 if type(timeout_seconds) is not int or timeout_seconds!=1200: raise ValueError('invalid stage timeout')
 if type(max_candidates) is not int or not 0<max_candidates<=250000: raise ValueError('invalid candidate bound')
 dependencies=[HERE/n for n in MODULES]+[SUPERVISOR,openroad,Path(__file__).resolve(),source_manifest]
 bindings=dict(refs)
 for p in dependencies: bindings[str(p)]=sha(p)
 req={'schema':'acg.placed-pdn-stage.v1','eligibleForFlow':False,'inputOdb':str(placed),'technologyPath':str(technology),
  'technologyDigest':bindings[str(technology)],'outputDir':str(output),'openroadExecutable':str(openroad),
  'runnerPath':str(HERE/'pdn_landing_generation_runner_v3.py'),'stagePath':str(HERE/'pdn_landing_generation_stage_v2.py'),
  'timeoutSeconds':timeout_seconds,'cleanupSeconds':4,'maxCandidates':max_candidates,'bindings':dict(sorted(bindings.items()))}
 request_path.parent.mkdir(parents=True,exist_ok=True)
 with request_path.open('x') as f: json.dump(req,f,indent=2,sort_keys=True); f.write('\n')
 return sha(request_path)
def main():
 ap=argparse.ArgumentParser(description=__doc__)
 for name in ('placed','technology','source-manifest','openroad','output','request-path'):ap.add_argument('--'+name,required=True)
 ap.add_argument('--max-candidates',type=int,default=250000); a=ap.parse_args()
 print(prepare(a.placed,a.technology,a.source_manifest,a.openroad,a.output,a.request_path,a.max_candidates))
if __name__=='__main__':main()
