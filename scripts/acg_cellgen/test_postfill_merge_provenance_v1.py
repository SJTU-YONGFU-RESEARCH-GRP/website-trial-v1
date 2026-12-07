import json
from pathlib import Path
import pytest
from postfill_merge_provenance_v1 import verify,sha
P=Path('/home/duhaochen/dtco-m2-inputs/ibex-placed-pdn-stage-v1/postfill-export-tiny-v2/attempt-v1')
def ref(p):return {'path':str(p),'sha256':sha(p)}
def refs():return [ref(P/'merge-request.json'),ref(P/'merge/result.json'),ref(P/'merge-invocation.json'),ref(P/'merge-process.json')]
def test_actual_tiny_receipt_is_non_authorizing():
 got=verify(*refs());assert got['eligibleForFlow'] is False and got['typedPgShapeCounts']=={'POWER':23,'GROUND':16}
def test_failed_or_forged_process_rejected(tmp_path):
 rr=refs();proc=json.loads((P/'merge-process.json').read_text());proc['exitCode']=1
 p=tmp_path/'process.json';p.write_text(json.dumps(proc));rr[3]=ref(p)
 with pytest.raises(ValueError,match='process failed'):verify(*rr)
def test_changed_request_hash_rejected():
 rr=refs();rr[0]['sha256']='0'*64
 with pytest.raises(ValueError):verify(*rr)
