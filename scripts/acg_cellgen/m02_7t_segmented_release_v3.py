#!/usr/bin/env python3
"""Release one fixed static reset/set route into actual GDS and optional independent PV."""
import argparse,fcntl,json,os,signal
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
import m02_7t_sequential_assembly_v1 as s

def main():
 q=argparse.ArgumentParser(description=__doc__);q.add_argument('--static',required=True);q.add_argument('--cell',choices=('dff-reset','dff-set'),required=True);q.add_argument('--work',required=True);q.add_argument('--cpu',type=int,default=41);q.add_argument('--pv',action='store_true');v=q.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside affinity')
 os.sched_setaffinity(0,{v.cpu});src=Path(v.static).resolve();w=Path(v.work).resolve()
 if w.exists():raise ValueError('new work required')
 req=json.loads((src/'request.json').read_text());report=json.loads((src/'static/report.json').read_text());original=json.loads(Path(req['plan']).read_text())
 if original['kind']!=v.cell or report['status']!='STATIC_CHANNELS_FOUND_NOT_QUALIFIED' or report['finalConflicts'] or report['minAreaFailures']:raise ValueError('matching frozen DFF zero-conflict static gate required')
 a.check_refs(report['inputs']);a.check_refs(json.loads((src/'inputs.json').read_text())['refs']);s.checked(Path(req['plan']).parent)
 cell,ports,gates,logical=s.definition(v.cell);top='research_7t_'+v.cell.replace('-','_')+'_segmented_v3';by={i['instance']:i for i in original['instances']}
 if any(by[name]['kind']!=kind or by[name]['ports']!=pins for name,kind,pins in gates):raise ValueError('logical topology changed')
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as f:
  fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);w.mkdir();(w/'reference.sp').write_text(s.flat(top,ports,gates));assert sum(x.startswith('X') for x in (w/'reference.sp').read_text().splitlines())==70
  script=a.HERE/'m02_7t_segmented_merge_v3.py';refs={str(p):a.sha(p) for p in (Path(__file__).resolve(),script,src/'request.json',src/'static/report.json',src/'static/static-partial.gds',w/'reference.sp',Path(req['plan']),a.INV_SP,a.NAND_SP)};refs.update(logical)
  cfg={'work':str(w),'report':str(src/'static/report.json'),'staticGds':str(src/'static/static-partial.gds'),'cards':req['cards'],'topcell':top,'kind':v.cell,'control':'RN' if v.cell=='dff-reset' else 'SN','inputs':refs};a.put(w/'merge-request.json',cfg)
  a.run(w,'merge',['/usr/bin/klayout','-b','-r',str(script),'-rd','request='+str(w/'merge-request.json')],60,4);a.check_refs(refs)
  if v.pv:
   import m02_7t_segmented_pv_v2 as pv
   pv.run(w,v.cpu)
  else:print('ASSEMBLED_NOT_PV')
if __name__=='__main__':main()
