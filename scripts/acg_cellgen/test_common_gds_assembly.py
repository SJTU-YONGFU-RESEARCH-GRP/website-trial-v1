"""Host-only binary-preservation tests; synthetic inputs are never qualified cells."""
import struct,json
from decimal import Decimal
import pytest
from common_gds_assembly import records,scale_structure,references,parse

def record(kind,dtype,payload=b""):
    if len(payload)%2:payload+=b"\0"
    return struct.pack(">HBB",len(payload)+4,kind,dtype)+payload

def test_fractional_nm_text_and_properties_preserved():
    # One 0.25nm coordinate: factor=1 must remain exactly one, never rounded to1nm.
    raw=record(25,6,b"A\0")+record(16,3,struct.pack(">ii",1,-7))+record(43,2,b"\0\1")+record(44,6,b"net=VSS\0")
    assert scale_structure(raw,1)==raw
    scaled=list(records(scale_structure(raw,4)))
    assert struct.unpack(">ii",scaled[1][2][4:])==(4,-28)
    assert scaled[0][2]+scaled[2][2]+scaled[3][2]==b"".join([r[2] for i,r in enumerate(records(raw)) if i!=1])

def test_width_extensions_and_array_coordinates_scale_exactly():
    raw=b"".join(record(k,3,struct.pack(">i",-15)) for k in (15,48,49))
    assert all(struct.unpack(">i",r[2][4:])==(-60,) for r in records(scale_structure(raw,4)))
    assert references(record(18,6,b"child\0"))=={"child"}

def test_scaling_rejects_overflow_and_invalid_coordinate_type():
    with pytest.raises(ValueError,match="overflow"):scale_structure(record(16,3,struct.pack(">i",2**30)),4)
    with pytest.raises(ValueError,match="coordinate record"):scale_structure(record(16,2,b"\0\1"),4)
    with pytest.raises(ValueError,match="truncated"):list(records(b"x"))


UNITS=bytes.fromhex("3e10624dd2f1a9fc39112e0be826d695")
def library(name,point=1,child=None):
    cell=record(5,2,b"\0"*24)+record(6,6,name.encode()+b"\0")
    if child:cell+=record(18,6,child.encode()+b"\0")
    cell+=record(16,3,struct.pack(">ii",point,point))+record(7,0)
    return record(0,2,b"\0\x03")+record(1,2,b"\0"*24)+record(2,6,b"lib\0")+record(3,5,UNITS)+cell+record(4,0)

@pytest.mark.parametrize("case",("conflict","closure","dangling","okay"))
def test_actual_assembler_guards_and_preserves_structures(tmp_path,monkeypatch,case):
    import common_gds_assembly as module
    import hashlib
    def ref(path):return {"path":str(path),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
    a=tmp_path/"a.gds";a.write_bytes(library("master",child="absent" if case=="dangling" else None))
    b=tmp_path/"b.gds";b.write_bytes(library("master",point=2 if case=="conflict" else 1,child="absent" if case=="dangling" else None))
    inputs=[{"branch":"treatment","role":"selected","gds":ref(p)} for p in (a,b)]
    required={"reference":[],"treatment":["missing" if case=="closure" else "master"]}
    monkeypatch.setattr(module,"prepare_inputs",lambda request:(inputs,required))
    out=tmp_path/"common.gds"
    if case!="okay":
        with pytest.raises(ValueError,match={"conflict":"conflicting duplicate","closure":"closure missing","dangling":"dangling"}[case]):module.assemble({"missingRoles":[]},out)
        assert not out.exists()
    else:
        result=module.assemble({"missingRoles":[]},out)
        assert result["cellCount"]==1
        assert parse(out.read_bytes())[1]==parse(a.read_bytes())[1]

@pytest.mark.parametrize('failure',('spawn','timeout','signal'))
def test_prepare_cleans_exact_owned_group_and_never_publishes_failed_cache(tmp_path,monkeypatch,failure):
    import common_gds_run as prepare
    import subprocess
    request={'tool':{'path':'/not-run'}}
    request_ref={'path':'/request','sha256':'0'*64};owner_ref={'path':'/go','sha256':'1'*64}
    go={'schemaVersion':'acg.common-gds-owner-go.v1','request':request_ref,'operation':'merge-and-audit-common-gds','wallSeconds':30,'threads':1}
    monkeypatch.setattr(prepare,'load_request',lambda ref:request)
    monkeypatch.setattr(prepare,'assemble',lambda req,out:{'bundle':{'path':str(out),'sha256':'2'*64},'cellCount':1})
    monkeypatch.setattr(prepare,'read_json',lambda ref:go)
    monkeypatch.setattr(prepare.signal,'signal',lambda *args:None)
    monkeypatch.setattr(prepare.signal,'pthread_sigmask',lambda *args:set())
    kills=[]
    def kill(group,sig):
        kills.append((group,sig))
        if sig==0:raise ProcessLookupError()
    monkeypatch.setattr(prepare.os,'killpg',kill)
    class Child:
        pid=7654321
        calls=0
        def wait(self,timeout):
            self.calls+=1
            if self.calls==1:
                if failure=='signal':raise prepare.Cancelled('injected signal')
                raise subprocess.TimeoutExpired('not-run',timeout)
            return -9
    def spawn(*args,**kwargs):
        if failure=='spawn':raise OSError('injected spawn failure')
        return Child()
    monkeypatch.setattr(prepare.subprocess,'Popen',spawn)
    out=tmp_path/'attempt'
    with pytest.raises(ValueError,match='preparation failed'):prepare.execute(request_ref,owner_ref,out)
    completion=json.loads((out/'completion.json').read_text())
    assert completion['error'] and completion['cleanup']['groupEmpty']
    assert not completion['published'] and not (out/'registry.json').exists()
    if failure!='spawn':assert kills==[(7654321,prepare.signal.SIGKILL),(7654321,0)]


def test_reused_physical_union_filter_excludes_text_retains_conductors(monkeypatch):
    import sys,types
    from latch_row_pair import polygon_region
    iterator=types.SimpleNamespace(shape_flags=0)
    cell=types.SimpleNamespace(begin_shapes_rec=lambda layer:iterator)
    shapes=types.SimpleNamespace(SBoxes=1,SPolygons=2,SPaths=4,STexts=8)
    monkeypatch.setitem(sys.modules,'pya',types.SimpleNamespace(Shapes=shapes,Region=lambda it:it.shape_flags))
    assert polygon_region(cell,0)==7
    assert not (iterator.shape_flags & shapes.STexts)
