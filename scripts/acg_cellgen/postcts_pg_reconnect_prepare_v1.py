"""Freeze an exact CTS7 reconnect diagnostic request without launching native."""
import json
from pathlib import Path
from paired_split_pdn_handoff_v1 import checked,sha,validate_lineage
HERE=Path(__file__).resolve().parent
SUP=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')
NAMES=('postcts_pg_reconnect_v1.py','postcts_pg_reconnect_prepare_v1.py','postcts_pg_reconnect_runner_v1.py','paired_split_pdn_handoff_v1.py','common_site_pdn.py')
def prepare(cts,branch,openroad,output,request):
 cts_path=checked(cts);h=json.loads(cts_path.read_text());origin=h['branches'][branch]['checkpoint'];validate_lineage(cts,branch,origin)
 openroad,output,request=map(Path,(openroad,output,request))
 if any(not p.is_absolute() for p in (openroad,output,request)) or output.exists() or request.exists():raise ValueError('fresh absolute paths required')
 paths=[Path(origin['path']),cts_path,openroad,SUP]+[HERE/n for n in NAMES]
 q={'schema':'acg.postcts-pg-reconnect-request.v1','eligibleForFlow':False,'ctsHandoff':cts,'branch':branch,'inputOdb':origin['path'],'outputDir':str(output),'openroad':str(openroad),'timeoutSeconds':240,'cleanupSeconds':4,'bindings':{str(p):sha(p) for p in paths}}
 request.parent.mkdir(parents=True,exist_ok=True)
 with request.open('x') as f:json.dump(q,f,indent=2,sort_keys=True);f.write('\n')
 return sha(request)
