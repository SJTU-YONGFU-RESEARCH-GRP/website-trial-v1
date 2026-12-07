"""Bounded scoped activity integration; actual consumer readback is mandatory.

This module never authenticates or admits a library. It verifies shared policy
files and emits a fail-closed hook against the actual linked consumer graph.
"""
import json
import re
from support_role_resolver import lib_groups
from pathlib import Path
from scoped_async_operation_v1 import (POLICY, FF, digest, file_ref, load_ref,
    connectivity, render_tcl, verify_readback)
KIND="scoped-async-inactive-v1"
HELPERS=("scoped_async_runtime_v1.py","scoped_async_operation_v1.py","support_role_resolver.py")
SDC_SUFFIX="\n# Shared scoped normal-operation mode; startup excluded.\nset_case_analysis 1 [get_ports rst_ni]\n"

def checked_text(ref):
    if type(ref) is not dict or set(ref)!={"path","sha256"} or file_ref(ref["path"])!=ref:
        raise ValueError("changed exact policy/source reference")
    return Path(ref["path"]).read_text()

def policy_payload(request_ref, helpers):
    request=load_ref(request_ref);mapped=load_ref(request["mapped"])
    base=checked_text(request["sdc"])
    if "set_case_analysis" in base or "set_logic_" in base:
        raise ValueError("base SDC case assumptions unsupported")
    branches={}
    for branch in ("reference","treatment"):
        records=connectivity(mapped,request,branch)
        masters={}
        for r in records:
            entry=masters.setdefault(r["master"],dict(pin=r["asyncPin"],count=0))
            if entry["pin"]!=r["asyncPin"]:raise ValueError("ambiguous master control")
            entry["count"]+=1
        branches[branch]=masters
    return dict(schema="acg.scoped-async-runtime-policy.v1",policy=dict(POLICY),
        sourceMapping=request_ref,mapped=request["mapped"],baseSdc=request["sdc"],
        branches=branches,helpers=helpers)

def library_catalog(text,data,branch):
    """Classify every library master; only explicitly mapped sequential kinds work."""
    mapping=load_ref(data["sourceMapping"])["branches"][branch]["mapping"]
    supported={}
    for source,control in FF.items():
        e=mapping[source];p=e["pins"]
        supported[e["master"]]=("ff",dict(
            clocked_on=p["CLK"],next_state=p["D"],
            **{("clear" if control=="RESET_B" else "preset"):"!"+p[control]}))
    e=mapping["sky130_fd_sc_hd__dlxtn_1"];p=e["pins"]
    supported[e["master"]]=("latch",dict(data_in=p["D"],enable="!"+p["GATE_N"]))
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*",v.lstrip("!"))
           for _,attrs in supported.values() for v in attrs.values()):
        raise ValueError("unsafe sequential pin identity")
    text=re.sub(r"/\*[\s\S]*?\*/|//[^\n]*"," ",text)
    catalog={}
    for name,body in lib_groups(text,"cell").items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*",name):
            raise ValueError("unsafe library master identity")
        groups=re.findall(r'\b(ff|latch)\s*\([^)]*\)\s*\{([^{}]*)\}',body)
        sequential=bool(re.search(r'\b(?:ff|latch|statetable|ff_bank|latch_bank)\s*\(',body))
        catalog[name]="unsupported-sequential" if sequential else "combinational"
        if name not in supported:continue
        kind,expected=supported[name]
        if len(groups)!=1 or groups[0][0]!=kind:
            raise ValueError("mapped sequential kind differs")
        pairs=re.findall(r'\b([a-z_]+)\s*:\s*"([^"]*)"\s*;',groups[0][1])
        attrs=dict(pairs)
        if len(attrs)!=len(pairs) or attrs!=expected:raise ValueError("mapped sequential control semantics differ")
        catalog[name]="async-ff" if kind=="ff" else "negative-latch"
    if set(supported)-set(catalog):raise ValueError("selected sequential master absent")
    return catalog

def validate(manifest):
    activity=manifest["activity"]
    if type(activity) is not dict or set(activity)!={"kind","policy"} or activity["kind"]!=KIND:
        raise ValueError("explicit scoped activity required")
    data=json.loads(checked_text(activity["policy"]))
    if type(data) is not dict or set(data)!={"schema","policy","sourceMapping","mapped","baseSdc","branches","helpers"}:
        raise ValueError("invalid common scoped policy")
    helpers=data["helpers"]
    root=Path(__file__).resolve().parent
    if not isinstance(helpers,list) or len(helpers)!=len(HELPERS):
        raise ValueError("complete scoped helper closure required")
    for ref,name in zip(helpers,HELPERS):
        if Path(ref["path"]).resolve()!=root/name:
            raise ValueError("scoped helper import layout differs")
        checked_text(ref)
    expected=policy_payload(data["sourceMapping"],helpers)
    if data!=expected:raise ValueError("policy differs from exact mapped source semantics")
    branch=manifest["branch"]
    if branch not in ("reference","treatment"):raise ValueError("unknown branch")
    if checked_text(manifest["renderedSdc"])!=checked_text(data["baseSdc"])+SDC_SUFFIX:
        raise ValueError("scoped SDC must be same exact shared base plus rst_ni case")
    masters={m:dict(pin=e["pin"]) for m,e in data["branches"][branch].items()}
    library_refs=manifest["closureAudit"]["customLibertyFiles"]
    if len(library_refs)!=1 or library_refs[0]["sha256"]!=manifest["selectedLibertySha256"]:
        raise ValueError("one exact selected Liberty required")
    catalog=library_catalog(checked_text(library_refs[0]),data,branch)
    return dict(policy=data,policyRef=activity["policy"],policyDigest=digest(data),
        masters=masters,catalog=catalog,selectedLiberty=library_refs[0],kind=KIND,
        fullAsyncModeAvailable=False,waveformCorrelationProven=False)

