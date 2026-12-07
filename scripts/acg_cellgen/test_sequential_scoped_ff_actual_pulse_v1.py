import copy,hashlib,json
import pytest
from sequential_bridge_contract import make_contract
from sequential_scoped_ff_actual_pulse_v1 import pulse_records,serialize_with_actual_pulse
from sequential_scoped_ff_finite_energy_v1 import PS,PL
from sequential_scoped_ff_liberty_v3 import scoped_expected,UNITS
from test_sequential_scoped_ff_liberty_v3 import data

def test_actual_both_cells():
    for kind in ('rising_set_dff','rising_reset_dff'):
        c,*_=data(kind);p=pulse_records(c)
        assert len(p)==2
        assert {v['value'] for v in p.values()}=={4.01002e-9,5.0100200000150005e-9}

def test_reject_wrong_pvt():
    c,*_=data();c['conditions'][0]['vddV']=1.7
    with pytest.raises(ValueError):pulse_records(c)

def test_reject_unmeasured_load():
    c,*_=data();c['grids']['loadsFarads']=[1e-12]
    with pytest.raises(ValueError,match='untested pulse load'):pulse_records(c)

def test_integration_only_setup_hold_synthetic(tmp_path):
    c,*_=data();g=dict(c['grids'],slewsSeconds=[12e-12,100e-12,250e-12],loadsFarads=[3e-15,2e-14,1e-13])
    c=make_contract(c['kind'],c['pins'],c['conditions'],g,c['bracketPolicies'],c['stateWindowPolicy'],c['control']['activeLevel'])
    s=scoped_expected(c,PS,PL)
    records={k:{'value':1e-12,'unit':UNITS[m['category']]} for k,m in s.items() if m['category']=='constraint' and not m['identity'].startswith('pulse_')}
    p=tmp_path/'synthetic_setup_hold.json';p.write_text(json.dumps(records));ref={'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    bound={k:{'record':v,'ref':ref,'pointer':[k]} for k,v in records.items()}
    out=serialize_with_actual_pulse(c,bound,{},use_actual_timing_3x3=True,use_actual_cap_replay=True,use_actual_op_leakage=True,cell_name='test',area_um2=1,energy_policy='normal-ff-exact-once-allocation-v2',operating_scope='steady-state-async-inactive-startup-excluded-v1')
    assert out['eligibleForFlow'] is False and out['pulseEvidence']['samplingAllowanceSeconds']==1.002e-11
    assert 'not intrinsic minima' in out['liberty'] and len(out['capacitanceTransforms'])==16
