#!/usr/bin/env python3
"""M02 7T DFF: stage-local input ingress, M2-M4 through routing.
Preserves v1 cards/device geometry/logic/placement/row bounds. A new work is mandatory.
"""
import argparse,fcntl,json,os,re,signal
from pathlib import Path
import m02_7t_sequential_assembly_v1 as s
a=s.a

def prepare(w,kind):
 s.prepare(w,kind);p=json.loads((w/'plan.json').read_text());old=json.loads((w/'prepared.json').read_text())
 original={name:a.sha(w/name) for name in ('plan.json','reference.sp','cell.def','route.tcl','preflight.tcl')}
 if kind not in ('dff-reset','dff-set'):raise ValueError('DFF only')
 # Native M2 grid offset 230nm/pitch460nm. Put input rectangles within preceding 1350nm gaps.
 targets={'D':'m_sb0',('RN' if kind=='dff-reset' else 'SN'):('m_sbf' if kind=='dff-reset' else 'm_rbf')}
 positions={};instances={i['instance']:i for i in p['instances']}
 text=(w/'cell.def').read_text()
 for net,target in targets.items():
  i=instances[target];ix=p['instances'].index(i);previous=p['instances'][ix-1];left=previous['originNm'][0]+previous['widthNm'];right=i['originNm'][0]
  x=230+460*round((right-690-230)/460)
  if not left+130<x<right-130:raise ValueError('input pin not confined to stage gap')
  if net not in i['ports'].values():raise ValueError('target is not a receiver')
  pat=r'(- '+re.escape(net)+r' \+ NET '+re.escape(net)+r' .*?\+ FIXED \( )\d+( 4830 \) N ;)'
  text,count=re.subn(pat,lambda m:m.group(1)+str(x)+m.group(2),text)
  if count!=1:raise ValueError('external pin replacement count')
  positions[net]={'xNm':x,'yNm':4830,'firstStage':target,'precedingGapNm':[left,right]}
 (w/'cell.def').write_text(text)
 for name in ('route.tcl','preflight.tcl'):
  text=(w/name).read_text();old_layers='set_routing_layers -signal met1-met4'
  if text.count(old_layers)!=1:raise ValueError('routing policy source mismatch')
  (w/name).write_text(text.replace(old_layers,'set_routing_layers -signal met2-met4'))
 p['routingRepair']={'schemaVersion':'acg.m02.7t-dff.routing-repair.v2','reason':'Observed external D/RN/SN M1 through-routes cross clock-stage VSS contacts and signal wires. Use real M2 terminals and local stage ingress.','signalRoutingLayers':['met2','met3','met4'],'externalStageIngress':positions,'unchanged':['primitiveGds','primitiveLef','gateTopology','gatePlacement','7tRowBounds','supplyRailGeometry'],'basePreparedInputSha256':original,'noSearch':True}
 a.put(w/'plan.json',p)
 for name in ('plan.json','reference.sp','cell.def','route.tcl','preflight.tcl'):old['refs'][str(w/name)]=a.sha(w/name)
 old['refs'][str(Path(__file__).resolve())]=a.sha(Path(__file__).resolve());old['routingRepair']=p['routingRepair'];a.put(w/'prepared.json',old);s.checked(w)
 if a.sha(w/'reference.sp')!=original['reference.sp']:raise ValueError('logic changed')
 return p

def main():
 q=argparse.ArgumentParser(description=__doc__);q.add_argument('stage',choices=('prepare','preflight','route','merge'));q.add_argument('--cell',required=True,choices=('dff-reset','dff-set'));q.add_argument('--work',required=True);q.add_argument('--cpu',type=int,default=41);v=q.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside affinity')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);w=Path(v.work).resolve()
  if v.stage=='prepare':prepare(w,v.cell)
  else:
   s.checked(w);p=json.loads((w/'plan.json').read_text())
   if p['kind']!=v.cell or p.get('routingRepair',{}).get('schemaVersion')!='acg.m02.7t-dff.routing-repair.v2':raise ValueError('wrong prepared request')
   if v.stage=='merge':s.merge(w)
   else:a.run(w,v.stage,[str(a.OR),'-no_init','-exit',str(w/(v.stage+'.tcl'))],60 if v.stage=='preflight' else 180,16)
   s.checked(w)
if __name__=='__main__':main()
