import copy
import json
from pathlib import Path
import pytest
import common_prects_data_repair_v2 as r
from test_common_prects_data_repair_v1 import fixture


def test_full_gpl_and_preserved_settings():
    text='\n'.join(r.placement.placement_commands(.6))
    assert 'global_placement -density 0.6 -pad_left 0 -pad_right 0 -random_seed 0' in text
    assert '-incremental' not in text and '-force_center' not in text
    assert 'diamond_legalizer -max_displacement {516 272}' in text
    assert r.POLICY['legalization']==r.placement.PLACEMENT_POLICY
    assert r.placement_density(.4,.5)==pytest.approx(.56)


def test_insertion_no_legalization(monkeypatch):
    import cts_checkpoint_v2 as cts
    monkeypatch.setattr(cts,'candidate_whitelist_tcl',lambda a,b:'WHITELIST')
    text=r.insertion_commands('',[])
    assert text.startswith('WHITELIST') and 'repair_design -verbose' in text
    assert 'detailed_placement' not in text and 'global_placement' not in text
    assert 'set_max_transition 0.1' in text and 'set_max_capacitance 0.04' in text
    assert 'set_max_fanout 20' in text


def test_movable_geometry_allowed_fixed_exact():
    old=fixture();new=copy.deepcopy(old)
    new['instances']['u']['bbox']=[50,0,60,10]
    assert r.placement_identity(old,new)['instances']==3


@pytest.mark.parametrize('kind',['tap','master','net','remove','pg','fixed'])
def test_layout_identity_negatives(kind):
    old=fixture();new=copy.deepcopy(old)
    if kind=='tap':new['instances']['tap']['bbox'][0]=1
    if kind=='master':new['instances']['u']['master']='BUF'
    if kind=='net':new['terminals']['I:v/A']['net']='broken'
    if kind=='remove':new['instances'].pop('u')
    if kind=='pg':new['instances']['u']['pg']={}
    if kind=='fixed':new['instances']['tap']['fixed']=False
    with pytest.raises(ValueError):r.placement_identity(old,new)


def put(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value)+'\n');return r.ref(path)


def request(tmp):
    original=dict(openroad=dict(path='/installed/openroad'),
        branches={name:dict(reservation=put(tmp/(name+'-reserve.json'),{}),scopedReport={})
            for name in ('reference','treatment')})
    req=dict(baseRequest=put(tmp/'base.json',original),openroad=original['openroad'],source=r.ref(r.__file__),
        policyDigest=r.digest(r.POLICY))
    return original,req,put(tmp/'request.json',req)


def test_exact_lease_bounds_and_affinity(tmp_path):
    _,req,ref=request(tmp_path)
    lease=dict(schemaVersion='acg.scheduler.allocation.v1',task='common-prects-data-repair-v2',
        plan=ref,planSha256=ref['sha256'],output=str(tmp_path/'actual'),
        threads=1,serialCalls=4,nativeSecondsPerCall=[120,900,120,900],
        cleanupSecondsPerCall=3,wallSeconds=2400,maxSeconds=2400,noRetry=True,cpu=10)
    lr=put(tmp_path/'lease.json',lease)
    assert r.verify_lease(ref,lr,tmp_path/'actual',{10})['cpu']==10
    with pytest.raises(ValueError):r.verify_lease(ref,lr,tmp_path/'actual',{10,11})
    for key,value in [('nativeSecondsPerCall',[600,600]),('task','v1'),('noRetry',False),('wallSeconds',2399)]:
        changed=dict(lease);changed[key]=value
        with pytest.raises(ValueError):r.verify_lease(ref,put(tmp_path/'wrong.json',changed),tmp_path/'actual',{10})


def seal_fixture(tmp):
    _,req,rr=request(tmp);work=tmp/'reference-insert';work.mkdir()
    checkpoint=work/'repair-design.odb';checkpoint.write_bytes(b'checkpoint')
    log=tmp/'reference-insert.log';log.write_text('ACG_REPAIR_INSERTION_SERIALIZED\n')
    result=dict(status='COMPLETED_INSERTION_ONLY',request=rr,branch='reference',
        policyDigest=req['policyDigest'],legalPlacement=False,eligibleForPpa=False,
        checkpoint=r.ref(checkpoint),before=put(work/'before.json',{}),after=put(work/'after.json',{}))
    seal=dict(status='COMPLETED_INSERTION_ONLY',request=rr,branch='reference',stage='insert',
        process=dict(exitCode=0,groupAbsent=True,liveMembers=[],
            argv=r.stage_argv(req,rr,'reference','insert',work)),
        result=put(work/'result.json',result),checkpoint=result['checkpoint'],nativeLog=r.ref(log))
    return rr,seal,put(tmp/'seal.json',seal)


