import copy
import re
import pytest
from sequential_bridge_contract import make_contract, constraint_arcs
from sequential_scoped_ff_liberty_v2 import (scoped_expected, serialize_scoped,
    capacitance_record_from_charge, assemble_capacitance_inputs)
from sequential_ff_consumer_v3 import build


def fixture(kind="rising_reset_dff",active=0):
    ctl="R" if kind=="rising_reset_dff" else "S"
    policies={a["id"]:dict(passDirection="increasing",resolutionSeconds=1e-12,repeats=2,
        constraintAcceptanceCriterion=dict(kind="state_only")) for a in constraint_arcs(kind)}
    c=make_contract(kind,dict(D="D",C="CLK",Q="Q",VDD="VDD",VSS="VSS",**{ctl:"CTL"}),
        [dict(vddV=1.8,vssV=0.,temperatureC=25.,corner="tt")],
        dict(slewsSeconds=[1e-10],loadsFarads=[1e-14,2e-14],constraintSlewsSeconds=[1e-10]),
        policies,dict(minimumDurationSeconds=1e-9,maximumSampleGapSeconds=1e-10),active)
    spec=scoped_expected(c);units=dict(timing="s",constraint="s",capacitance="F",leakage="W",eventEnergy="J")
    records={k:dict(value=1e-12,unit=units[m["category"]]) for k,m in spec.items()}
    energy={k:dict(value=1e-12,unit="J") for k,m in spec.items() if m["category"]=="eventEnergy"}
    return c,records,energy


def emit(c,r,e,**overrides):
    spec=scoped_expected(c)
    caps={}
    for key,meta in spec.items():
        if meta['category']=='capacitance' and key in r:
            edge='rise' if meta['state'][meta['input']]==0 else 'fall'
            caps[key]=charge_fixture(edge,r[key]['value'])
    args=dict(cell_name="test_cell",area_um2=1,energy_policy="normal-ff-exact-once-allocation-v2",
        operating_scope="steady-state-async-inactive-startup-excluded-v1",
        capacitance_measurements=caps)
    args.update(overrides)
    return serialize_scoped(c,r,e,**args)


@pytest.mark.parametrize("kind",["rising_reset_dff","rising_set_dff"])
@pytest.mark.parametrize("active",[0,1])
def test_scoped_inventory_and_polarity(kind,active):
    c,r,e=fixture(kind,active);result=emit(c,r,e);lib=result["liberty"]
    assert lib.count("leakage_power ()")==8
    assert lib.count("internal_power ()")==9
    assert len(e)==32  # 16 events at each of two loads, no async fake zeros.
    assert result["eligibleForFlow"] is False
    assert result["operatingScope"]=="steady-state-async-inactive-startup-excluded-v1"
    assert ("when : \"CTL" in lib) if active==0 else ("when : \"!CTL" in lib)
    for when in re.findall(r'when : "([^"]+)"',lib):
        assert "IQ" not in when
    for coordinate in result["allocationLedger"]:
        assert len(coordinate["events"])==16
        zeros=[x for table in coordinate["tables"] for x in table["edges"].values()
            if x["allocation"].startswith("zero-")]
        assert len(zeros)==2 and all(x["valueJ"]==0 for x in zeros)


def test_actual_consumer_asymmetric_signed_fixture_equivalence():
    c,r,e=fixture();spec=scoped_expected(c)
    for li,load in enumerate((1e-14,2e-14)):
        _,expected,proof=build(c["kind"],.3,.7,li,"Q")
        for k,m in spec.items():
            if m["category"]=="eventEnergy" and m["coordinates"]==[1e-10,load]:
                e[k]["value"]=proof["energiesJ"][m["identity"]]
    result=emit(c,r,e)
    for li,coordinate in enumerate(result["allocationLedger"]):
        _,expected,proof=build(c["kind"],.3,.7,li,"Q")
        actual={x["eventId"]:x["valueJ"] for x in coordinate["events"]}
        assert actual==proof["energiesJ"]
        # Compare emitted table values to the already native-tested groups.
        for table in coordinate["tables"]:
            for edge,entry in table["edges"].items():
                if entry["allocation"]=="measured-event":
                    assert entry["valueJ"]==proof["energiesJ"][entry["measuredEventId"]]


@pytest.mark.parametrize("mutation",["missing_event","extra_async","missing_constraint","missing_cap","scope","policy"])
def test_no_invented_values_or_implicit_scope(mutation):
    c,r,e=fixture();spec=scoped_expected(c);overrides={}
    if mutation=="missing_event": e.pop(next(iter(e)))
    elif mutation=="extra_async": e["fabricated-control-event"]={"unit":"J","value":0}
    elif mutation=="missing_constraint": r.pop(next(k for k,m in spec.items() if m["category"]=="constraint"))
    elif mutation=="missing_cap": r.pop(next(k for k,m in spec.items() if m["category"]=="capacitance"))
    elif mutation=="scope": overrides["operating_scope"]="general-library"
    else: overrides["energy_policy"]="measured-zero-fallback"
    with pytest.raises(ValueError): emit(c,r,e,**overrides)


