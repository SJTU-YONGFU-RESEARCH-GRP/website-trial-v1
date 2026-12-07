"""Read-only retained striped ODB: explain first M1/mcon ownership conflicts."""
from openroad import Tech,Design
import odb,json,hashlib
from pathlib import Path
from pdn_landing_odb_v1 import collect
from pdn_landing_planner_v1 import SpatialIndex,box
p=Path('/home/duhaochen/dtco-m2-inputs/ibex-placed-pdn-stage-v1/reference-execution-v5/striped-checkpoint.odb')
t=Tech();d=Design(t);d.readDb(str(p));b=d.getBlock();data=collect(b,{'VDD':'POWER','VSS':'GROUND'},odb)
index=SpatialIndex(10000)
for o in data['masterItems']:
 if o['layer']=='mcon': index.add(o)
for o in data['btermItems']:
 if o['layer']=='mcon': index.add(o)
instmasters={i.getName():i.getMaster().getName() for i in b.getInsts()}
found=[]
for w in data['wires']:
 if w['layer']!='met1' or w['net'] not in ('VDD','VSS'):continue
 a=box(w['box'])
 for o in index.query('mcon',a,0):
  c=box(o['box']); overlap=[max(a[0],c[0]),max(a[1],c[1]),min(a[2],c[2]),min(a[3],c[3])]
  if o.get('net')!=w['net'] and overlap[0]<overlap[2] and overlap[1]<overlap[3]:
   found.append({'wire':w,'contact':o,'master':instmasters.get(o.get('instance')),'overlap':overlap})
   if len(found)>=20: break
 if len(found)>=20:break
result={'schema':'acg.pdn-mcon-conflict-diagnostic.v1','inputOdb':str(p),'inputOdbSha256':hashlib.sha256(p.read_bytes()).hexdigest(),'firstConflicts':found,'truncatedAt':20,'readonly':True}
assert found,'expected retained conflict was not reproduced'
Path('/home/duhaochen/dtco-m2-inputs/ibex-placed-pdn-stage-v1/mcon-diagnostic-v1/conflicts.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2),flush=True)
