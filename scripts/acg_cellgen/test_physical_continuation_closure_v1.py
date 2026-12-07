import pytest
import physical_continuation_closure_v1 as c
from pathlib import Path

def test_missing_transitive_helper_rejected():
 root=Path(c.__file__).with_name('physical_route_runner_v1.py')
 refs=c.closure([root]);assert str(root) in refs and len(refs)>5
 c.require(refs,[root]);refs.pop(next(x for x in refs if x!=str(root)))
 with pytest.raises(ValueError,match='transitive'):c.require(refs,[root])