def brace_blocks(text, expression):
    """Small independent Liberty block reader used only for emitted-value tests."""
    for match in re.finditer(expression, text):
        opening=text.index("{",match.start());depth=1;cursor=opening+1
        while depth:
            if text[cursor]=="{": depth+=1
            elif text[cursor]=="}": depth-=1
            cursor+=1
        yield match, text[opening+1:cursor-1]


@pytest.mark.parametrize("kind",["rising_reset_dff","rising_set_dff"])
def test_emitted_tables_match_actual_consumer_asymmetric_fixture(kind):
    c,r,e=fixture(kind);spec=scoped_expected(c)
    proofs=[build(kind,.3,.7,li,"Q")[2] for li in (0,1)]
    for key,meta in spec.items():
        if meta["category"]=="eventEnergy":
            li=(1e-14,2e-14).index(meta["coordinates"][1])
            e[key]["value"]=proofs[li]["energiesJ"][meta["identity"]]
    lib=emit(c,r,e)["liberty"];control="R" if kind=="rising_reset_dff" else "S"
    expected={}
    # Derive ownership directly from the original state transitions, not from
    # serializer allocations or its returned ledger.
    for li,proof in enumerate(proofs):
        for event in proof["events"]:
            before=event["before"];after=event["after"];role=event["input"]
            if before["Q"]!=after["Q"]:
                pin="Q";held=((control,1),);edge="rise" if after["Q"] else "fall"
                complementary=tuple(sorted((k,v) for k,v in before.items() if k!="C"))
                expected.setdefault(("CLK",complementary,"rise"),{})[li]=0.
            else:
                pin="D" if role=="D" else "CLK"
                held=tuple(sorted((k,v) for k,v in before.items() if k!=role))
                edge="rise" if after[role] else "fall"
            expected.setdefault((pin,held,edge),{})[li]=proof["energiesJ"][event["id"]]*1e12
    actual={};pin_names=c["pins"]
    for pin_match,pin_body in brace_blocks(lib,r"\bpin\s*\(\s*(D|CLK|Q)\s*\)\s*\{"):
        pin=pin_match.group(1)
        for _,body in brace_blocks(pin_body,r"\binternal_power\s*\(\s*\)\s*\{"):
            when=re.search(r'when\s*:\s*"([^"]+)"',body).group(1)
            held=tuple(sorted((next(role for role,name in pin_names.items() if name==term.lstrip("!")),
                               0 if term.startswith("!") else 1) for term in when.split(" & ")))
            for edge,values in re.findall(r'(rise|fall)_power\s*\([^)]*\)\s*\{\s*values\s*\(([^;]+)\);',body):
                numbers=[float(v) for row in re.findall(r'"([^"]+)"',values) for v in row.split(",")]
                key=(pin,held,edge)
                assert key not in actual
                actual[key]=numbers
    assert set(actual)==set(expected)
    for key,by_load in expected.items():
        wanted=[by_load[0],by_load[1]] if key[0]=="Q" else [(by_load[0]+by_load[1])/2]
        assert actual[key]==pytest.approx(wanted,rel=2e-15,abs=0)


def charge_fixture(edge="rise",capacitance=1e-12):
    before,after=(0.,1.8) if edge=="rise" else (1.8,0.)
    return dict(signedChargeC=capacitance*(after-before),
        measuredBeforeVoltageV=before,measuredAfterVoltageV=after,edge=edge,
        currentConvention="positive-into-cell",beforeWindowSeconds=[0.,1e-9],
        afterWindowSeconds=[2e-9,3e-9],
        rawReferences={name:dict(path="SYNTHETIC-TEST-ONLY/"+name+".json",sha256="a"*64)
            for name in ("waveform","chargeMeasurement","beforePlateau","afterPlateau")})


@pytest.mark.parametrize("edge",["rise","fall"])
@pytest.mark.parametrize("source_convention",[False,True])
def test_signed_charge_and_current_direction_with_common_mode(edge,source_convention):
    m=charge_fixture(edge,5.733089594e-15)
    if source_convention:
        m["signedChargeC"]=-m["signedChargeC"]
        m["currentConvention"]="ngspice-voltage-source-positive-plus-to-minus"
    result=capacitance_record_from_charge(m)
    assert result["metric"]["value"]==pytest.approx(5.733089594e-15)
    assert result["transform"]["measurement"]==m
    assert result["transform"]["signedChargeIntoCellC"]*(-1 if edge=="fall" else 1)>0
    shifted=copy.deepcopy(m)
    shifted["measuredBeforeVoltageV"]+=.1;shifted["measuredAfterVoltageV"]+=.1
    assert capacitance_record_from_charge(shifted)["metric"]["value"]==pytest.approx(result["metric"]["value"])


