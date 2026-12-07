import copy
import pytest
from scoped_async_operation_v1 import (
    POLICY, FF, connectivity, digest, render_tcl, verify_readback)

def fixture():
    types=list(FF)
    mapped={"modules":{"ibex_top":{
        "ports":{"rst_ni":{"direction":"input","bits":[3]}},
        "cells":{
            "$reset[0]":{"type":types[0],"connections":{"RESET_B":[3]}},
            "reset_tie":{"type":types[0],"connections":{"RESET_B":["1"]}},
            "set":{"type":types[1],"connections":{"SET_B":[3]}}}}}}
    mapping={t:{"master":t,"pins":{p:p}} for t,p in FF.items()}
    treatment=copy.deepcopy(mapping)
    treatment[types[0]]={"master":"research_reset","pins":{"RESET_B":"RN"}}
    treatment[types[1]]={"master":"research_set","pins":{"SET_B":"SN"}}
    request={"top":"ibex_top","branches":{"reference":{"mapping":mapping},
        "treatment":{"mapping":treatment}}}
    return mapped,request

def text(records,pd):
    out=["ACG_SCOPE_BEGIN "+pd]
    for r in records:
        out.append("\t".join(["ACG_ASYNC"]+[r[k].encode().hex()
            for k in ("instance","master","asyncPin")]+["1","0.00000e+00","1.000","user"]))
    return "\n".join(out+["ACG_SCOPE_END "+pd])

def test_real_topology_rules_and_renamed_control_ports():
    mapped,request=fixture()
    a=connectivity(mapped,request,"reference")
    b=connectivity(mapped,request,"treatment")
    assert [x["origin"] for x in a].count("rst_ni")==2
    assert [x["origin"] for x in a].count("literal-high")==1
    assert {x["asyncPin"] for x in b}=={"RN","SN"}
    assert {x["instance"] for x in a}=={x["instance"] for x in b}

@pytest.mark.parametrize("bad",[[2],["0"],["x"],[],[3,3],[True]])
def test_no_guessed_cones_unknowns_active_or_multibit(bad):
    mapped,request=fixture()
    mapped["modules"]["ibex_top"]["cells"]["$reset[0]"]["connections"]["RESET_B"]=bad
    with pytest.raises(ValueError): connectivity(mapped,request,"reference")

def test_rst_must_be_actual_scalar_input():
    mapped,request=fixture()
    mapped["modules"]["ibex_top"]["ports"]["rst_ni"]["direction"]="output"
    with pytest.raises(ValueError): connectivity(mapped,request,"reference")

def test_control_master_alias_is_ambiguous():
    mapped,request=fixture()
    m=request["branches"]["reference"]["mapping"]
    m[list(FF)[1]]["master"]=list(FF)[0]
    with pytest.raises(ValueError): connectivity(mapped,request,"reference")

def test_escaping_not_tcl_substitution_and_proof_before_annotation():
    mapped,request=fixture()
    records=connectivity(mapped,request,"reference")
    script=render_tcl(records,digest(POLICY))
    assert "$reset[0]" not in script
    assert "$reset[0]".encode().hex() in script
    assert "unset_power_activity -global" in script
    assert not any(x.startswith("set_power_activity -global") for x in script.splitlines())
    assert script.index("sta::pin_sim_logic_value $pin")<script.index(
        "set_power_activity -pins [list $pin] -density 0 -duty 1")
    assert script.count("set_case_analysis")==1
    assert "per-pin case could hide connectivity" in script
    assert "unexpected selected FF" in script
    assert "selected FF inventory mismatch" in script

def test_complete_readback_does_not_authorize_flow():
    m,r=fixture();records=connectivity(m,r,"reference");pd=digest(POLICY)
    result=verify_readback(text(records,pd),records,pd)
    assert result["observedAsyncPins"]==3
    assert result["scopedReadbackSatisfied"]
    assert not result["eligibleForFlow"]
    assert not result["actualArtifactAuthentication"]
    assert not result["fullModeAvailable"]

@pytest.mark.parametrize("column,bad",[(4,"0"),(4,"X"),(5,"0.001"),(5,"nan"),
    (6,"0.5"),(6,"inf"),(7,"global"),(7,"unknown")])
def test_wrong_logic_activity_or_global_override(column,bad):
    m,r=fixture();records=connectivity(m,r,"reference");pd=digest(POLICY)
    lines=text(records,pd).splitlines();row=lines[1].split("\t");row[column]=bad
    lines[1]="\t".join(row)
    with pytest.raises(ValueError): verify_readback("\n".join(lines),records,pd)

@pytest.mark.parametrize("mutation",["missing","duplicate","master","pin","policy","incomplete"])
def test_inventory_and_completed_policy_binding(mutation):
    m,r=fixture();records=connectivity(m,r,"reference");pd=digest(POLICY)
    lines=text(records,pd).splitlines()
    if mutation=="missing": del lines[1]
    if mutation=="duplicate": lines.insert(1,lines[1])
    if mutation in ("master","pin"):
        row=lines[1].split("\t");row[2 if mutation=="master" else 3]="wrong".encode().hex()
        lines[1]="\t".join(row)
    if mutation=="policy": lines[-1]="ACG_SCOPE_END "+("a"*64)
    if mutation=="incomplete": lines.pop()
    with pytest.raises(ValueError): verify_readback("\n".join(lines),records,pd)
