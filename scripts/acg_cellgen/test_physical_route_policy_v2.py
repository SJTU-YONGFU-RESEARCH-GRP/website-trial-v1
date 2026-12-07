import json
import pytest
import physical_route_policy_v2 as p
from physical_continuation_sdc_v1 import ref

def test_stage_eraser_and_defaults_fail_closed(tmp_path):
 for n in ('global_route.tcl','detail_route.tcl','load.tcl'):(tmp_path/n).write_text(n)
 md={'KEEP_VARS':{'stages':['All stages']},'GLOBAL_ROUTE_ARGS':{'stages':['grt']},'DETAILED_ROUTE_ARGS':{'stages':['route']},'WRITE_ODB_AND_SDC_EACH_STAGE':{'stages':['All stages']}}
 (tmp_path/'variables.json').write_text(json.dumps(md))
 env=dict(p.FIXED,SCRIPTS_DIR=str(tmp_path),RESULTS_DIR='/r',REPORTS_DIR='/q',KEEP_VARS='0',GLOBAL_ROUTE_ARGS='',DETAILED_ROUTE_ARGS='',WRITE_ODB_AND_SDC_EACH_STAGE='1')
 q={'schema':'acg.physical-route-env-lock.v1','eligibleForFlow':False,'environment':env,'threads':1,'antennaRepair':'disabled-report-only','sourceFiles':[ref(x) for x in tmp_path.iterdir()]}
 p.validate(q)
 for key in ('KEEP_VARS','WRITE_ODB_AND_SDC_EACH_STAGE','GLOBAL_ROUTE_ARGS'):
  x=dict(q,environment=dict(env));del x['environment'][key]
  with pytest.raises(ValueError):p.validate(x)
 md['GLOBAL_ROUTE_ARGS']['stages']=['route'];(tmp_path/'variables.json').write_text(json.dumps(md));q['sourceFiles']=[ref(x) for x in tmp_path.iterdir()]
 with pytest.raises(ValueError,match='erased'):p.validate(q)
