import copy,json,re
import pytest
from test_sequential_scoped_ff_liberty_v2 import fixture,charge_fixture
import sequential_scoped_ff_liberty_v3 as v
from sequential_scoped_ff_finite_energy_v1 import map_events,PS,PL

def data(kind='rising_reset_dff'):
    c,_,_=fixture(kind); spec=v.scoped_expected(c,PS,PL)
    r={k:dict(value=1e-12,unit=v.UNITS[m['category']]) for k,m in spec.items()}
    e={k:dict(value=1e-12,unit='J') for k,m in spec.items() if m['category']=='eventEnergy'}
    caps={k:charge_fixture('rise' if m['state'][m['input']]==0 else 'fall',r[k]['value']) for k,m in spec.items() if m['category']=='capacitance'}
    return c,r,e,caps

def emit(c,r,e,caps,**kw):
    args=dict(capacitance_measurements=caps,cell_name='test',area_um2=1,energy_policy='normal-ff-exact-once-allocation-v2',operating_scope='steady-state-async-inactive-startup-excluded-v1',power_slew=PS,power_load=PL);args.update(kw)
    return v.serialize_scoped(c,r,e,**args)

def test_independent_singleton_power_axes():
    c,r,e,caps=data();out=emit(c,r,e,caps);lib=out['liberty']
    assert re.search(r'lu_table_template \(timing_grid\).*?index_2 \("0.01, 0.02"\)',lib,re.S)
    for name in ('input_energy_grid','energy_grid'):
        block=lib.split('power_lut_template ('+name+') {')[1].split('}')[0]
        assert '0.012' in block and '0.100000' not in block
    assert len(out['allocationLedger'])==1 and len(out['allocationLedger'][0]['events'])==16
    assert out['powerModel']['periodicSteadyStateValidated'] is False and out['eligibleForFlow'] is False

def test_reject_invented_power_coordinate():
    c,r,e,caps=data()
    with pytest.raises(ValueError):emit(c,r,e,caps,power_slew=100e-12)

def test_signed_cap_and_duplicate_event():
    c,r,e,caps=data(); first=next(iter(caps));caps[first]['signedChargeC']*=-1
    with pytest.raises(ValueError):emit(c,r,e,caps)
    c,r,e,caps=data();e['invented']=next(iter(e.values()))
    with pytest.raises(ValueError):emit(c,r,e,caps)

def test_real_descriptor_identity_and_duplicate():
    path='/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1/ff-model-readiness-audit-v1/finite-window-power-inputs-v2.json'
    desc=json.load(open(path)); c,*_=data()
    assert len(map_events(c,desc))==16
    desc=copy.deepcopy(desc);desc['records'][17]['event']=desc['records'][16]['event']
    with pytest.raises(ValueError):map_events(c,desc)

