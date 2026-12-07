import copy
import json
from pathlib import Path
import pytest
import common_prects_data_repair_v3 as m


def test_structural_only_native_scope():
    source=Path(m.__file__).read_text()
    import inspect
    native=inspect.getsource(m.native)
    assert 'original = recheck(req,deep=False)' in native
    assert 'activity.hook' not in native
    assert "'observe'" not in native
    assert "electricalObservation='UNAVAILABLE_UNTIL_FRESH_CTS_CASE_ACTIVITY_RESTORE'" in native
    assert m.BOUNDS['nativeSecondsPerCall']==[900,180,900]


def test_reference_exact_recovery_only(tmp_path):
    cp=tmp_path/'checkpoint';cp.write_text('exact')
    result={'checkpoint':m.ref(cp),'branch':'reference'}
    result_path=tmp_path/'result';result_path.write_text(json.dumps(result))
    plan_path=tmp_path/'plan';plan_path.write_text(json.dumps({'checkpoint':m.ref(cp)}))
    receipt_path=tmp_path/'receipt';receipt_path.write_text('{}')
    req={'recoveryReceipt':m.ref(receipt_path),'recoveredResult':m.ref(result_path),'recoveryPlan':m.ref(plan_path)}
    req_path=tmp_path/'req';req_path.write_text(json.dumps(req))
    assert m.insertion_input(m.ref(req_path),'reference',m.ref(receipt_path))==result
    with pytest.raises(ValueError,match='recovery seal'):m.insertion_input(m.ref(req_path),'reference',m.ref(result_path))
    result['checkpoint']=m.ref(result_path);result_path.write_text(json.dumps(result))
    req['recoveredResult']=m.ref(result_path);req_path.write_text(json.dumps(req))
    with pytest.raises(ValueError,match='checkpoint'):m.insertion_input(m.ref(req_path),'reference',m.ref(receipt_path))


def lease_fixture(tmp_path):
    req={'path':'/exact/request','sha256':'a'*64}
    lease=dict(schemaVersion='acg.scheduler.allocation.v1',task='common-prects-data-repair-v3',
        plan=req,planSha256=req['sha256'],output=str(tmp_path.resolve()),threads=1,
        serialCalls=3,nativeSecondsPerCall=[900,180,900],cleanupSecondsPerCall=3,
        wallSeconds=2400,maxSeconds=2400,noRetry=True,cpu=10)
    return req,lease


@pytest.mark.parametrize('field,value',[('task','common-prects-data-repair-v2'),('nativeSecondsPerCall',[900,120,900]),('serialCalls',4),('noRetry',False),('threads',2),('cpu',True)])
def test_lease_rejects_wrong_bounds_and_identity(tmp_path,field,value):
    req,lease=lease_fixture(tmp_path);lease[field]=value
    path=tmp_path/'lease';path.write_text(json.dumps(lease))
    with pytest.raises(ValueError):m.verify_lease(req,m.ref(path),tmp_path,{10})


def test_exact_lease_and_affinity(tmp_path):
    req,lease=lease_fixture(tmp_path);path=tmp_path/'lease';path.write_text(json.dumps(lease))
    assert m.verify_lease(req,m.ref(path),tmp_path,{10})==lease
    with pytest.raises(ValueError):m.verify_lease(req,m.ref(path),tmp_path,{9,10})


def actual_fixture(tmp_path):
    work=tmp_path/'place';work.mkdir()
    for name in ('repaired.odb','before.json','after.json'):(work/name).write_text('{}')
    req={'policyDigest':'p'};rr={'path':'/request','sha256':'b'*64}
    actual=dict(schemaVersion=m.SCHEMA,status='SCOPED_STRUCTURAL_REPAIR',request=rr,
        branch='reference',stage='place',policyDigest='p',activity=m.POLICY['activity'],
        power=m.POLICY['power'],eligibleForFlow=False,eligibleForPpa=False,legalPlacement=True,
        checkpoint=m.ref(work/'repaired.odb'),before=m.ref(work/'before.json'),after=m.ref(work/'after.json'))
    return work,req,rr,actual


@pytest.mark.parametrize('field,value',[('activity','PASS'),('power',0),('eligibleForPpa',True),('branch','treatment'),('legalPlacement',False)])
def test_stage_scope_rejects_forged_claims(tmp_path,field,value):
    work,req,rr,actual=actual_fixture(tmp_path);actual[field]=value
    with pytest.raises(ValueError):m.validate_stage(req,rr,'reference','place',work,'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED',actual)


