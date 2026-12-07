import json,copy
from pathlib import Path
import pytest
import repaired_area_floorplan_stage_v2 as m

def lease(tmp_path):
    req={'path':'/request.json','sha256':'a'*64};out=tmp_path/'actual'
    value=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-area-floorplan-v1',plan=req,planSha256=req['sha256'],output=str(out.resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[60,60],cleanupSecondsPerCall=3,wallSeconds=300,maxSeconds=300,noRetry=True,cpu=10)
    return req,out,value

def test_exact_owner_lease_and_affinity(tmp_path):
    req,out,l=lease(tmp_path);p=tmp_path/'lease.json';p.write_text(json.dumps(l))
    assert m.verify_lease(req,m.ref(p),out,{10})==l

@pytest.mark.parametrize('key,value',[('planSha256','b'*64),('task','other'),('output','/wrong'),('threads',2),('serialCalls',1),('nativeSecondsPerCall',[600,600]),('cleanupSecondsPerCall',4),('wallSeconds',301),('noRetry',False),('cpu',True)])
def test_wrong_lease_is_not_native_permission(tmp_path,key,value):
    req,out,l=lease(tmp_path);l[key]=value;p=tmp_path/'lease.json';p.write_text(json.dumps(l))
    with pytest.raises(ValueError):m.verify_lease(req,m.ref(p),out,{10})

def test_wrong_affinity(tmp_path):
    req,out,l=lease(tmp_path);p=tmp_path/'lease.json';p.write_text(json.dumps(l))
    with pytest.raises(ValueError):m.verify_lease(req,m.ref(p),out,{10,11})

@pytest.mark.parametrize('process',[{},dict(argv=['wrong'],exitCode=0,groupAbsent=True,liveMembers=[]),dict(exitCode=1),dict(groupAbsent=False)])
def test_forged_process_never_reads_output(tmp_path,process):
    req={'openroad':{'path':'/or'},'source':{'path':'/source'}}
    with pytest.raises(ValueError):m.validate_stage(req,{'path':'/r','sha256':'a'*64},'reference',tmp_path,'',process)

def test_producer_contains_no_placement_or_reinsertion_commands():
    source=Path(m.__file__).read_text()
    assert 'repair_design ' not in source and 'global_placement ' not in source and 'detailed_placement ' not in source
    assert 'audit_reservation(loaded' in source and 'serialized physical track/IO readback differs' in source


def test_installed_liberty_receiver_is_tech_not_design():
    import repaired_area_floorplan_tiny_v2 as tiny
    for module in (m,tiny):
        source=Path(module.__file__).read_text()
        assert 'tech.readLiberty(' in source and 'design.readLiberty(' not in source
