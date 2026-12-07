import pytest
from postfill_final_native_v2 import validate_fill_identity

def test_only_authenticated_filled_checkpoint_and_whitelist():
    proof={"candidate":{"path":"/filled","sha256":"a"},"allowedMasters":["INV","FILL"]}
    validate_fill_identity(proof,proof["candidate"],{"finalAllowedMasters":["FILL","INV"]})
    with pytest.raises(ValueError): validate_fill_identity(proof,{"path":"/old","sha256":"a"},{"finalAllowedMasters":["INV","FILL"]})
    with pytest.raises(ValueError): validate_fill_identity(proof,proof["candidate"],{"finalAllowedMasters":["INV","FILL","UNSELECTED"]})
    with pytest.raises(ValueError): validate_fill_identity(proof,proof["candidate"],{"finalAllowedMasters":["INV"]})
