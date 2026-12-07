#!/usr/bin/env python3
"""Bounded static M02 shape routing. Never launches native ACG or signs off a cell."""
import argparse,fcntl,json,os,signal
from pathlib import Path
import m02_7t_latch_assembly_v1 as a

def main():
 q=argparse.ArgumentParser(description=__doc__)
 for n in ('plan','cards','pin-access','order','work'):q.add_argument('--'+n,required=True)
 q.add_argument('--cpu',type=int,default=41);q.add_argument('--mode',choices=('three-track','four-track'),default='four-track');v=q.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside affinity')
 os.sched_setaffinity(0,{v.cpu});w=Path(v.work).resolve()
 if w.exists():raise ValueError('new work required')
 script=a.HERE/('m02_7t_segmented_negotiated_v1.py' if v.mode=='three-track' else 'm02_7t_segmented_negotiated_v2.py')
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as f:
  fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);w.mkdir()
  req={'plan':str(Path(v.plan).resolve()),'cards':str(Path(v.cards).resolve()),'pinAccessReceipt':str(Path(v.pin_access).resolve()),'order':str(Path(v.order).resolve()),'output':str(w/'static')};a.put(w/'request.json',req)
  refs={str(p):a.sha(p) for p in (Path(__file__).resolve(),a.HERE/'m02_7t_latch_assembly_v1.py',script,Path('/usr/bin/klayout'),w/'request.json')};a.put(w/'inputs.json',{'refs':refs,'cpu':v.cpu,'nativeJobsStarted':0,'timeoutSeconds':100,'addressSpaceGiB':4})
  a.run(w,'static',['/usr/bin/klayout','-b','-r',str(script),'-rd','request='+str(w/'request.json')],100,4)
  report=json.loads((w/'static/report.json').read_text());a.check_refs(refs);a.check_refs(report['inputs'])
  a.put(w/'receipt.json',{'schemaVersion':'acg.m02.7t-segmented-check.v1','status':report['status'],'inputs':refs,'report':a.ref(w/'static/report.json'),'nativeJobsStarted':0,'nativeRoutingAllowed':False,'physicalPV':'NOT_CHECKED'})
  print(report['status']);return 0 if report['status']=='STATIC_CHANNELS_FOUND_NOT_QUALIFIED' else 2
if __name__=='__main__':raise SystemExit(main())
