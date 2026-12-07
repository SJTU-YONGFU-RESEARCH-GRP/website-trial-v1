import pytest
import physical_route_runner_v1 as r

def test_lease_enforces_exact_cpu_budget_and_request():
 q={'nativeOutput':'/native','timeoutSeconds':70}
 ref={'path':'/req','sha256':'abc'}
 a={'schemaVersion':'acg.scheduler.allocation.v1','operation':'physical-diagnostic-route','plan':ref,'executionOutput':'/run','nativeOutput':'/native','threads':1,'cpu':3,'nativeWallSeconds':70,'wallSeconds':74,'noRetry':True}
 r.allocation(a,ref,q,'/run',{3})
 for bad in (dict(a,cpu=4),dict(a,wallSeconds=75),dict(a,noRetry=False),dict(a,plan={'path':'/req','sha256':'stale'})):
  with pytest.raises(ValueError,match='lease'):r.allocation(bad,ref,q,'/run',{3})

def test_missing_or_wrong_lineage_cannot_launch(monkeypatch):
 with pytest.raises(ValueError,match='diagnostic route request'):r.check({'schema':r.SCHEMA,'eligibleForFlow':True})
 with pytest.raises(ValueError,match='stage/branch'):r.check({'schema':r.SCHEMA,'eligibleForFlow':False,'eligibleForPpa':False,'stage':'invented','branch':'reference','timeoutSeconds':1})

def test_provenance_cycle_fails_before_file_read():
 with pytest.raises(ValueError,match='cycle'):r.verify({'path':'/none','sha256':'old'},None,None,None,{'old'})

def test_detail_requires_exact_antenna_report_and_false_ppa(tmp_path):
 from physical_route_runner_v1 import validate_outputs,file_ref
 out=tmp_path/'native';(out/'results').mkdir(parents=True);(out/'reports').mkdir();odb=out/'results/5_2_route.odb';odb.write_text('db');antenna=out/'reports/drt_antennas.log';antenna.write_text('report')
 q={'nativeOutput':str(out),'stage':'detail','branch':'reference','checkpoint':{'path':'/in','sha256':'a'}}
 r={'schema':'acg.physical-route-result.v1','stage':'detail','branch':'reference','input':q['checkpoint'],'candidate':file_ref(odb),'antennaReport':file_ref(antenna),'eligibleForFlow':False,'eligibleForPpa':False}
 result_ref={'path':str(out/'result.json'),'sha256':'unused'}
 validate_outputs(r,q,result_ref)
 r['eligibleForPpa']=True
 with pytest.raises(ValueError):validate_outputs(r,q,result_ref)
 r['eligibleForPpa']=False;r['antennaReport']=None
 with pytest.raises((ValueError,TypeError,KeyError)):validate_outputs(r,q,result_ref)
