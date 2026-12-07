"""Exact JSON-to-branch Verilog identity adapter for scoped diagnostics.

The instance identity is the same mapped_<iteration index> used by the physical
bringup consumer, derived from the same validated cell dictionary; no matching
of independently renamed Yosys Verilog is attempted.
"""
import json
import re
from physical_bringup_prepare import mapped_module
from scoped_async_operation_v1 import connectivity

def ident(value):
    if not isinstance(value,str) or not value or any(c.isspace() for c in value):
        raise ValueError("unsupported Verilog identifier")
    return "\\"+value+" "

def emit(raw, request, branch):
    m=mapped_module(raw,request["top"])
    mapping=request["branches"][branch]["mapping"]
    types={c["type"] for c in m["cells"].values()}
    if set(mapping)!=types: raise ValueError("exact primitive mapping required")
    source_records={r["instance"]:r for r in connectivity(
        {"modules":{request["top"]:m}},request,branch)}
    wires=set()
    for p in m["ports"].values(): wires.update(b for b in p["bits"] if type(b) is int)
    for c in m["cells"].values():
        for bits in c["connections"].values(): wires.update(b for b in bits if type(b) is int)
    def net(bit):
        if type(bit) is int and bit>=0: return "n_"+str(bit)
        if type(bit) is str and bit in ("0","1"): return "1'b"+bit
        raise ValueError("unsupported net bit")
    lines=["// Exact mapped JSON derivation; diagnostic, no physical qualification.",
        "module "+ident(request["top"])+"("+", ".join(ident(p) for p in m["ports"])+");"]
    for name,p in m["ports"].items():
        if p["direction"] not in ("input","output"): raise ValueError("inout unsupported")
        bits=p["bits"]
        if not bits or type(p.get("offset",0)) is not int or type(p.get("upto",0)) is not int:
            raise ValueError("invalid port indexing")
        off=p.get("offset",0); upto=p.get("upto",0)
        if upto not in (0,1): raise ValueError("invalid upto")
        bus=len(bits)>1
        lo,hi=off,off+len(bits)-1
        rang=("[%d:%d] "%((lo,hi) if upto else (hi,lo))) if bus else ""
        lines.append(p["direction"]+" "+rang+ident(name)+";")
    lines.extend("wire n_%d;"%b for b in sorted(wires))
    for name,p in m["ports"].items():
        for i,b in enumerate(p["bits"]):
            index=p.get("offset",0)+(len(p["bits"])-1-i if p.get("upto",0) else i)
            port=ident(name)+("[%d]"%index if len(p["bits"])>1 else "")
            if p["direction"]=="input":
                if type(b) is not int: raise ValueError("input constant unsupported")
                lines.append("assign "+net(b)+" = "+port+";")
            else: lines.append("assign "+port+" = "+net(b)+";")
    identities=[]; records=[]
    for i,(source,c) in enumerate(m["cells"].items()):
        entry=mapping[c["type"]]; target=entry["pins"]
        if set(target)!=set(c["connections"]) or len(set(target.values()))!=len(target):
            raise ValueError("exact injective signal pin mapping required")
        emitted="mapped_"+str(i)
        pins=", ".join("."+ident(target[p])+"("+net(bits[0])+")"
            for p,bits in c["connections"].items())
        lines.append(ident(entry["master"])+ident(emitted)+"("+pins+");")
        identities.append(dict(sourceInstance=source,instance=emitted,
            sourceType=c["type"],master=entry["master"],
            pins={target[p]:bits[0] for p,bits in c["connections"].items()}))
        if source in source_records:
            records.append(dict(source_records[source],sourceInstance=source,instance=emitted))
    lines.append("endmodule")
    return "\n".join(lines)+"\n",identities,records
