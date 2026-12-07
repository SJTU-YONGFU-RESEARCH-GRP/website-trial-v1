import copy,json
from pathlib import Path
import pytest
import scoped_async_runtime_v1 as r
from test_scoped_async_operation_v1 import fixture,text

def make(tmp_path):
    mapped,request=fixture()
    for b in request["branches"].values():
        for t,e in b["mapping"].items():e["pins"].update(D="D",CLK="CLK")
        b["mapping"]["sky130_fd_sc_hd__dlxtn_1"]={"master":"latch","pins":{"D":"D","GATE_N":"GN"}}
    def put(name,value):
        p=tmp_path/name;p.write_text(value if isinstance(value,str) else json.dumps(value))
        return r.file_ref(p)
    request["mapped"]=put("mapped.json",mapped)
    request["sdc"]=put("base.sdc","create_clock -name clk -period 100 [get_ports clk_i]\n")
    req=put("mapping.json",request)
    helpers=[r.file_ref(Path(r.__file__).parent/n) for n in r.HELPERS]
    policy=r.policy_payload(req,helpers)
    lib=[]
    for t,e in request["branches"]["reference"]["mapping"].items():
        if t in r.FF:
            a="clear" if r.FF[t]=="RESET_B" else "preset";pin=e["pins"][r.FF[t]]
            body='ff (IQ,IQN) { clocked_on : "CLK"; next_state : "D"; '+a+' : "!'+pin+'"; }'
        else:body='latch (IQ,IQN) { data_in : "D"; enable : "!GN"; }'
        lib.append('cell ('+e["master"]+') {\n'+body+'\n}')
    libref=put("selected.lib","\n".join(lib)+"\ncell (INV) {\n}\n")
    manifest=dict(branch="reference",activity=dict(kind=r.KIND,policy=put("policy.json",policy)),
        renderedSdc=put("scoped.sdc",Path(request["sdc"]["path"]).read_text()+r.SDC_SUFFIX),
        closureAudit=dict(customLibertyFiles=[libref]),selectedLibertySha256=libref["sha256"])
    return manifest,policy,put

def test_exact_policy_and_dynamic_inventory(tmp_path):
    m,p,_=make(tmp_path);report=r.validate(m)
    assert "count" not in next(iter(report["masters"].values()))
    script=r.hook(report)
    assert "unknown sequential master/control" in script
    assert "dict size $acg_seq" in script
    assert "1936" not in script and "273" not in script
    assert script.count("set_case_analysis")==1
    assert not any(s.startswith("set_power_activity -global") for s in script.splitlines())

@pytest.mark.parametrize("change",["policy","sdc","source","helper","lib"])
def test_changed_trusted_inputs_fail(tmp_path,change):
    m,p,put=make(tmp_path)
    if change=="policy":
        p["policy"]["asyncDensity"]=0.1;m["activity"]["policy"]=put("bad.json",p)
    elif change=="sdc":m["renderedSdc"]=put("bad.sdc","set_case_analysis 1 [all_inputs]")
    elif change=="source":Path(p["mapped"]["path"]).write_text("{}")
    elif change=="helper":
        p["helpers"][0]={"path":"/tmp/not-the-helper","sha256":"0"*64}
        m["activity"]["policy"]=put("bad.json",p)
    else:Path(m["closureAudit"]["customLibertyFiles"][0]["path"]).write_text("changed")
    with pytest.raises((ValueError,FileNotFoundError)):r.validate(m)

@pytest.mark.parametrize("wrong",['clear : "RESET_B"','preset : "!RESET_B"','clocked_on : "!CLK"'])
def test_control_polarity_kind_cannot_be_substituted(tmp_path,wrong):
    m,p,_=make(tmp_path);ref=m["closureAudit"]["customLibertyFiles"][0]
    s=Path(ref["path"]).read_text()
    old='clocked_on : "CLK"' if "clocked_on" in wrong else 'clear : "!RESET_B"'
    with pytest.raises(ValueError):r.library_catalog(s.replace(old,wrong),p,"reference")

def test_unmapped_sequential_master_is_not_silently_combinational(tmp_path):
    m,p,_=make(tmp_path);s=Path(m["closureAudit"]["customLibertyFiles"][0]["path"]).read_text()
    catalog=r.library_catalog(s+'\ncell (OTHER_FF) {\nff (I,J) { next_state : "D"; }\n}',p,"reference")
    assert catalog["OTHER_FF"]=="unsupported-sequential"

def readback_fixture(report,n):
    master=next(iter(report["masters"]));pin=report["masters"][master]["pin"]
    records=[dict(instance="actual_%d"%i,master=master,asyncPin=pin) for i in range(n)]
    rows=text(records,report["policyDigest"]).splitlines()
    inventory=["ACG_SEQ_COUNT "+str(n)]
    inventory += ["\t".join(["ACG_SEQ",x["instance"].encode().hex(),master.encode().hex(),"async-ff"]) for x in records]
    return "\n".join(rows[:-1]+inventory+rows[-1:])

@pytest.mark.parametrize("n",[0,1,4])
def test_actual_postoptimization_counts_derived_not_source_frozen(tmp_path,n):
    m,_,_=make(tmp_path);report=r.validate(m)
    out=r.readback(readback_fixture(report,n),report)
    assert out["observedAsyncPins"]==n and not out["eligibleForFlow"]

@pytest.mark.parametrize("mutation",["missing","duplicate","unknown","active","global","inventory"])
def test_incomplete_or_unproven_actual_inventory_rejected(tmp_path,mutation):
    m,_,_=make(tmp_path);report=r.validate(m);s=readback_fixture(report,2)
    lines=s.splitlines()
    if mutation=="missing":lines=[l for l in lines if not l.startswith("ACG_ASYNC\t")][:]+[]
    if mutation=="duplicate":lines.insert(1,lines[1])
    if mutation in ("unknown","active","global"):
        x=lines[1].split("\t");x[2 if mutation=="unknown" else 4 if mutation=="active" else 7]=(
            "bad".encode().hex() if mutation=="unknown" else "0" if mutation=="active" else "global")
        lines[1]="\t".join(x)
    if mutation=="inventory":lines=[l.replace("ACG_SEQ_COUNT 2","ACG_SEQ_COUNT 1") for l in lines]
    with pytest.raises(ValueError):r.readback("\n".join(lines),report)

def test_recheck_catches_midflow_policy_change(tmp_path):
    m,p,put=make(tmp_path);report=r.validate(m)
    Path(p["baseSdc"]["path"]).write_text("changed")
    with pytest.raises(ValueError):r.recheck(m,report)

def test_paired_driver_uses_same_authoritative_policy(tmp_path):
    from paired_ibex import prepare_activity
    m,_,_=make(tmp_path)
    activity,report=prepare_activity(m)
    assert activity["policyDigest"]==report["policyDigest"]
    assert activity["assumptions"]=="Normal operation: reset/set inactive; startup excluded"
    assert "activity" not in activity
    m["activity"]={"kind":"global","activity":0.1,"duty":0.5,"label":"retained analytical activity"}
    legacy,report=prepare_activity(m)
    assert legacy==m["activity"] and report is None
