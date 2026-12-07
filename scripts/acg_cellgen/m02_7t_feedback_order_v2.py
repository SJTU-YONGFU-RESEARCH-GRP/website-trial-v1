#!/usr/bin/env python3
"""One explicit master-feedback orientation repair; no order/config search."""
import argparse,json
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
from m02_7t_route_capacity_v1 import cuts

def main():
 q=argparse.ArgumentParser(description=__doc__)
 for n in ('plan','order','cards','output'):q.add_argument('--'+n,required=True)
 v=q.parse_args();paths={n:Path(getattr(v,n)).resolve() for n in ('plan','order','cards','output')}
 out=paths['output']
 if out.exists():raise ValueError('new output required')
 p=json.loads(paths['plan'].read_text());base=json.loads(paths['order'].read_text());meta=json.loads((paths['cards']/'report.json').read_text())
 if p['kind'] not in ('dff-reset','dff-set'):raise ValueError('supported frozen DFF topology required')
 order=list(base['order']);by={r['instance']:r for r in p['instances']}
 if len(order)!=21 or set(order)!=set(by):raise ValueError('topology changed')
 i=order.index('m_qb')
 if order[i+1]!='m_q' or by['m_q']['ports']['Y']!='QM' or by['m_qb']['ports']['B']!='QM':raise ValueError('unsupported feedback orientation')
 order[i:i+2]=['m_q','m_qb'];gate_cuts=cuts(order,p['nets']);fine={};qm=[]
 for idx,name in enumerate(order):
  inst=by[name]
  for pin,net in inst['ports'].items():
   if pin in ('VDD','VSS'):continue
   dx,dy=meta['cards'][inst['kind']]['ports'][pin]['m3LandingCenterUm'];x=4600+idx*15640+round(dx*1000);fine.setdefault(net,[]).append(x)
   if net=='QM':qm.append({'instance':name,'pin':pin,'xNm':x,'driver':pin=='Y'})
 xs=sorted({x for ps in fine.values() for x in ps});fine_cuts=[{'xRangeNm':[lo,hi],'cutwidth':sum(min(ps)<=lo and max(ps)>=hi for ps in fine.values())} for lo,hi in zip(xs,xs[1:])]
 peak=max(r['cutwidth'] for r in gate_cuts);fine_peak=max(r['cutwidth'] for r in fine_cuts);driver=next(r['xNm'] for r in qm if r['driver']);forward=all(r['xNm']>driver for r in qm if not r['driver'])
 if peak!=base['minimumPeakCutwidth'] or fine_peak>peak or not forward:raise ValueError('repair must retain optimal cut bound and eliminate leftward QM fanout')
 refs={str(x):a.sha(x) for x in (Path(__file__).resolve(),a.HERE/'m02_7t_route_capacity_v1.py',paths['plan'],paths['order'],paths['cards']/'report.json')};a.check_refs(refs)
 a.put(out,{'schemaVersion':'acg.m02.7t-feedback-order.v2','status':'STATIC_BOUND_ONLY','kind':p['kind'],'boundPolicy':'At most five across gate and actual pin cuts; optimality only established for original reset topology','order':order,'inputs':refs,'changedPairs':[['m_qb','m_q']],'masterQmFanoutAllRightward':forward,'qmTerminals':qm,'gateCutwidth':peak,'pinCoordinateCutwidth':fine_peak,'cuts':gate_cuts,'pinCuts':fine_cuts,'nativeRoutingAllowed':False,'physicalPV':'NOT_CHECKED'});print('PASS bounded gate/pin cutwidth',peak,fine_peak,'QM fanout rightward')
if __name__=='__main__':main()
