import json,pytest
from tap_replay_provenance_v3 import validate_activity
from paired_split_pdn_handoff_v1 import sha
from tap_scoped_activity_v1 import verify

def test_exact_activity_reservation_and_missing_or_forged_exclusions(tmp_path):
 path=tmp_path/'reservation.json';reservation={'plan':{'insertions':[{'name':'a'},{'name':'b'}]}};path.write_text(json.dumps(reservation))
 ref={'path':str(path),'sha256':sha(path)};log='ACG_RESERVED_TAP_SCOPE_EXCLUSIONS 2\n';observed=verify(log,reservation)
 report={'reservedTapActivityExclusion':{'schemaVersion':'acg.reserved-tap-activity-exclusion.v1','count':2,'reservation':ref}}
 assert validate_activity(log,ref,report,observed)==observed
 with pytest.raises(ValueError):validate_activity('',ref,report,observed)
 with pytest.raises(ValueError):validate_activity(log,ref,{},observed)
 with pytest.raises(ValueError):validate_activity(log,ref,report,{**observed,'count':1})
 path.write_text(json.dumps({'plan':None}));ref={'path':str(path),'sha256':sha(path)};observed=verify('',{'plan':None})
 assert validate_activity('',ref,{},observed)==observed
 with pytest.raises(ValueError):validate_activity('',ref,report,observed)
