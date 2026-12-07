import json
import pytest
import pdn_landing_generation_runner_v2 as r

def test_bad_lease_never_starts_native(tmp_path,monkeypatch):
 req=tmp_path/'request.json';req.write_text('{}');lease=tmp_path/'lease.json';lease.write_text(json.dumps({'schemaVersion':'acg.scheduler.allocation.v1','operation':'wrong'}))
 monkeypatch.setattr(r,'validate',lambda _:None)
 called=[];monkeypatch.setattr(r,'run',lambda *args:called.append(args))
 with pytest.raises(ValueError,match='allocation/affinity'):r.main(str(req),r.digest(req),str(lease),r.digest(lease),str(tmp_path/'output'))
 assert called==[] and not (tmp_path/'output').exists()
