import json
import pytest
import repair_model_parse_run_v2 as r


def test_exact_parser_lease_bounds(tmp_path):
    plan={'path':'/plan','sha256':'a'*64}
    lease=dict(schemaVersion='acg.scheduler.allocation.v1',task='repair-model-parse-v2',
        plan=plan,planSha256=plan['sha256'],output=str(tmp_path/'actual'),
        threads=1,serialCalls=1,nativeSecondsPerCall=30,cleanupSecondsPerCall=3,
        wallSeconds=120,maxSeconds=120,noRetry=True,cpu=10)
    path=tmp_path/'lease.json'
    def put(value):
        path.write_text(json.dumps(value));return r.repair.ref(path)
    assert r.verify_lease(plan,put(lease),tmp_path/'actual',{10})['cpu']==10
    for key,value in [('task','old-parser'),('nativeSecondsPerCall',31),
        ('wallSeconds',35),('serialCalls',2),('noRetry',False)]:
        altered=dict(lease);altered[key]=value
        with pytest.raises(ValueError):r.verify_lease(plan,put(altered),tmp_path/'actual',{10})
    with pytest.raises(ValueError):r.verify_lease(plan,put(lease),tmp_path/'actual',{10,11})

