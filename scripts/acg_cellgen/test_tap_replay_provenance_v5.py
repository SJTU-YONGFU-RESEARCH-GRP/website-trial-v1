import tap_replay_provenance_v5 as v

def test_native_tuple_json_preserves_content_and_logic():
 actual={"actualSequentialInventory":{"u":("cell","async-ff")}}
 assert v.same_json_value(actual,{"actualSequentialInventory":{"u":["cell","async-ff"]}})
 assert not v.same_json_value(actual,{"actualSequentialInventory":{"u":["other","async-ff"]}})
 assert not v.same_json_value(actual,{"actualSequentialInventory":{"u":["cell","latch"]}})
