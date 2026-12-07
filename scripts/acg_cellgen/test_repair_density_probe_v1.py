import math,pytest
import repair_density_probe_v1 as m
@pytest.mark.parametrize('x',[None,0,-1,float('nan'),float('inf')])
def test_bad_lower(x):
 with pytest.raises(ValueError):m.assessment(x,dict(instanceAreaDbu2=50,rowAreaDbu2=100))
def test_infeasible_is_observation_not_lost():
 d=m.assessment(1.27,dict(instanceAreaDbu2=95,rowAreaDbu2=100))
 assert d['uniformLowerBound']==1.27 and d['density'] is None and d['status']=='INFEASIBLE_CURRENT_POLICY'
def test_margin_and_area_both_count():
 d=m.assessment(.8,dict(instanceAreaDbu2=95,rowAreaDbu2=100))
 assert d['density']==pytest.approx(.965) and not d['legalPlacement']
 assert m.assessment(.99,dict(instanceAreaDbu2=95,rowAreaDbu2=100))['density'] is None
def test_command_readonly():
 assert m.COMMAND=='gpl::get_global_placement_uniform_density -pad_left 0 -pad_right 0'
 assert m.BOUNDS['nativeSecondsPerCall']==[60,60]
