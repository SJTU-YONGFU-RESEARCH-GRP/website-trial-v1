"""Map authenticated paired OP-state VDD power to the scoped FF states."""
import importlib.util,math
from pathlib import Path
from sequential_scoped_ff_finite_energy_v1 import check,PS,PL
from sequential_scoped_ff_liberty_v3 import scoped_expected
P=Path('/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1/ff-model-readiness-audit-v1/energy_baseline_audit.py')
SHA='049c77bab3942a7b44e5bd839d4ff41f8e65882ded2c97df704ee8d9ba99a68a'
def leakage_records(contract):
 check(P,SHA);spec=importlib.util.spec_from_file_location('_leak_audit',P);a=importlib.util.module_from_spec(spec);spec.loader.exec_module(a)
 fixed={k:a.load_ref(a.A/k,h) for k,h in a.FIXED.items()};pairs={}
 variant={'rising_set_dff':'set','rising_reset_dff':'reset'}.get(contract['kind'])
 if variant is None or len(contract['conditions'])!=1 or any(contract['conditions'][0][k]!=v for k,v in {'corner':'tt','temperatureC':25,'vddV':1.8,'vssV':0}.items()):raise ValueError('wrong cell or PVT')
 if variant=='set':
  j=fixed['op-static-set-matrix-independent-v1/set-matrix-result.json']
  if j['status']!='EIGHT_SET_STATE_OP_PAIRS_PASS':raise ValueError('SET state status')
  for r in j['states']:
   s=r['state'];receipt=a.load_ref(Path(r['actualReceipt']['path']),r['actualReceipt']['sha256'])
   status=receipt['status']
   if status in ('ONE_STATE_SET_MATRIX_OP_PAIRED_PASS','ONE_STATE_Q0_OP_PAIRED_PASS'):
    for ref in receipt['refs']:check(Path(ref['path']),ref['sha256'])
    pairref=next(ref for ref in receipt['refs'] if Path(ref['path']).name=='paired-result.json')
    expected_status=status
   elif status=='ACTUAL_TWO_OPS_COMPLETE_CLEANUP_CONFIRMED':
    pairref=receipt['pairedResult'];expected_status='SCOPED_OP_STATE_PAIR_PASS'
    for g in ('g14','g15'):
     ref=receipt['stages'][g]['completion'];check(Path(ref['path']),ref['sha256'])
   else:raise ValueError('SET receipt status')
   pair=a.load_ref(Path(pairref['path']),pairref['sha256'])
   if pair['status']!=expected_status or any(pair[path][g]['value']!=r['vddSupplyPowerWatts'][path][g] for path in ('direct','independent') for g in ('g14','g15')):raise ValueError('SET pair mismatch')
   ident=(s['CLK'],s['D'],s['Q']);d=r['vddSupplyPowerWatts']['direct']['g15'];i=r['vddSupplyPowerWatts']['independent']['g15']
   if ident in pairs:raise ValueError('duplicate state')
   pairs[ident]=(d,i)
 else:
  refs=[(a.A/'op-static-reset-newton-independent-v1/paired-result.json',a.FIXED['op-static-reset-newton-independent-v1/paired-result.json'])]
  refs += [(Path(r['pair']['path']),r['pair']['sha256']) for r in fixed['op-static-reset-matrix-independent-v1/three-q0-result.json']['states']]
  refs += [(Path(r['paired']['path']),r['paired']['sha256']) for r in fixed['op-static-reset-conditioned-q1-matrix-independent-v1/batch-result.json']['cases']]
  for p,h in refs:
   r=a.load_ref(p,h)
   if r['status']!='ONE_STATE_RESET_NEWTON_OP_PAIRED_PASS':raise ValueError('RESET state status')
   s=r['independent']['g15']['state'];ident=(s['c'],s['d'],s['q']);d=r['direct']['g15']['value'];i=r['independent']['g15']['value']
   if ident in pairs:raise ValueError('duplicate state')
   pairs[ident]=(d,i)
 if set(pairs)!={(c,d,q) for c in (0,1) for d in (0,1) for q in (0,1)}:raise ValueError('state inventory')
 out={}
 for k,m in scoped_expected(contract,PS,PL).items():
  if m['category']!='leakage':continue
  s=m['state'];d,i=pairs[(s['C'],s['D'],s['Q'])]
  if any(type(x) not in (int,float) or not math.isfinite(x) or x<=0 for x in (d,i)) or abs(d-i)/abs(i)>.05:raise ValueError('invalid paired leakage')
  out[k]={'value':i,'unit':'W'}
 if len(out)!=8:raise ValueError('leakage inventory')
 check(P,SHA);return out