def test_bound_records_reject_tamper_and_unbound_raw(tmp_path):
    import hashlib
    from sequential_scoped_ff_finite_energy_v1 import authenticate_json_record,authenticate_capacitance_measurement
    p=tmp_path/'metric.json';p.write_text('{"metrics":[{"value":1.0}]}')
    ref={'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    assert authenticate_json_record(ref,['metrics',0,'value'],1.0)==1.0
    with pytest.raises(ValueError):authenticate_json_record(ref,['metrics',0,'value'],2.0)
    p.write_text('{"metrics":[{"value":2.0}]}')
    with pytest.raises(ValueError):authenticate_json_record(ref,['metrics',0,'value'],1.0)
    measurement=charge_fixture();q=tmp_path/'cap.json';q.write_text(json.dumps(measurement))
    capref={'path':str(q),'sha256':hashlib.sha256(q.read_bytes()).hexdigest()}
    with pytest.raises(ValueError):authenticate_capacitance_measurement(measurement,capref,[])

def test_authenticated_actual_paired_energy_replay():
    from sequential_scoped_ff_finite_energy_v1 import authenticated_events
    for kind in ('rising_set_dff','rising_reset_dff'):
        c,*_=data(kind)
        assert len(authenticated_events(c))==16

def test_artifact_bound_wrapper_rejects_missing_inventory():
    from sequential_scoped_ff_finite_energy_v1 import serialize_artifact_bound
    c,*_=data()
    with pytest.raises(ValueError):serialize_artifact_bound(c,{}, {})

def test_artifact_bound_end_to_end_and_raw_tamper(tmp_path):
    import hashlib
    from sequential_scoped_ff_finite_energy_v1 import serialize_artifact_bound
    def ref(p):return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    c,r,e,caps=data();raw=tmp_path/'raw';raw.write_text('synthetic test raw')
    for m in caps.values():m['rawReferences']={k:ref(raw) for k in m['rawReferences']}
    metric={k:x for k,x in r.items() if v.scoped_expected(c,PS,PL)[k]['category'] not in ('eventEnergy','capacitance')}
    mfile=tmp_path/'metrics.json';mfile.write_text(json.dumps(metric))
    cfile=tmp_path/'caps.json';cfile.write_text(json.dumps(caps))
    mi={k:{'record':x,'ref':ref(mfile),'pointer':[k]} for k,x in metric.items()}
    ci={k:{'measurement':x,'ref':ref(cfile),'pointer':[k]} for k,x in caps.items()}
    kw=dict(cell_name='test',area_um2=1,energy_policy='normal-ff-exact-once-allocation-v2',operating_scope='steady-state-async-inactive-startup-excluded-v1')
    result=serialize_artifact_bound(c,mi,ci,**kw)
    assert result['eligibleForFlow'] is False and 'semantic admission remains separate' in result['artifactAuthentication']
    raw.write_text('changed')
    with pytest.raises(ValueError):serialize_artifact_bound(c,mi,ci,**kw)

def test_real_timing_table_si_and_no_invented_axes():
    from sequential_bridge_contract import make_contract
    from sequential_scoped_ff_timing_3x3_v1 import timing_records
    c,*_=data();grids=dict(c['grids'],slewsSeconds=[12e-12,100e-12,250e-12],loadsFarads=[3e-15,2e-14,1e-13])
    c=make_contract(c['kind'],c['pins'],c['conditions'],grids,c['bracketPolicies'],c['stateWindowPolicy'],c['control']['activeLevel'])
    result=timing_records(c);assert len(result)==36
    spec=v.scoped_expected(c,PS,PL)
    key=next(k for k,m in spec.items() if m['category']=='timing' and m['identity']=='C_to_Q_rise/delaySeconds' and m['coordinates']==[12e-12,3e-15])
    assert result[key]['value']==pytest.approx(1.5623023161632446e-9,rel=1e-15)
    c2=copy.deepcopy(c);c2['grids']['loadsFarads']=[3e-15,1e-14,1e-13]
    with pytest.raises(ValueError):timing_records(c2)

def test_cap_replay_enforces_signed_q_over_measured_delta():
    from sequential_scoped_ff_cap_replay_v1 import validate
    good={'signedChargeIntoCellC':-18e-15,'measuredInputPlateauVolts':[1.8,0.0], 'effectiveCapacitanceF':10e-15,'measuredT50Seconds':1e-9}
    assert validate(good)['effectiveCapacitanceF']==10e-15
    import pytest
    for patch in ({'signedChargeIntoCellC':18e-15},{'measuredInputPlateauVolts':[1.8,1.8]},{'effectiveCapacitanceF':float('nan')}):
        with pytest.raises(ValueError):validate({**good,**patch})

def test_actual_timing_and_cap_replay_with_synthetic_remaining_records(tmp_path):
    import hashlib
    from sequential_bridge_contract import make_contract
    from sequential_scoped_ff_finite_energy_v1 import serialize_artifact_bound
    c,*_=data();grids=dict(c['grids'],slewsSeconds=[12e-12,100e-12,250e-12],loadsFarads=[3e-15,2e-14,1e-13])
    c=make_contract(c['kind'],c['pins'],c['conditions'],grids,c['bracketPolicies'],c['stateWindowPolicy'],c['control']['activeLevel'])
    spec=v.scoped_expected(c,PS,PL)
    records={k:{'value':1e-12,'unit':v.UNITS[m['category']]} for k,m in spec.items() if m['category'] not in ('timing','eventEnergy','capacitance','leakage')}
    p=tmp_path/'synthetic_remaining.json';p.write_text(json.dumps(records));ref={'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    bound={k:{'record':r,'ref':ref,'pointer':[k]} for k,r in records.items()}
    out=serialize_artifact_bound(c,bound,{},use_actual_timing_3x3=True,use_actual_cap_replay=True,use_actual_op_leakage=True,cell_name='test',area_um2=1,energy_policy='normal-ff-exact-once-allocation-v2',operating_scope='steady-state-async-inactive-startup-excluded-v1')
    assert out['eligibleForFlow'] is False and len(out['capacitanceTransforms'])==16
    assert 'cap step-convergence' in out['capEvidence']['status'] and 'input_transition_time' in out['liberty']
