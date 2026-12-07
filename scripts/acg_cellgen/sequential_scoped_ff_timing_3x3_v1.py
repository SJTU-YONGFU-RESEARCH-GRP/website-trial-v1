"""Map the pinned TT 3x3 timing handoff to contract keys; no admission."""
import json,math
from pathlib import Path
from sequential_scoped_ff_finite_energy_v1 import check,PS,PL
from sequential_scoped_ff_liberty_v3 import scoped_expected
P=Path('/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1/ff-model-readiness-audit-v1/drive-3x3-preparation-v1/actual-tables-v1.json')
SHA='a15ad49792254b0ba1fef15a9f8402be501c480b90079de08ba1967857d2dead'

def timing_records(contract):
    check(P,SHA); data=json.loads(P.read_text())
    if data['status']!='MEASURED_TABLES_ONLY' or data['eligibleForFlow'] is not False:raise ValueError('invalid table scope')
    if data['axes']!={'slewPs':[12,100,250],'loadF':[3e-15,2e-14,1e-13]}:raise ValueError('unexpected axes')
    expected_slews=[12e-12,100e-12,250e-12]; loads=[3e-15,2e-14,1e-13]
    if contract['grids']['slewsSeconds']!=expected_slews or contract['grids']['loadsFarads']!=loads:raise ValueError('timing grid differs from actual evidence')
    if len(contract['conditions'])!=1 or any(contract['conditions'][0][k]!=v for k,v in {'corner':'tt','temperatureC':25,'vddV':1.8,'vssV':0}.items()):raise ValueError('PVT differs')
    variant={'rising_set_dff':'set','rising_reset_dff':'reset'}.get(contract['kind'])
    if variant is None:raise ValueError('unsupported variant')
    result={}
    for key,meta in scoped_expected(contract,PS,PL).items():
        if meta['category']!='timing':continue
        edge=meta['arc']['outputEdge'];identity=meta['identity'].rsplit('/',1)[-1]
        field={'delaySeconds':'delaySeconds','transitionSeconds':'outputSlewSeconds'}.get(identity)
        if edge not in ('rise','fall') or field is None or meta['arc']['sourceEdge']!='rise':raise ValueError('unexpected timing identity')
        i=expected_slews.index(meta['coordinates'][0]);j=loads.index(meta['coordinates'][1])
        # The handoff is explicitly tablesNs despite the historical field names.
        n=data['tablesNs'][variant][edge][field][i][j]
        if type(n) not in (int,float) or not math.isfinite(n) or n<=0:raise ValueError('invalid measured value')
        result[key]={'value':n*1e-9,'unit':'s'}
    if len(result)!=36:raise ValueError('incomplete timing table')
    check(P,SHA);return result
