import copy
import json
import pytest
from scoped_mapped_verilog_v1 import emit

def fixture():
    reset="sky130_fd_sc_hd__dfrtp_1"; setff="sky130_fd_sc_hd__dfstp_1"
    ports={"rst_ni":{"direction":"input","bits":[3]},
        "d":{"direction":"input","bits":[5,6],"offset":2,"upto":1},
        "q":{"direction":"output","bits":[7,8]}}
    cells={"$odd:reset[0]":{"type":reset,"parameters":{},
        "connections":{"RESET_B":[3],"D":[5],"Q":[7]}},
        "$scope":{"type":"$scopeinfo"},
        "set!":{"type":setff,"parameters":{},
        "connections":{"SET_B":["1"],"D":[6],"Q":[8]}}}
    mapped={"modules":{"ibex_top":{"ports":ports,"cells":cells}}}
    mapping={reset:{"master":reset,"pins":{"RESET_B":"RESET_B","D":"D","Q":"Q"}},
        setff:{"master":setff,"pins":{"SET_B":"SET_B","D":"D","Q":"Q"}}}
    other=copy.deepcopy(mapping)
    other[reset]={"master":"research_reset","pins":{"RESET_B":"RN","D":"D","Q":"Q"}}
    other[setff]={"master":"research_set","pins":{"SET_B":"SN","D":"D","Q":"Q"}}
    request={"top":"ibex_top","branches":{"reference":{"mapping":mapping},
        "treatment":{"mapping":other}}}
    return mapped,request

def test_exact_source_bijection_and_bus_bit_order():
    m,r=fixture(); v,ids,records=emit(json.dumps(m),r,"reference")
    assert [x["instance"] for x in ids]==["mapped_0","mapped_1"]
    assert [x["sourceInstance"] for x in ids]==["$odd:reset[0]","set!"]
    assert [x["instance"] for x in records]==["mapped_0","mapped_1"]
    assert "input [2:3] \\d ;" in v
    assert "assign n_5 = \\d [3];" in v and "assign n_6 = \\d [2];" in v
    assert "assign \\q [0] = n_7;" in v and "assign \\q [1] = n_8;" in v
    assert ids[0]["pins"]=={"RESET_B":3,"D":5,"Q":7}
    assert ids[1]["pins"]["SET_B"]=="1"

def test_branch_mapping_exact_not_heuristic():
    m,r=fixture(); v,ids,records=emit(json.dumps(m),r,"treatment")
    assert "\\research_reset \\mapped_0 " in v
    assert ".\\RN (n_3)" in v and ".\\SN (1'b1)" in v
    assert {x["asyncPin"] for x in records}=={"RN","SN"}
    cells=m["modules"]["ibex_top"]["cells"]
    m["modules"]["ibex_top"]["cells"]=dict(reversed(list(cells.items())))
    _,ids,_=emit(json.dumps(m),r,"treatment")
    assert ids[0]["sourceInstance"]=="set!" and ids[0]["instance"]=="mapped_0"

@pytest.mark.parametrize("mode",["missing","duplicate","unknown","unsafe","inout"])
def test_no_partial_or_guessed_mapping(mode):
    m,r=fixture(); mp=r["branches"]["reference"]["mapping"]
    typ=next(iter(mp))
    if mode=="missing": del mp[typ]["pins"]["D"]
    if mode=="duplicate": mp[typ]["pins"]["D"]="Q"
    if mode=="unknown": m["modules"]["ibex_top"]["cells"]["set!"]["connections"]["D"]=["x"]
    if mode=="unsafe": mp[typ]["master"]="bad master"
    if mode=="inout": m["modules"]["ibex_top"]["ports"]["d"]["direction"]="inout"
    with pytest.raises(ValueError): emit(json.dumps(m),r,"reference")
