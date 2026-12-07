"""Capture exact candidate PG graph input for separate offline diagnosis."""
import os,json,time
from pathlib import Path
from pdn_landing_resume_v2 import check
from pdn_landing_stage_v6 import digest
from pdn_landing_odb_v1 import collect
from common_site_pdn import tcl

def main(path,expected):
 if digest(path)!=expected:raise ValueError('manifest changed')
 m=json.loads(Path(path).read_text());check(m)
 from openroad import Tech,Design
 import odb
 o=Path(m['output']);o.mkdir(parents=True,exist_ok=False);start=time.monotonic()
 tech=Tech();design=Design(tech);tcl(design,'read_db {'+m['candidate']+'}')
 x=collect(design.getBlock(),{'VDD':'POWER','VSS':'GROUND'},odb)
 raw={'schema':'acg.pdn-graph-input.v1','candidateSha256':m['bindings'][m['candidate']],'wires':x['wires'],'seeds':x['seeds'],'masterItems':x['masterItems'],'placements':x['placements']}
 (o/'graph-input.json').write_text(json.dumps(raw,separators=(',',':'))+'\n')
 check(m)
 if digest(path)!=expected:raise ValueError('manifest changed')
 (o/'result.json').write_text(json.dumps({'status':'PASS','elapsedSeconds':time.monotonic()-start,'graphInputSha256':digest(o/'graph-input.json'),'eligibleForFlow':False},indent=2)+'\n')
if __name__=='__main__':main(os.environ['ACG_PDN_RESUME'],os.environ['ACG_PDN_RESUME_SHA256'])
