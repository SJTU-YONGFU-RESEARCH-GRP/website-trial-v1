"""Exact integer-grid GDS superset assembly; no admission or physics qualification."""
import argparse,hashlib,json,struct
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from physical_bringup_prepare import checked,gds_names

COORDINATES={15,16,48,49}  # WIDTH, XY, BGNEXTN, ENDEXTN

def records(data):
    pos=0
    while pos<len(data):
        if pos+4>len(data):raise ValueError("truncated GDS record")
        size,kind,dtype=struct.unpack(">HBB",data[pos:pos+4])
        if size<4 or size%2 or pos+size>len(data):raise ValueError("invalid GDS record length")
        yield kind,dtype,data[pos:pos+size]
        pos+=size

def real8(raw):
    if len(raw)!=8:raise ValueError("invalid GDS real")
    if not any(raw):return Fraction(0)
    return (-1 if raw[0]&128 else 1)*Fraction(int.from_bytes(raw[1:],"big"),2**56)*Fraction(16)**((raw[0]&127)-64)

def sha(data):return hashlib.sha256(data).hexdigest()

def parse(data):
    gds_names(data)  # Reuse the existing strict structure-name/ENDLIB parser.
    head=[];cells={};current=None;name=None;unit=None
    for kind,dtype,raw in records(data):
        if kind==5:
            if current is not None:raise ValueError("nested GDS structure")
            current=[];name=None
        if current is not None:
            current.append(raw)
            if kind==6:name=raw[4:].rstrip(b"\0").decode("ascii")
            if kind==7:
                if name is None or name in cells:raise ValueError("missing or duplicate structure name")
                cells[name]=b"".join(current);current=None
        elif kind!=4:head.append(raw)
        if kind==3:
            if unit is not None or dtype!=5 or len(raw)!=20:raise ValueError("invalid UNITS")
            unit=raw[4:]
    if [r[2] for r in head]!=[0,1,2,3] or current is not None:raise ValueError("unsupported library-level records")
    if unit is None:raise ValueError("missing UNITS")
    # GDS REAL8 approximates decimal units. Admit only these two observed nominal grids.
    meters=Decimal(real8(unit[8:]).numerator)/Decimal(real8(unit[8:]).denominator)
    grids=[x for x in (Decimal("0.00025"),Decimal("0.001")) if abs(meters-x/Decimal(1000000))<Decimal("1e-24")]
    if len(grids)!=1:raise ValueError("unsupported nominal source grid")
    return head,cells,grids[0],unit

def scale_structure(data,factor):
    result=[]
    for kind,dtype,raw in records(data):
        if kind in COORDINATES:
            if dtype!=3 or (len(raw)-4)%4:raise ValueError("invalid coordinate record")
            values=struct.unpack(">"+"i"*((len(raw)-4)//4),raw[4:])
            scaled=[v*factor for v in values]
            if any(v < -2147483648 or v>2147483647 for v in scaled):raise ValueError("coordinate overflow")
            raw=raw[:4]+struct.pack(">"+"i"*len(scaled),*scaled)
        result.append(raw)
    return b"".join(result)

def references(data):
    return {raw[4:].rstrip(b"\0").decode("ascii") for kind,dtype,raw in records(data) if kind==18}

def prepare_inputs(request):
    if set(request)!={"schemaVersion","bringup","additionalSources","missingRoles","sources"} or request["schemaVersion"]!="acg.common-gds-assembly.request.v1":raise ValueError("invalid assembly request")
    expected={Path(__file__).resolve().with_name(name) for name in ("common_gds_assembly.py","common_gds_audit.py","physical_bringup_prepare.py","support_role_resolver.py","latch_row_pair.py")}
    if {Path(ref["path"]).resolve() for ref in request["sources"]}!=expected:raise ValueError("assembly source closure incomplete")
    for ref in request["sources"]:checked(ref)
    bringup=json.loads(checked(request["bringup"]))
    inputs=[];required={}
    for branch in ("reference","treatment"):
        spec=bringup["branches"][branch]
        required[branch]=sorted({x["master"] for x in spec["mapping"].values()}|{x["master"] for providers in spec["support"].values() for x in providers})
        inputs.extend({"branch":branch,"role":"selected","gds":ref} for ref in bringup["gdsSources"][branch])
    for item in request["additionalSources"]:
        if set(item)!={"branch","role","gds","lef","limitation"} or item["branch"]!="treatment" or item["role"]!="available-support-unselected":raise ValueError("invalid extra support source")
        checked(item["lef"])
    inputs.extend(request["additionalSources"])
    return inputs,required

def assemble(request,output):
    inputs,required=prepare_inputs(request);catalog={};owners={};grids=[];header=None;common_unit=None;source_inventory=[]
    for item in inputs:
        raw=checked(item["gds"]);head,cells,grid,units=parse(raw);factor=int(grid/Decimal("0.00025"))
        grids.append(grid)
        if grid==Decimal("0.00025"):common_unit=units
        if header is None:header=head
        for name,data in cells.items():
            converted=scale_structure(data,factor)
            if name in catalog and catalog[name]!=converted:raise ValueError("conflicting duplicate master: "+name)
            catalog[name]=converted;owners.setdefault(name,[]).append(item["gds"])
        source_inventory.append(dict(item,sourceDbuUm=str(grid),integerScale=factor,masters=sorted(cells)))
    if common_unit is None:raise ValueError("an authoritative 0.25nm input unit is required")
    for name,data in catalog.items():
        missing=references(data)-set(catalog)
        if missing:raise ValueError("dangling hierarchy references: "+name+":"+str(sorted(missing)))
    for branch,names in required.items():
        if not set(names)<=set(catalog):raise ValueError("selected master closure missing: "+branch)
    merged=b"".join(header[:3])+struct.pack(">HBB",20,3,5)+common_unit+b"".join(catalog[n] for n in sorted(catalog))+b"\x00\x04\x04\x00"
    _,readback,grid,_=parse(merged)
    if readback!=catalog or grid!=Decimal("0.00025"):raise ValueError("exact output structure mismatch")
    output=Path(output)
    with output.open("xb") as stream:stream.write(merged)
    return {"schemaVersion":"acg.common-gds-assembly.evidence.v1","bundle":{"path":str(output),"sha256":sha(merged)},"dbuUm":"0.00025","sourceInventory":source_inventory,"requiredMasters":required,"cellCount":len(catalog),"structureRecordHashes":{n:sha(d) for n,d in catalog.items()},"missingRoles":request["missingRoles"],"qualification":"Geometry superset only; no admission or support-role qualification."}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--request",required=True);parser.add_argument("--request-sha256",required=True)
    parser.add_argument("--output",required=True);parser.add_argument("--evidence",required=True)
    args=parser.parse_args();request=json.loads(checked({"path":args.request,"sha256":args.request_sha256}))
    evidence=assemble(request,args.output)
    # Rehash complete source bindings immediately before publishing evidence.
    inputs,_=prepare_inputs(request)
    for item in inputs:checked(item["gds"])
    with Path(args.evidence).open("x") as stream:json.dump(evidence,stream,indent=2);stream.write("\n")
if __name__=="__main__":main()