def test_completed_insertion_is_not_legal_or_full_admission(tmp_path):
    rr,seal,sr=seal_fixture(tmp_path)
    actual=r.verify_insertion(rr,'reference',sr)
    assert actual['legalPlacement'] is False and actual['eligibleForPpa'] is False
    with pytest.raises(ValueError):r.verify_insertion(rr,'treatment',sr)


@pytest.mark.parametrize('field',['exit','group','argv','status','checkpoint','bytes','legal'])
def test_insertion_reuse_negatives(tmp_path,field):
    rr,seal,sr=seal_fixture(tmp_path)
    if field=='exit':seal['process']['exitCode']=1
    if field=='group':seal['process']['groupAbsent']=False
    if field=='argv':seal['process']['argv'][-1]='foreign'
    if field=='status':seal['status']='RUNNING'
    if field=='checkpoint':seal['checkpoint']=seal['nativeLog']
    if field=='bytes':Path(seal['checkpoint']['path']).write_bytes(b'changed')
    if field=='legal':
        actual=json.loads(r.checked(seal['result']).read_text());actual['legalPlacement']=True
        seal['result']=put(Path(seal['result']['path']),actual)
    sr=put(Path(sr['path']),seal)
    with pytest.raises(ValueError):r.verify_insertion(rr,'reference',sr)


def test_place_timeout_retains_completed_insert_and_failstops(tmp_path,monkeypatch):
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import scoped_async_runtime_v1 as scoped
    import tap_scoped_activity_v1 as activity
    original,req,rr=request(tmp_path)
    lr=put(tmp_path/'lease.json',{})
    monkeypatch.setattr(r,'recheck',lambda q:original)
    monkeypatch.setattr(r,'verify_lease',lambda *a:{})
    monkeypatch.setattr(units,'verify',lambda text:{'finalWireRcSi':[]})
    monkeypatch.setattr(scoped,'readback',lambda *a:{})
    monkeypatch.setattr(activity,'verify',lambda *a:{})
    calls=[]
    def native(argv,log,timeout,process):
        calls.append((argv,timeout))
        process.update(argv=argv,exitCode=0,groupAbsent=True,liveMembers=[])
        if argv[-2]=='place':
            Path(log).write_text('GLOBAL START\n')
            raise TimeoutError('placement exhausted')
        work=Path(argv[-1]);work.mkdir()
        Path(log).write_text('ACG_REPAIR_INSERTION_SERIALIZED\n')
        cp=work/'repair-design.odb';cp.write_bytes(b'persisted insertion')
        put(work/'result.json',dict(status='COMPLETED_INSERTION_ONLY',request=rr,branch='reference',
            stage='insert',policyDigest=req['policyDigest'],checkpoint=r.ref(cp),
            before=put(work/'before.json',{}),after=put(work/'after.json',{}),
            legalPlacement=False,eligibleForPpa=False))
    # Placement argv ends with insertion seal path/SHA, so identify stage by index.
    def wrapped(argv,log,timeout,process):
        if argv[9]=='place':
            calls.append((argv,timeout));Path(log).write_text('GLOBAL START\n')
            process.update(argv=argv,groupAbsent=True,liveMembers=[])
            raise TimeoutError('placement exhausted')
        return native(argv,log,timeout,process)
    monkeypatch.setattr(cts,'run_native',wrapped)
    out=tmp_path/'actual'
    with pytest.raises(TimeoutError):r.execute(rr,lr,out)
    retained=json.loads((out/'receipt.json').read_text())
    assert retained['status']=='FAILED' and retained['inputsUnchanged'] is True
    assert set(retained['branches'])=={'reference'} and len(calls)==2
    seal=r.ref(out/'reference-insert-receipt.json')
    result=r.verify_insertion(rr,'reference',seal)
    assert r.checked(result['checkpoint']).read_bytes()==b'persisted insertion'
    assert [limit for argv,limit in calls]==[120,900]
