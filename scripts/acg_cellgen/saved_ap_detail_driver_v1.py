"""OpenROAD entrypoint for the saved-AP guard; caller owns lifecycle/lease."""
import json, os, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import saved_ap_detail_guard_v1 as guard
import checked_tcl_eval_v1 as tcl

def main(request_path):
 from openroad import Tech, Design
 import odb
 q=json.loads(Path(request_path).read_text())
 if q.get('schema')!='acg.saved-ap-detail-driver.v1':raise ValueError('bad driver schema')
 for key in ('action','checkpoint'):
  x=q[key]
  if guard.sha(x['path'])!=x['sha256']:raise ValueError('changed '+key)
 for x in q['closure']:
  if guard.sha(x['path'])!=x['sha256']:raise ValueError('changed driver closure')
 out=Path(q['scratch'])
 if not out.is_absolute() or out.exists():raise ValueError('scratch must be fresh and absolute')
 out.mkdir(parents=True)
 tech=Tech();design=Design(tech)
 counts=guard.run(design,Path(q['action']['path']).read_text(),q['checkpoint'],out/'before.odb',out/'after.odb',tcl.evaluate,odb.write_db)
 (out/'gate.json').write_text(json.dumps({'schema':guard.SCHEMA,'checkpoint':q['checkpoint'],'counts':counts,'beforeSha256':guard.sha(out/'before.odb'),'afterSha256':guard.sha(out/'after.odb'),'eligibleForFlow':False},indent=2)+'\n')
if __name__=='__main__':main(sys.argv[1])
