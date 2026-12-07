"""Host input/coordinate contracts only; no native GDS qualification."""
import copy,json
import pytest
import fresh_final_gds_v1 as f
from test_fresh_fill_export_v1 import artifact,lef

def test_actual_selected_source_geometry_is_not_master_name_equality(tmp_path):
 r=artifact(tmp_path/'selected.lef',lef());src=artifact(tmp_path/'original.lef',lef());g=artifact(tmp_path/'source.gds','source');ev=artifact(tmp_path/'frame.json',{})
 entry=dict(lef=src,gds=g,top='F',frameEvidence=ev);m={'masters':{'F':entry}}
 assert f.selected_sources(r,{'F':2},m)=={'F':entry}
 bad=artifact(tmp_path/'changed.lef',lef().replace('SIZE 1','SIZE 3'))
 with pytest.raises(ValueError,match='geometry or ports'):f.selected_sources(bad,{'F':2},m)
 with pytest.raises(NotImplementedError):f.selected_sources(r,{'F':2},{'masters':{}})
 with pytest.raises(ValueError):f.selected_sources(r,{'UNKNOWN':2},m)
@pytest.mark.parametrize('counts',[{}, {'F':0},{'F':True},{'F':-1},{'F':1.5}])
def test_actual_inventory_counts_are_positive_integers(tmp_path,counts):
 r=artifact(tmp_path/'selected.lef',lef())
 with pytest.raises(ValueError):f.selected_sources(r,counts,{'masters':{}})
@pytest.mark.parametrize('dbu,scale',[(.001,4),(.00025,1)])
def test_integral_physical_grid(dbu,scale):assert f.integer_scale(dbu)==scale
@pytest.mark.parametrize('dbu',[0,-.001,.0003])
def test_nonintegral_grid_rejected(dbu):
 with pytest.raises(ValueError):f.integer_scale(dbu)
def test_nonzero_origin_is_point_subtraction_not_vector():
 assert f.transform_nm([10000,4000],[30,40],[1890,3400])==[32320,2240]
@pytest.mark.parametrize('point',[[1.2,2],[True,2],[1],[1,2,3],None])
def test_noninteger_or_malformed_transform_rejected(point):
 with pytest.raises(ValueError):f.transform_nm(point,[0,0],[0,0])
def test_runtime_missing_closure_is_not_accepted():
 with pytest.raises(ValueError):f.runtime({'runtime':{'klayout':{},'runtimeRefs':[]}})
def test_semantic_serialization_rejects_changed_text_and_hierarchy():
 for actual in (({}, {'new':1},{}),({},{},{'new':1})):
  with pytest.raises(ValueError):f.compare_semantics(({}, {},{}),actual)