def test_stage_marker_and_checkpoint(tmp_path):
    work,req,rr,actual=actual_fixture(tmp_path)
    marker='ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED'
    assert m.validate_stage(req,rr,'reference','place',work,marker,actual)=='SCOPED_STRUCTURAL_REPAIR'
    with pytest.raises(ValueError):m.validate_stage(req,rr,'reference','place',work,marker+marker,actual)
    actual['checkpoint']=actual['after']
    with pytest.raises(ValueError,match='checkpoint path'):m.validate_stage(req,rr,'reference','place',work,marker,actual)


def test_fixed_taps_and_pg_remain_exact():
    before=dict(instances={'a':dict(master='A',fixed=False,pg={'P':'VDD'},bbox=[0,0,1,1])},terminals={})
    after=copy.deepcopy(before);after['instances']['a']['bbox']=[1,0,2,1]
    m.placement_identity(before,after)
    after['instances']['a']['pg']={'P':None}
    with pytest.raises(ValueError):m.placement_identity(before,after)
    before['instances']['a']['fixed']=True;after=copy.deepcopy(before);after['instances']['a']['bbox']=[1,0,2,1]
    with pytest.raises(ValueError):m.placement_identity(before,after)


@pytest.mark.parametrize('fail_treatment',[False,True])
def test_execution_seals_completed_stages_and_fail_stops(tmp_path,monkeypatch,fail_treatment):
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    req=dict(recoveryPlan={'path':'rp','sha256':'r'},recoveryReceipt={'path':'rr','sha256':'r'},
        openroad={'path':'/native'},source={'path':m.__file__},policyDigest='p')
    request=tmp_path/'request';request.write_text(json.dumps(req));rr=m.ref(request)
    lease=tmp_path/'lease';lease.write_text('{}');lr=m.ref(lease)
    checks=[];calls=[]
    monkeypatch.setattr(m,'recheck',lambda req,deep=True:checks.append(deep))
    monkeypatch.setattr(m,'verify_lease',lambda *args:None)
    monkeypatch.setattr(m,'verify_insertion',lambda *args:{})
    monkeypatch.setattr(units,'verify',lambda text:{'finalWireRcSi':[1,2,3,4]})
    monkeypatch.setattr(units,'compare',lambda a,b:None)
    def fake(argv,log,limit,process):
        branch,stage,work=argv[8:11];work=Path(work);calls.append((branch,stage,limit))
        process.update(argv=argv,exitCode=0,groupAbsent=True,liveMembers=[],elapsedSeconds=1)
        if fail_treatment and branch=='treatment':raise TimeoutError('retained timeout')
        work.mkdir()
        for name in ('repair-design.odb' if stage=='insert' else 'repaired.odb','before.json','after.json'):(work/name).write_text('{}')
        expected='COMPLETED_INSERTION_ONLY' if stage=='insert' else 'SCOPED_STRUCTURAL_REPAIR'
        actual=dict(schemaVersion=m.SCHEMA,status=expected,request=rr,branch=branch,stage=stage,
            policyDigest='p',activity=m.POLICY['activity'],power=m.POLICY['power'],
            eligibleForFlow=False,eligibleForPpa=False,legalPlacement=stage=='place',
            checkpoint=m.ref(work/('repair-design.odb' if stage=='insert' else 'repaired.odb')),
            before=m.ref(work/'before.json'),after=m.ref(work/'after.json'))
        (work/'result.json').write_text(json.dumps(actual))
        log.write_text('ACG_REPAIR_INSERTION_SERIALIZED' if stage=='insert' else 'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED')
    monkeypatch.setattr(cts,'run_native',fake)
    output=tmp_path/'actual'
    if fail_treatment:
        with pytest.raises(TimeoutError):m.execute(rr,lr,output)
        assert len(calls)==2
    else:
        assert m.execute(rr,lr,output)['status']=='PAIRED_SCOPED_STRUCTURAL_REPAIR_RECOVERED'
        assert calls==[('reference','place',900),('treatment','insert',180),('treatment','place',900)]
    assert (output/'reference-place-receipt.json').is_file()
    receipt=json.loads((output/'receipt.json').read_text())
    assert receipt['inputsUnchanged'] is True
    assert receipt['status']==('FAILED' if fail_treatment else 'PAIRED_SCOPED_STRUCTURAL_REPAIR_RECOVERED')
    assert checks[0] is True and checks[-1] is True and sum(checks)==2


def test_insert_preserves_original_pg_with_new_buffers():
    before={'instances':{'old':{'pg':{'VDD':'power'}}}}
    after=copy.deepcopy(before);after['instances']['new']={'pg':{'VDD':None}}
    m.preserve_original_pg(before,after)
    after['instances']['old']['pg']={'VDD':None}
    with pytest.raises(ValueError,match='typed PG'):m.preserve_original_pg(before,after)
