import json
import inspect
import copy
import pytest
import common_prects_data_repair_v4 as m


def test_native_is_fresh_insertion_only():
    text=inspect.getsource(m.native)
    assert "stage != 'insert'" in text
    assert 'global-placement' not in text
    assert 'placement_commands' not in text
    assert 'activity.hook' not in text
    assert "b['placedCheckpoint']" in text
    commands=m.insertion_commands('library (l) {\ncell (buf) {\npin (Y) {direction : output;}\n}\n}',['buf'])
    assert 'set_max_transition 0.5 [current_design]' in commands
    assert 'set_max_capacitance 0.04 [current_design]' in commands
    assert 'set_max_fanout 20 [current_design]' in commands
    assert 'repair_design -verbose' in commands


def actual_sdc():
    return 'set_max_transition 0.5 [current_design]\nset_max_capacitance 0.04 [current_design]\nset_max_fanout 20 [current_design]\n'


def test_native_sdc_roundoff_is_tolerated():
    assert m.constraints_readback(actual_sdc().replace('0.04','0.040000001'))['status']=='ACTUAL_NATIVE_SDC_EXPORT'


@pytest.mark.parametrize('bad',[actual_sdc().replace('0.5','0.1'),actual_sdc().replace('0.04','0.4'),actual_sdc().replace('20','200'),actual_sdc().replace('0.5','NaN'),actual_sdc()+actual_sdc(),actual_sdc().replace('set_max_transition','set_clock_transition'),actual_sdc().replace('[current_design]','[get_ports x]')])
def test_bad_native_constraint_export_rejected(bad):
    with pytest.raises(ValueError):m.constraints_readback(bad)


def test_actual_area_capacity_preserves_site_height_not_row_pitch(monkeypatch):
    import physical_bringup_placement as physical
    rows=[{'bbox':[0,0,100,10]},{'bbox':[0,20,100,30]}]
    instances=[{'name':'old','bbox':[0,0,20,10]},{'name':'tap','bbox':[20,0,30,10]},{'name':'new','bbox':[0,20,80,30]}]
    monkeypatch.setattr(physical,'geometry',lambda b:(rows,instances,[0,0,100,30]))
    before={'instances':{'old':dict(bbox=[0,0,20,10],fixed=False,master='orig',status='PLACED'),'tap':dict(bbox=[20,0,30,10],fixed=True,master='tap',status='LOCKED')}}
    after=copy.deepcopy(before);after['instances']['new']=dict(bbox=[0,20,80,30],fixed=False,master='buf',status='PLACED')
    class Block:
        def getDbUnitsPerMicron(self):return 1000
    r=m.capacity_record(Block(),before,after)
    assert r['rowAreaDbu2']==2000 and r['coreAreaDbu2']==3000
    assert r['instanceAreaDbu2']==1100 and r['fixedAreaDbu2']==100
    assert r['occupation']==.55 and r['insertedInstances']==1
    assert r['status']=='AREA_ONLY_NOT_LEGALIZED' and r['legalPlacement'] is False
    instances[-1]['bbox']=[0,20,180,30];after['instances']['new']['bbox']=[0,20,180,30]
    r=m.capacity_record(Block(),before,after)
    assert r['status']=='OVERFULL_AREA' and r['occupation']==1.05


def lease(tmp_path):
    request={'path':'/request','sha256':'a'*64}
    value=dict(schemaVersion='acg.scheduler.allocation.v1',task='common-prects-data-repair-v4',plan=request,planSha256=request['sha256'],output=str(tmp_path.resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[180,180],cleanupSecondsPerCall=3,wallSeconds=600,maxSeconds=600,noRetry=True,cpu=10)
    return request,value


@pytest.mark.parametrize('key,value',[('task','common-prects-data-repair-v3'),('nativeSecondsPerCall',[900,180,900]),('serialCalls',3),('wallSeconds',601),('threads',2),('cpu',True)])
def test_wrong_experiment_lease_rejected(tmp_path,key,value):
    req,l=lease(tmp_path);l[key]=value;p=tmp_path/'lease';p.write_text(json.dumps(l))
    with pytest.raises(ValueError):m.verify_lease(req,m.ref(p),tmp_path,{10})


def test_exact_experiment_lease_and_affinity(tmp_path):
    req,l=lease(tmp_path);p=tmp_path/'lease';p.write_text(json.dumps(l))
    assert m.verify_lease(req,m.ref(p),tmp_path,{10})==l
    with pytest.raises(ValueError):m.verify_lease(req,m.ref(p),tmp_path,{9,10})


def test_original_pg_and_fixed_identity_guards():
    before={'instances':{'old':dict(pg={'VDD':'VDD'},fixed=True,master='original',bbox=[0,0,1,1])},'terminals':{}}
    after=copy.deepcopy(before);after['instances']['new']=dict(pg={},fixed=False,master='buf',bbox=[1,0,2,1])
    m.preserve_original_pg(before,after)
    after['instances']['old']['pg']={}
    with pytest.raises(ValueError):m.preserve_original_pg(before,after)
