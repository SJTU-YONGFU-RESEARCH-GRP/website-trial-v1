#!/usr/bin/env python3
"""Real M02 7T latch RC functional/timing diagnostic, never library admission."""
import argparse, fcntl, json, os, re, signal
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
import m02_7t_latch_physical_v1 as physical
import functional_sequential as protocol
import sequential_direct as direct
TEMPLATE=Path('/home/duhaochen/dtco-m2-inputs/latch-pex-cut-aware-v1/timing-smoke-run-v2/request.json')

def bind_models(cfg, measured):
 """Select a previously measured, hash-bound threshold closure for this latch."""
 from dff_producer_request import verify, ref
 request=json.loads(measured.read_bytes())
 verify(request)
 variant=request['sourceProvenance']['thresholdVariant']
 nominal=json.loads(Path(variant['sourceRequest']['path']).read_bytes())
 if nominal['models'] != cfg['models']['files'] or nominal['modelEntry'] != cfg['models']['entry']:
  # Model lists may use a different serialization order.
  if nominal['modelEntry'] != cfg['models']['entry'] or sorted((r['path'],r['sha256']) for r in nominal['models']) != sorted((r['path'],r['sha256']) for r in cfg['models']['files']):
   raise ValueError('latch and measured request must share the nominal model family')
 timing=json.loads(Path(request['timingEvidence']['path']).read_bytes())
 manifest=json.loads(Path(variant['platformManifest']['path']).read_bytes())
 if (manifest['scale']!=variant['scale'] or manifest['binCount']!=180 or variant['validatedBinCount']!=180
     or timing['modelFiles']!={r['path']:r['sha256'] for r in request['models']}):
  raise ValueError('model coordinate differs from measured source')
 cfg['models']=dict(cfg['models'], entry=request['modelEntry'], files=request['models'])
 return {measured.resolve():ref(measured)['sha256'],Path(variant['platformManifest']['path']):variant['platformManifest']['sha256']}

def common(w,d,measured=None):
 physical.prerequisite(w)
 receipt=json.loads((w/'pex/receipt.json').read_text());ev=json.loads((w/'pex/output/extraction-evidence.json').read_text())
 if receipt['status']!='PASS' or ev['gdsSha256']!=physical.GDS_SHA or ev['status']!='PASS':raise ValueError('PEX does not bind latch')
 pex=w/'pex/output/extracted.rc.spice';a.check_refs({str(pex):ev['extractedNetlistSha256']})
 cfg=json.loads(TEMPLATE.read_text());inventory={}
 coordinate_inputs=bind_models(cfg,measured) if measured else {}
 models=[direct.pinned(v,inventory) for v in cfg['models']['files']]
 direct.validate_closure(models,inventory)
 sim=direct.pinned(cfg['bindings']['simulator'],inventory)
 startup=direct.pinned(cfg['ngspiceStartup'],inventory)
 d.mkdir();private=d/'private';private.mkdir();(private/'spinit').write_bytes(startup.read_bytes())
 os.environ.update(HOME=str(private),SPICE_SCRIPTS=str(private),NGSPICE_MEAS_PRECISION='17')
 refs={str(q):a.sha(q) for q in (Path(__file__),TEMPLATE,a.HERE/'functional_sequential.py',a.HERE/'sequential_direct.py',w/'pex/receipt.json',w/'pex/output/extraction-evidence.json',pex)}
 refs.update({str(p):h for p,h in coordinate_inputs.items()})
 refs.update({p:v['sha256'] for p,v in inventory.items()})
 return cfg,sim,pex,refs

def waveform(path):
 lines=path.read_text().splitlines();rows=[]
 for l in lines:
  try:r=[float(s) for s in l.split()]
  except ValueError:continue
  if len(r)!=5:raise ValueError('expected single-scale time/Q/D/G/I waveform')
  rows.append(r)
 if len(rows)<100:raise ValueError('incomplete waveform')
 return rows

def functional(w):
 d=w/'functional-v2';cfg,sim,pex,refs=common(w,d)
 gate=[(10,1),(30,0),(50,1),(70,0)];data=[(5,1),(15,0),(25,1),(35,0),(45,1),(55,0),(65,1)]
 expected=[(7,1,'transparent low'),(12,1,'opaque high'),(17,1,'hold high despite data fall'),(27,1,'opaque after data rise'),
 (32,1,'reopened low'),(37,0,'transparent data zero'),(47,1,'transparent data one'),(57,1,'opaque hold despite data zero'),(72,1,'reopened low')]
 deck=d/'bench.cir';trace=d/'waveform.dat'
 deck.write_text('* 7T latch actual RC directed negative-enable protocol\n.include "'+cfg['models']['entry']['path']+'"\n.include "'+str(pex)+'"\n.temp 25\nVDD VDD 0 1.8\nVSS VSS 0 0\nVD D 0 '+protocol.pwl(0,data)+'\nVG GATE_N 0 '+protocol.pwl(0,gate)+'\nXdut VSS D GATE_N Q VDD '+a.CELL+'\nCload Q 0 10f\n.control\nset numdgt=17\nset wr_singlescale\nset wr_vecnames\nset\ntran 5p 80n\nwrdata '+str(trace)+' v(Q) v(D) v(GATE_N) i(VDD)\nquit\n.endc\n.end\n')
 error=None;status='TOOL_ERROR';samples=[]
 try:
  a.run(d,'ngspice',[str(sim),'-b',str(deck)],90,8)
  log=(d/'ngspice.log').read_text()
  if not re.search(r'(?m)^\s*num_threads\s+1\s*$',log):raise ValueError('one-thread startup not observed')
  rows=waveform(trace)
  for t,bit,why in expected:
   r=min(rows,key=lambda r:abs(r[0]-t*1e-9))
   if abs(r[0]-t*1e-9)>5.01e-12:raise ValueError('missing requested time sample')
   samples.append({'timeNs':t,'expectedQ':bit,'observedV':r[1],'observedD':r[2],'observedGateN':r[3],
   'pass':r[1]<=.54 if bit==0 else r[1]>=1.26,'purpose':why})
  status='PASS' if all(s['pass'] for s in samples) else 'FAIL'
 except Exception as e:error=str(e)
 a.check_refs(refs);physical.prerequisite(w)
 a.put(d/'receipt.json',{'schemaVersion':'acg.m02.7t-latch.functional.v1','status':status,'error':error,'gdsSha256':physical.GDS_SHA,
 'inputs':refs,'deck':a.ref(deck),'trace':a.ref(trace) if trace.exists() else None,'samples':samples,
 'pvt':{'corner':'tt','voltageV':1.8,'temperatureC':25},'loadFarads':1e-14,'maximumTimeStepSeconds':5e-12,
 'scope':'Directed 9-point transparent-low/opaque-high screening on actual RC netlist; no setup/hold/pulse/energy or full characterization claim.',
 'eligibleForFlow':False})
 if status!='PASS':raise RuntimeError(status+': '+str(error))

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('stage',choices=('functional',));p.add_argument('--work',required=True);p.add_argument('--cpu',type=int,default=41);v=p.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside allowed affinity')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);functional(Path(v.work).resolve())
if __name__=='__main__':main()