@pytest.mark.parametrize("mutation",["zero_charge","negative_effective","zero_swing",
    "wrong_edge","bool_charge","nan_voltage","unknown_sign","missing_reference",
    "missing_plateau","overlap_windows","malformed_hash"])
def test_charge_adapter_rejects_unphysical_or_unbound_values(mutation):
    m=charge_fixture("fall")
    if mutation=="zero_charge": m["signedChargeC"]=0.
    elif mutation=="negative_effective": m["signedChargeC"]=-m["signedChargeC"]
    elif mutation=="zero_swing": m["measuredAfterVoltageV"]=m["measuredBeforeVoltageV"]
    elif mutation=="wrong_edge": m["edge"]="rise"
    elif mutation=="bool_charge": m["signedChargeC"]=True
    elif mutation=="nan_voltage": m["measuredAfterVoltageV"]=float("nan")
    elif mutation=="unknown_sign": m["currentConvention"]="guess-abs"
    elif mutation=="missing_reference": del m["rawReferences"]["chargeMeasurement"]
    elif mutation=="missing_plateau": del m["rawReferences"]["beforePlateau"]
    elif mutation=="overlap_windows": m["afterWindowSeconds"]=[.5e-9,2e-9]
    else: m["rawReferences"]["waveform"]["sha256"]="not-a-hash"
    with pytest.raises(ValueError): capacitance_record_from_charge(m)


def test_capacitance_assembly_checks_prestate_and_no_manual_mismatch():
    c,r,_=fixture();spec=scoped_expected(c)
    caps={k:charge_fixture('rise' if m['state'][m['input']]==0 else 'fall')
          for k,m in spec.items() if m['category']=='capacitance'}
    assembled,provenance=assemble_capacitance_inputs(c,
        {k:v for k,v in r.items() if k not in caps},caps)
    assert assembled==r and set(provenance)==set(caps)
    key=next(iter(caps));bad=copy.deepcopy(caps)
    bad[key]=charge_fixture('fall' if caps[key]['edge']=='rise' else 'rise')
    with pytest.raises(ValueError): assemble_capacitance_inputs(c,r,bad)
    bad_records=copy.deepcopy(r);bad_records[key]['value']*=2
    with pytest.raises(ValueError): assemble_capacitance_inputs(c,bad_records,caps)

@pytest.mark.parametrize("kind",["rising_reset_dff","rising_set_dff"])
def test_prospective_inactive_scope_has_only_sensitized_timing_and_caps(kind):
    from sequential_bridge_contract import expected_metrics
    c,r,e=fixture(kind);spec=scoped_expected(c)
    constraint_ids={m['identity'] for m in spec.values() if m['category']=='constraint'}
    assert constraint_ids=={'setup_D_rise','setup_D_fall','hold_D_rise','hold_D_fall',
        'pulse_C_high','pulse_C_low'}
    assert {m['arc']['source'] for m in spec.values() if m['category']=='timing'}=={'C'}
    role=c['control']['role']
    assert {m['input'] for m in spec.values() if m['category']=='capacitance'}=={'D','C'}
    assert all(m['state'][role]==1 for m in spec.values() if m['category']=='capacitance')
    # The original full-mode contract is deliberately unchanged.
    full=expected_metrics(c,'full')
    assert len({m['identity'] for m in full.values() if m['category']=='constraint'})==9
    assert any(m['arc']['source']==role for m in full.values() if m['category']=='timing')
    result=emit(c,r,e);lib=result['liberty']
    assert 'timing_type : recovery_' not in lib and 'timing_type : removal_' not in lib
    assert 'timing_type : clear;' not in lib and 'timing_type : preset;' not in lib
    assert 'timing_type : setup_rising;' in lib and 'timing_type : hold_rising;' in lib
    assert 'timing_type : min_pulse_width;' in lib and 'timing_type : rising_edge;' in lib
    control_body=next(body for match,body in brace_blocks(lib,r'\bpin\s*\(\s*(CTL)\s*\)\s*\{'))
    assert 'capacitance :' not in control_body and 'timing ()' not in control_body
    assert result['requiresActualBothBranchInactiveProof'] is True
    assert result['eligibleForFlow'] is False and result['artifactAuthentication'] is False

def test_normal_scope_does_not_accept_legacy_async_extra_metrics():
    from sequential_bridge_contract import expected_metrics
    c,r,e=fixture()
    full=expected_metrics(c,'full')
    extra=next(k for k,m in full.items() if m['category']=='constraint' and m['arc']['kind']=='recovery')
    r[extra]={'value':1e-12,'unit':'s'}
    with pytest.raises(ValueError,match='missing or extra'):emit(c,r,e)
