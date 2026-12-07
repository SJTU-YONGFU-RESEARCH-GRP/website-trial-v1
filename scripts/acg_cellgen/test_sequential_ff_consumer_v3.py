import math
import pytest
from sequential_ff_consumer_v3 import build


@pytest.mark.parametrize("kind",["rising_reset_dff","rising_set_dff"])
@pytest.mark.parametrize("p,cd",[(.5,.5),(.3,.7)])
def test_independent_probability_inventory(kind,p,cd):
    lib,expected,proof=build(kind,p,cd,0,"Q")
    events=proof["events"];pr=proof["probabilities"];energy=proof["energiesJ"]
    assert len(events)==16 and len(proof["allocationLedger"])==16
    for role in ("D","C"):
        assert math.fsum(pr[e["id"]] for e in events if e["input"]==role)==pytest.approx(1)
    # Capture probabilities equal for stationary D/Q; no-toggle falls remain
    # measured once, while their input-table rise allocation is explicitly zero.
    captures=[e for e in events if e["outputToggle"]]
    assert len(captures)==2
    assert all(pr[e["id"]]==pytest.approx(.5*p*(1-p)) for e in captures)
    capture=math.fsum(pr[e["id"]]*energy[e["id"]]*2e6 for e in captures)
    other=math.fsum(pr[e["id"]]*energy[e["id"]]*(2e6 if e["input"]=="C" else 1e6)
        for e in events if not e["outputToggle"])
    assert expected==pytest.approx(capture+other)
    assert "IQ" in lib and "when" in lib


def test_state_reference_control_changes_only_condition_names():
    q,eq,pq=build("rising_reset_dff",.3,.7,0,"Q")
    iq,ei,pi=build("rising_reset_dff",.3,.7,0,"IQ")
    assert eq==ei and pq==pi
    assert q!=iq


def test_load_change_only_applies_to_measured_capture_events():
    _,a,pa=build("rising_set_dff",.3,.7,0,"Q")
    _,b,pb=build("rising_set_dff",.3,.7,1,"Q")
    for e in pa["events"]:
        difference=pb["energiesJ"][e["id"]]-pa["energiesJ"][e["id"]]
        assert difference==pytest.approx(4e-12 if e["outputToggle"] else 0,abs=1e-26)
    assert b-a==pytest.approx(4e-12*2e6*.3*.7)
