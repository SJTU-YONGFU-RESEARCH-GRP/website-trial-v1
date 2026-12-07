#!/usr/bin/env python3
"""Four actual 7T latch timing arcs at TT/1.8V/25C, not complete characterization."""
import argparse,fcntl,json,os,re,signal,time
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
import m02_7t_latch_measure_v1 as functional
import m02_7t_latch_physical_v1 as physical

def pwl(initial,events):
 parts=['0',str(initial*1.8)]
 for t,v in events:parts += [f'{t:.12g}',str((1-v)*1.8),f'{t+100e-12:.12g}',str(v*1.8)]
 return 'PWL('+' '.join(parts)+')'

def deck(cfg,pex,arc,step,trace):
 role,direction=arc.split('_');bit=int(direction=='rise');start=1-bit
 dw=pwl(start,[(20e-9,bit)]) if role=='D' else pwl(start,[(15e-9,bit)])
 gw='0' if role=='D' else pwl(0,[(10e-9,1),(20e-9,0)])
 trigger='D' if role=='D' else 'GATE_N';edge=('RISE' if bit else 'FALL') if role=='D' else 'FALL'
 target='RISE' if bit else 'FALL';v1,v2=(.36,1.44) if bit else (1.44,.36)
 return '* actual 7T RC timing arc '+arc+'\n.include "'+cfg['models']['entry']['path']+'"\n.include "'+str(pex)+'"\n.temp 25\nVDD VDD 0 1.8\nVSS VSS 0 0\nVD D 0 '+dw+'\nVG GATE_N 0 '+gw+'\nXdut VSS D GATE_N Q VDD '+a.CELL+'\nCload Q 0 10f\n.control\nset numdgt=17\nset wr_singlescale\nset wr_vecnames\nset\ntran '+str(step)+' 40n\nmeas tran delay TRIG v('+trigger+') VAL=.9 '+edge+'=1 TD=19n TARG v(Q) VAL=.9 '+target+'=1 TD=19n\nmeas tran slew TRIG v(Q) VAL='+str(v1)+' '+target+'=1 TD=19n TARG v(Q) VAL='+str(v2)+' '+target+'=1 TD=19n\nwrdata '+str(trace)+' v(Q) v(D) v(GATE_N) i(VDD)\nquit\n.endc\n.end\n'

def measure(w):
 f=json.loads((w/'functional-v2/receipt.json').read_text())
 if f['status']!='PASS' or f['gdsSha256']!=physical.GDS_SHA:raise ValueError('RC functional prerequisite')
 d=w/'timing';cfg,sim,pex,refs=functional.common(w,d);refs[str(Path(__file__))]=a.sha(Path(__file__))
 results={};status='TOOL_ERROR';error=None;started=time.monotonic()
 try:
  for arc in ('D_rise','D_fall','G_rise','G_fall'):
   cases=[]
   for label,step in [('coarse',5e-12),('fine',2.5e-12)]:
    if time.monotonic()-started>480:raise RuntimeError('480s total budget exhausted')
    sub=d/(arc+'-'+label);sub.mkdir();trace=sub/'waveform.dat';bench=sub/'bench.cir';bench.write_text(deck(cfg,pex,arc,step,trace))
    a.run(sub,'ngspice',[str(sim),'-b',str(bench)],90,8)
    log=(sub/'ngspice.log').read_text();values={}
    if not re.search(r'(?m)^\s*num_threads\s+1\s*$',log):raise ValueError('one-thread startup not observed')
    for key in ('delay','slew'):
     match=re.findall(r'(?mi)^'+key+r'\s*=\s*([0-9.eE+-]+)',log)
     if len(match)!=1 or float(match[0])<=0:raise ValueError('missing/nonpositive '+arc+' '+key)
     values[key+'Seconds']=float(match[0])
    rows=functional.waveform(trace);b=int(arc.endswith('rise'));before=min(rows,key=lambda r:abs(r[0]-19e-9));after=min(rows,key=lambda r:abs(r[0]-38e-9))
    logic=lambda v,bit:v>=1.26 if bit else v<=.54
    if not logic(before[1],1-b) or not logic(after[1],b):raise ValueError('pre/post Q state invalid for '+arc)
    cases.append({**values,'stepSeconds':step,'beforeQ':before[1],'afterQ':after[1],'deck':a.ref(bench),'trace':a.ref(trace),'log':a.ref(sub/'ngspice.log')})
   convergence={k:abs(cases[0][k]-cases[1][k])/max(abs(cases[0][k]),abs(cases[1][k])) for k in ('delaySeconds','slewSeconds')}
   results[arc]={'cases':cases,'relativeDifference':convergence,'pass':all(v<=.05 for v in convergence.values())}
   a.put(d/'progress.json',results)
  status='PASS' if all(v['pass'] for v in results.values()) else 'FAIL'
 except Exception as e:error=str(e)
 a.check_refs(refs);physical.prerequisite(w)
 a.put(d/'receipt.json',{'schemaVersion':'acg.m02.7t-latch.timing.v1','status':status,'error':error,'gdsSha256':physical.GDS_SHA,'inputs':refs,
 'arcs':results,'elapsedSeconds':time.monotonic()-started,'pvt':{'corner':'tt','voltageV':1.8,'temperatureC':25},
 'inputRampSeconds':100e-12,'loadFarads':1e-14,'convergenceLimit':.05,'eligibleForFlow':False,
 'scope':'Four actual RC positive-delay arcs with native 50% delay/20-80% slew measurements and coarse/fine convergence. No setup/hold/pulse/capacitance/energy/Liberty coverage claim.'})
 if status!='PASS':raise RuntimeError(status+': '+str(error))

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--work',required=True);p.add_argument('--cpu',type=int,default=41);v=p.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside allowed affinity')
 os.sched_setaffinity(0,{v.cpu})
 for s in (signal.SIGINT,signal.SIGTERM):signal.signal(s,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);measure(Path(v.work).resolve())
if __name__=='__main__':main()
