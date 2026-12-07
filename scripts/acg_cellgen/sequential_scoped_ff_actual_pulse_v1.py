"""Add authenticated tested pulse envelopes to the scoped serializer.

This is a conservative operating constraint, not a measured physical minimum.
Actual consumer slew, load, clock width and retained-state applicability remain
separate admission checks; no flow eligibility is conferred here.
"""
import hashlib,json,math,tempfile
from pathlib import Path
from sequential_scoped_ff_finite_energy_v1 import check,PS,PL,serialize_artifact_bound
from sequential_scoped_ff_liberty_v3 import scoped_expected

ROOT=Path('/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1/ff-pulse-envelope-replay-v3')
RECEIPT_SHA='0c434a36b6e9bd776bae50259a816f727595f3660d099aee79d9b604dea0abb8'
RESULT_SHA='9d8fac30843fe33c5aa549ff8c7f6832f15f5efd47337b1fb2b0cb6997306a45'

def pulse_records(contract):
    receipt=ROOT/'receipt.json'; result=ROOT/'result.json'
    check(receipt,RECEIPT_SHA);check(result,RESULT_SHA)
    r=json.loads(receipt.read_text());j=json.loads(result.read_text())
    if r['status']!='OFFLINE_REPLAY_ONLY' or r['eligibility'] is not False or j['status']!='REPLAYED_TESTED_PULSE_ENVELOPE' or j['eligibleForFlow'] is not False:raise ValueError('pulse receipt status')
    for ref in r['refs']:check(Path(ref['path']),ref['sha256'])
    kind={'rising_set_dff':'set','rising_reset_dff':'reset'}.get(contract['kind'])
    if kind is None or len(contract['conditions'])!=1 or any(contract['conditions'][0][k]!=v for k,v in {'corner':'tt','temperatureC':25,'vddV':1.8,'vssV':0}.items()):raise ValueError('pulse PVT or cell')
    if any(not (3e-15*(1-1e-12)<=load<=100e-15*(1+1e-12)) for load in contract['grids']['loadsFarads']):raise ValueError('untested pulse load')
    expected={(s,l,p) for s,l in ((12,3),(12,100),(100,20),(250,3),(250,100)) for p in ('direct','independent')}
    cases=[c for c in j['cases'].values() if c['kind']==kind]; seen=set()
    if len(cases)!=10:raise ValueError('pulse case count')
    for c in cases:
        coord=(c['slewPs'],round(c['loadFarads']/1e-15),c['path'])
        if coord not in expected or coord in seen or not math.isclose(c['loadFarads'],coord[1]*1e-15,rel_tol=1e-12):raise ValueError('pulse case identity')
        seen.add(coord)
        for p,h in c['artifacts'].items():check(Path(p),h)
        for k in ('clockHighSeconds','clockLowSeconds'):
            if not math.isfinite(c[k]) or c[k]<=0:raise ValueError('pulse width')
    if seen!=expected:raise ValueError('pulse inventory')
    u=j['samplingUncertaintySeconds']
    if u!=1.002e-11:raise ValueError('sample allowance')
    values={level:max(c['clock'+level.title()+'Seconds'] for c in cases)+u for level in ('high','low')}
    if any(values[k]!=j['envelope'][kind][k+'Seconds'] for k in values):raise ValueError('envelope mismatch')
    out={}
    for key,m in scoped_expected(contract,PS,PL).items():
        if m['category']=='constraint' and m['identity'] in ('pulse_C_high','pulse_C_low'):
            if not (12e-12*(1-1e-12)<=m['coordinates'][0]<=250e-12*(1+1e-12)):raise ValueError('untested pulse slew')
            level=m['identity'].rsplit('_',1)[1];out[key]={'value':values[level],'unit':'s'}
    if len(out)!=2*len(contract['grids']['slewsSeconds']):raise ValueError('pulse metric inventory')
    check(receipt,RECEIPT_SHA);check(result,RESULT_SHA)
    return out

def serialize_with_actual_pulse(contract,metric_inputs,cap_inputs,**kwargs):
    pulse=pulse_records(contract)
    if set(metric_inputs)&set(pulse):raise ValueError('duplicate pulse records')
    with tempfile.TemporaryDirectory(prefix='pulse-evidence-') as d:
        p=Path(d)/'derived.json';p.write_text(json.dumps(pulse,sort_keys=True)+'\n');h=hashlib.sha256(p.read_bytes()).hexdigest()
        bound=dict(metric_inputs)
        bound.update({k:{'record':v,'ref':{'path':str(p),'sha256':h},'pointer':[k]} for k,v in pulse.items()})
        out=serialize_artifact_bound(contract,bound,cap_inputs,**kwargs)
    if pulse_records(contract)!=pulse:raise ValueError('pulse evidence changed')
    out['pulseEvidence']={'receipt':str(ROOT/'receipt.json'),'sha256':RECEIPT_SHA,'resultSha256':RESULT_SHA,'adapter':str(Path(__file__).resolve()),'adapterSha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'samplingAllowanceSeconds':1.002e-11,'status':'tested conservative pulse envelope; not intrinsic minimum','scope':'sampled TT pairs 12ps/3,100fF, 100ps/20fF, 250ps/3,100fF; constant-envelope interpolation assumed inside 12–250ps by 3–100fF rectangle, not measured at interior points; longer widths assume stable retained state; actual consumer domain and clock width require separate validation'}
    out['liberty']='/* Tested pulse envelope: conditional sample allowance; longer widths assume stable retained state. Consumer-domain validation required; not intrinsic minima. */\n'+out['liberty']
    out['eligibleForFlow']=False
    return out
