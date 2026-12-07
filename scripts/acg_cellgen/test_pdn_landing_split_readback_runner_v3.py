import json
import pytest
import pdn_landing_split_readback_runner_v3 as runner

def test_bad_allocation_rejected_before_native(tmp_path,monkeypatch):
 request=tmp_path/'request.json';lease=tmp_path/'lease.json';out=tmp_path/'run'
 request.write_text(json.dumps({'output':str(tmp_path/'native')}))
 lease.write_text(json.dumps({'schemaVersion':'acg.scheduler.allocation.v1','operation':'wrong'}))
 monkeypatch.setattr(runner,'check',lambda _:None)
 monkeypatch.setattr(runner,'run',lambda *a:pytest.fail('native must not start'))
 with pytest.raises(ValueError,match='allocation/affinity'):runner.main(str(request),runner.digest(request),str(lease),runner.digest(lease),str(out))
 assert not out.exists()
