import copy, inspect, json
from pathlib import Path
import pytest
import common_prects_data_repair_v5 as m

def put(path,value):
    path.write_text(json.dumps(value));return m.ref(path)

def fixture(tmp_path,monkeypatch):
    work=tmp_path/'native';work.mkdir()
    req={'policyDigest':'x'};r={'path':'/request','sha256':'a'*64}
    state={'instances':{'old':dict(master='ff',fixed=False,pg={'VDD':'VDD'},bbox=[0,0,2,1]),'tap':dict(master='tap',fixed=True,pg={'VDD':'VDD'},bbox=[2,0,3,1])},'terminals':{'q':['old','Q']}}
    before=put(work/'before.json',state);after=put(work/'after.json',state)
    for n in ('repaired.odb','global-placed.odb','repaired.v','repaired.def'):(work/n).write_text(n)
    prior={'checkpoint':{'path':'/insert.odb','sha256':'b'*64},'after':before}
    monkeypatch.setattr(m,'insertion_input',lambda *a:prior)
    record={'status':'UNLEGALIZED_GLOBAL_PLACEMENT_ONLY','checkpoint':m.ref(work/'global-placed.odb'),'request':r,'branch':'reference','eligibleForPpa':False}
    actual=dict(schemaVersion=m.SCHEMA,status='SCOPED_STRUCTURAL_REPAIR',request=r,branch='reference',stage='place',policyDigest='x',legalPlacement=True,eligibleForFlow=False,eligibleForPpa=False,activity=m.POLICY['activity'],power=m.POLICY['power'],insertionSeal={},sourceCheckpoint=prior['checkpoint'],checkpoint=m.ref(work/'repaired.odb'),before=before,after=after,globalCheckpoint=m.ref(work/'global-placed.odb'),globalCheckpointRecord=put(work/'global-checkpoint.json',record),mappedVerilog=m.ref(work/'repaired.v'),physicalDef=m.ref(work/'repaired.def'),topology=m.placement_identity(state,state))
    return req,r,work,actual,state

def test_actual_placement_identity_and_global_checkpoint(tmp_path,monkeypatch):
    req,r,w,a,_=fixture(tmp_path,monkeypatch)
    assert m.validate_stage(req,r,'reference',w,'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED',a)==a

@pytest.mark.parametrize('mutation',['master','fixed','pg','terminals','deleted','added','fixed-geometry'])
def test_changed_placement_topology_rejected(tmp_path,monkeypatch,mutation):
    req,r,w,a,state=fixture(tmp_path,monkeypatch);new=copy.deepcopy(state)
    if mutation in ('master','fixed','pg'):new['instances']['old'][mutation]={'master':'other','fixed':True,'pg':{}}[mutation]
    elif mutation=='terminals':new['terminals']={}
    elif mutation=='deleted':del new['instances']['old']
    elif mutation=='added':new['instances']['new']=new['instances']['old']
    else:new['instances']['tap']['bbox']=[3,0,4,1]
    a['after']=put(w/'after.json',new)
    with pytest.raises(ValueError):m.validate_stage(req,r,'reference',w,'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED',a)

@pytest.mark.parametrize('key,value',[('status','LEGALIZED'),('branch','treatment'),('eligibleForPpa',True)])
def test_gpl_checkpoint_cannot_be_relabelled(tmp_path,monkeypatch,key,value):
    req,r,w,a,_=fixture(tmp_path,monkeypatch);record=json.loads(m.checked(a['globalCheckpointRecord']).read_text());record[key]=value;a['globalCheckpointRecord']=put(w/'global-checkpoint.json',record)
    with pytest.raises(ValueError):m.validate_stage(req,r,'reference',w,'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED',a)

def test_missing_native_completion_rejected(tmp_path,monkeypatch):
    req,r,w,a,_=fixture(tmp_path,monkeypatch)
    with pytest.raises(ValueError):m.validate_stage(req,r,'reference',w,'',a)

def lease(tmp_path):
    r={'path':'/request','sha256':'a'*64}
    value=dict(schemaVersion='acg.scheduler.allocation.v1',task='common-prects-placement-v5',plan=r,planSha256=r['sha256'],output=str(tmp_path.resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=3,wallSeconds=2100,maxSeconds=2100,noRetry=True,cpu=10)
    return r,value

@pytest.mark.parametrize('key,value',[('task','common-prects-data-repair-v4'),('nativeSecondsPerCall',[180,180]),('wallSeconds',2400),('cpu',True),('threads',2)])
def test_wrong_placement_lease_rejected(tmp_path,key,value):
    r,l=lease(tmp_path);l[key]=value
    with pytest.raises(ValueError):m.verify_lease(r,put(tmp_path/'lease',l),tmp_path,{10})

def test_exact_placement_lease(tmp_path):
    r,l=lease(tmp_path);p=put(tmp_path/'lease',l)
    assert m.verify_lease(r,p,tmp_path,{10})==l
    with pytest.raises(ValueError):m.verify_lease(r,p,tmp_path,{9,10})

def test_same_full_warm_placement_preserves_original_policy():
    commands=m.placement.placement_commands(.974)
    assert 'global_placement' in commands[0]
    assert '-incremental' not in commands[0] and '-force_center_initial_place' not in commands[0]
    assert m.POLICY['maxTransitionNs']==.5 and m.POLICY['maxCapacitancePf']==.04 and m.POLICY['maxFanout']==20
    src=inspect.getsource(m.native)
    assert src.index("checkpoint('global-placed'")<src.index('commands[1:]')
    assert 'repair_design' not in src and 'activity.hook' not in src
