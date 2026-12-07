"""Bind a completed generation checkpoint for independently scheduled readback."""
import argparse,json
from pathlib import Path
from pdn_landing_generation_stage_v1 import digest,validate
from pdn_landing_generation_contract_v1 import validate_checkpoint
HERE=Path(__file__).resolve().parent
SUP=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')
def prepare(request,output,manifest):
 request,output,manifest=map(Path,(request,output,manifest))
 if any(not p.is_absolute() for p in (request,output,manifest)):raise ValueError('absolute paths required')
 if output.exists() or manifest.exists():raise FileExistsError('fresh output and manifest required')
 req=json.loads(request.read_text());validate(req); result=validate_checkpoint(req,digest(request))
 source=Path(req['outputDir']); files={'candidate':'candidate.odb','striped':'striped-checkpoint.odb','ledger':'ledger.json','extensions':'stripe-extensions.json','candidates':'edge-candidates.json','rejected':'rejected-stripe-extensions.json','operands':'edge-operands-digest.json'}
 paths={k:str(source/v) for k,v in files.items()}
 paths.update(originalRequest=str(request),generationResult=str(source/'generation-result.json'),script=str(HERE/'pdn_landing_split_readback_v3.py'),runner=str(HERE/'pdn_landing_split_readback_runner_v4.py'),supervisor=str(SUP),openroad=req['openroadExecutable'])
 bindings=dict(req['bindings']);bindings.update(result['artifacts'])
 for v in paths.values():bindings[v]=digest(v)
 for name in ('pdn_landing_readback_v6.py','pdn_landing_typed_pg_v3.py'):
  v=str(HERE/name);bindings[v]=digest(v)
 bindings[str(Path(__file__).resolve())]=digest(__file__)
 m={'schema':'acg.pdn-readback-resume.v1','eligibleForFlow':False,'output':str(output),'bindings':dict(sorted(bindings.items())),**paths}
 manifest.parent.mkdir(parents=True,exist_ok=True)
 with manifest.open('x') as f:json.dump(m,f,indent=2,sort_keys=True);f.write('\n')
 return digest(manifest)
if __name__=='__main__':
 a=argparse.ArgumentParser()
 for n in ('request','output','manifest'):a.add_argument('--'+n,required=True)
 x=a.parse_args();print(prepare(x.request,x.output,x.manifest))
