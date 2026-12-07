import pytest
import physical_route_policy_v1 as p

def lock(tmp_path):
 for name in ('global_route.tcl','detail_route.tcl','load.tcl'):(tmp_path/name).write_text(name)
 from physical_continuation_sdc_v1 import ref
 env=dict(p.FIXED,SCRIPTS_DIR=str(tmp_path),RESULTS_DIR='/ref',REPORTS_DIR='/reports')
 return {'schema':'acg.physical-route-env-lock.v1','eligibleForFlow':False,'environment':env,'threads':1,'antennaRepair':'disabled-report-only','sourceFiles':[ref(tmp_path/n) for n in ('global_route.tcl','detail_route.tcl','load.tcl')]}

def test_policy_accepts_only_both_common(tmp_path):
 a=lock(tmp_path);b=dict(a,environment=dict(a['environment'],RESULTS_DIR='/treatment'))
 p.compare(a,b)
 b['environment']['SKIP_ANTENNA_REPAIR']='0'
 with pytest.raises(ValueError,match='unsafe'):p.compare(a,b)

def test_source_and_unexpected_policy_changes_rejected(tmp_path):
 a=lock(tmp_path);b=dict(a,environment=dict(a['environment'],GRT_SEED='2'))
 with pytest.raises(ValueError):p.compare(a,b)
 (tmp_path/'load.tcl').write_text('changed')
 with pytest.raises(ValueError):p.validate(a)
