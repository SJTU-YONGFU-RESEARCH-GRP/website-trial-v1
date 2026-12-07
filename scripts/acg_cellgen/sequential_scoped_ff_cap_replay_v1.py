"""Recompute 32 input charges/plateaux from retained paired waves; never admit a model."""
import hashlib,importlib.util,json,math,sys
from pathlib import Path
P=Path('/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1/ff-model-readiness-audit-v1')
I=Path('/home/duhaochen/dtco-m2-inputs/independent-ff-events-v1/case29-finite-2p5-raw-v2/measure_v1.py')
REFS={P/'energy_raw_reanalysis.py':'cf3524f60ce815550cb99c5cf451c5097772ecc87b13fff4cf735e85074d2525',P/'energy_baseline_audit.py':'049c77bab3942a7b44e5bd839d4ff41f8e65882ded2c97df704ee8d9ba99a68a',P/'energy-baseline-audit.json':'803f58bef0f94347318fb725aee87eecf7c44c29e6b4099c5258a7dd9cb6c5b5',P/'case29_cap_diagnostic.py':'6ebc34be466f902a84a27eee5672767417b52a5bf1df3a3515718c5cdbc5a719',P/'case29-cap-fine-diagnostic.json':'18aaf502a2de355701d9c936bc314acb864f397fc1c1502325a0ae8b6fc67ba8',I:'86f55ad5289011c16537ddf46cc0c682d7f8ac74a57aa893ce608f579f26c6f5'}
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def check():
 for p,h in REFS.items():
  if sha(p)!=h:raise ValueError('changed source '+str(p))
def module(name,p):
 s=importlib.util.spec_from_file_location(name,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
def validate(m):
 q=m['signedChargeIntoCellC']; v=m['measuredInputPlateauVolts'];c=m['effectiveCapacitanceF']
 if len(v)!=2 or any(type(x) not in (int,float) or not math.isfinite(x) for x in [q,*v,c]) or v[0]==v[1] or c<=0:raise ValueError('invalid charge or plateaux')
 if not math.isclose(q/(v[1]-v[0]),c,rel_tol=1e-12,abs_tol=0):raise ValueError('charge/capacitance mismatch')
 return {'signedChargeIntoCellC':q,'measuredInputPlateauVolts':v,'effectiveCapacitanceF':c,'measuredT50Seconds':m['measuredT50Seconds']}
def replay():
 check();sys.path.insert(0,str(P))
 audit=module('energy_baseline_audit',P/'energy_baseline_audit.py');sys.modules['energy_baseline_audit']=audit
 raw=module('_cap_raw',P/'energy_raw_reanalysis.py');measure=module('_cap_measure',I).measure
 case29=module('_cap29',P/'case29_cap_diagnostic.py')
 baseline=json.loads((P/'energy-baseline-audit.json').read_text());rows=[]
 if sorted(r['index'] for r in baseline['rows'])!=list(range(32)):raise ValueError('event inventory')
 for row in baseline['rows']:
  index=row['index']
  if index==29:
   result=case29.main(); frozen=json.loads((P/'case29-cap-fine-diagnostic.json').read_text())
   if json.loads(json.dumps(result))!=frozen:raise ValueError('case29 replay changed')
   d=validate(result['direct']); i=validate(result['independentFineOriginalDiagnostic']['measurement'])
   entry=json.loads((case29.I/'attempt-1/case-29/case.json').read_text())['entry']; windows=[entry['plan']['beforeInterval'],entry['plan']['afterInterval']]
   provenance={'directWaveform':{'path':result['directRaw']['waveform'],'sha256':result['directRaw']['waveformSha256']},'case29Receipt':{'path':str(P/'case29-cap-fine-diagnostic.json'),'sha256':REFS[P/'case29-cap-fine-diagnostic.json']}}
  else:
   observed=[];entries=[]
   def capture(*args,**kwargs):
    value=measure(*args,**kwargs);observed.append(value);entries.append(args[1]);return value
   x=raw.reanalyze(index,row,capture)
   if len(observed)!=2:raise ValueError('two actual acquisitions required')
   d,i=map(validate,observed)
   if entries[0]!=entries[1]:raise ValueError('acquisition plans differ')
   windows=[entries[0]['plan']['beforeInterval'],entries[0]['plan']['afterInterval']]
   provenance={'directWaveform':x['direct']['waveform'],'independentWaveform':x['independent']['waveform'],'receipt':row['receipt']}
  rel=abs(d['effectiveCapacitanceF']-i['effectiveCapacitanceF'])/abs(i['effectiveCapacitanceF'])
  if not math.isfinite(rel) or rel>.05:raise ValueError('paired capacitance mismatch')
  rows.append({'index':index,'variant':row['variant'],'event':row['event'],'plateauWindowsSeconds':windows,'direct':d,'independent':i,'relativeDifferenceIndependentDenominator':rel,'provenance':provenance})
  print('replayed',index,flush=True)
 check();return {'schema':'research.ff-actual-cap-replay.v1','status':'PAIRED_RAW_CAPACITANCE_REPLAY_DIAGNOSTIC','eligibleForFlow':False,'records':rows,'references':[{'path':str(p),'sha256':h} for p,h in REFS.items()],'scope':'TT 1.8V 25C, 12ps, 8.7166445fF, finite-window paired actual waveforms; shared analyzer. Case 29 fine acquisition diagnostic has no independent-analysis or step-convergence claim. Original failures remain.'}
if __name__=='__main__':
 if len(sys.argv)!=2:raise SystemExit('fresh output path required')
 out=Path(sys.argv[1]);
 if out.exists():raise SystemExit('refusing overwrite')
 data=replay();out.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n');print('COMPLETE',sha(out),flush=True)
