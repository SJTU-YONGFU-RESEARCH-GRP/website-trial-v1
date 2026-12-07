import json,pytest
from pathlib import Path
import physical_continuation_prepare_v3 as prep

def test_failed_replay_never_creates_request(tmp_path):
 root=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tap-reservation-preparation-v1/actual-plan-v3')
 plan=prep.ref(root/'plan.json');receipt=prep.ref(root/'actual/receipt.json')
 with pytest.raises(ValueError,match='missing completed replay receipt'):
  prep.prepare(plan,receipt,'reference','/bin/true',str(tmp_path/'out'))
 assert not (tmp_path/'out').exists()