def hook(report):
    # Derive inventory from the actual linked graph, including legitimate
    # resizing/optimization changes. Source counts are diagnostic metadata only.
    discovery=["set acg_expected [dict create]","set acg_master_counts [dict create]",
        "set acg_library_catalog [dict create]", "set acg_seq [dict create]"]
    for master,kind in sorted(report["catalog"].items()):
        discovery.append("dict set acg_library_catalog {%s} {%s}"%(master,kind))
    for master,entry in sorted(report["masters"].items()):
        discovery += ["dict set acg_master_counts {%s} [list {%s} %d]"%
            (master,entry["pin"],0)]
    discovery += ["""set acg_actual_counts [dict create]
foreach cell [get_cells -hierarchical *] {
  set master [get_property $cell ref_name]
  if {![dict exists $acg_library_catalog $master]} {error "actual master absent from selected Liberty catalog"}
  set kind [dict get $acg_library_catalog $master]
  if {$kind eq "unsupported-sequential"} {error "unknown sequential master/control"}
  set name [get_property $cell full_name]
  if {$kind ne "combinational"} {
    if {[dict exists $acg_seq $name]} {error "duplicate sequential instance"}
    dict set acg_seq $name [list $master $kind]
  }
  if {$kind ne "async-ff"} {continue}
  if {![dict exists $acg_master_counts $master]} {error "undeclared actual async master"}
  lassign [dict get $acg_master_counts $master] pin unused_count
  if {[dict exists $acg_expected $name]} {error "duplicate actual FF name"}
  dict set acg_expected $name [list $master $pin]
  dict incr acg_actual_counts $master
}
"""]
    # Reuse the already tested actual-logic-before-activity hook, replacing only
    # static-name discovery. Master/pin strings come from strict source identities.
    records=[dict(instance="unused",master=m,asyncPin=e["pin"]) for m,e in report["masters"].items()]
    script=render_tcl(records,report["policyDigest"])
    start=script.index("set acg_expected [dict create]")
    end=script.index("set acg_masters {}",start)
    script=script[:start]+"\n".join(discovery)+"\n"+script[end:]
    inventory="""puts "ACG_SEQ_COUNT [dict size $acg_seq]"
foreach name [lsort [dict keys $acg_seq]] {
  lassign [dict get $acg_seq $name] master kind
  puts [join [list ACG_SEQ [acg_hex $name] [acg_hex $master] $kind] "\\t"]
}
"""
    return script.replace('puts "ACG_SCOPE_END ',inventory+'puts "ACG_SCOPE_END ')

def readback(text, report):
    # Authenticate by exact real master/pin/count inventory, then reuse strict
    # marker, finite constant logic and density/duty checker on actual names.
    rows=[];counts={};seq={};headers=[]
    for line in text.splitlines():
        if line.startswith("ACG_SEQ_COUNT "):
            headers.append(int(line.split()[1]))
        if line.startswith("ACG_SEQ\t"):
            fields=line.split("\t")
            if len(fields)!=4:raise ValueError("malformed sequential inventory")
            name,master=(bytes.fromhex(v).decode() for v in fields[1:3])
            kind=fields[3]
            if name in seq or report["catalog"].get(master)!=kind or kind not in ("async-ff","negative-latch"):
                raise ValueError("unknown/duplicate sequential inventory")
            seq[name]=(master,kind)
        if not line.startswith("ACG_ASYNC\t"):continue
        fields=line.split("\t")
        if len(fields)!=8:raise ValueError("malformed actual graph readback")
        name,master,pin=(bytes.fromhex(v).decode() for v in fields[1:4])
        entry=report["masters"].get(master)
        if not entry or entry["pin"]!=pin:raise ValueError("unexpected actual async interface")
        rows.append(dict(instance=name,master=master,asyncPin=pin))
        counts[master]=counts.get(master,0)+1
    if headers!=[len(seq)] or {r["instance"] for r in rows}!={n for n,(_,k) in seq.items() if k=="async-ff"}:
        raise ValueError("incomplete actual sequential graph readback")
    if any(seq[r["instance"]][0]!=r["master"] for r in rows):
        raise ValueError("actual sequential master differs")
    result=verify_readback(text,rows,report["policyDigest"])
    return dict(result,scope=POLICY["mode"],actualGraphInstances=rows,actualMasterCounts=counts,
        actualSequentialInventory=seq,
        commonPolicy=report["policyRef"],fullAsyncModeAvailable=False)

def recheck(manifest,report):
    if validate(manifest)!=report:raise ValueError("scoped policy changed during flow")

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--check-json",required=True)
    args=parser.parse_args()
    report=validate(json.loads(args.check_json))
    print(json.dumps(dict(kind=report["kind"],policyDigest=report["policyDigest"],
        fullAsyncModeAvailable=False,waveformCorrelationProven=False)))
