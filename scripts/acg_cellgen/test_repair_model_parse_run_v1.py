import json
import pytest
import repair_model_parse_run_v1 as r


def lease(tmp_path):
    p=dict(path='/exact/plan.json',sha256='a'*64);out=tmp_path/'out'
    item=dict(schemaVersion='acg.scheduler.allocation.v1',task='repair-model-parse-v1',plan=p,
        planSha256=p['sha256'],output=str(out),threads=1,serialCalls=1,nativeSecondsPerCall=30,
        cleanupSecondsPerCall=3,wallSeconds=35,maxSeconds=35,noRetry=True,cpu=10)
    path=tmp_path/'lease.json';path.write_text(json.dumps(item))
    return p,out,item,path


def test_exact_lease(tmp_path):
    p,out,item,path=lease(tmp_path)
    assert r.verify_lease(p,r.repair.ref(path),out,{10})==item


@pytest.mark.parametrize('field,value',[('task','other'),('serialCalls',2),('nativeSecondsPerCall',600),('noRetry',False),('threads',True)])
def test_bad_lease(tmp_path,field,value):
    p,out,item,path=lease(tmp_path);item[field]=value;path.write_text(json.dumps(item))
    with pytest.raises(ValueError):r.verify_lease(p,r.repair.ref(path),out,{10})


def test_wrong_affinity(tmp_path):
    p,out,item,path=lease(tmp_path)
    with pytest.raises(ValueError):r.verify_lease(p,r.repair.ref(path),out,{10,11})


def test_preflight_failure_cannot_launch(tmp_path,monkeypatch):
    p,out,item,path=lease(tmp_path);plan=tmp_path/'plan.json';plan.write_text('{}')
    monkeypatch.setattr(r,'verify_lease',lambda *a:None)
    monkeypatch.setattr(r,'recheck',lambda *a:(_ for _ in ()).throw(ValueError('altered source')))
    monkeypatch.setattr(r.cts,'run_native',lambda *a:pytest.fail('native launched before valid preflight'))
    with pytest.raises(ValueError):r.execute(r.repair.ref(plan),r.repair.ref(path),out)
    assert not out.exists()
