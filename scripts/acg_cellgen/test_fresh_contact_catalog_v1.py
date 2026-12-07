"""Host-only source/geometry contract tests; no native contact qualification."""
import copy,json
from pathlib import Path
from types import SimpleNamespace
import pytest
import fresh_contact_catalog_v1 as f


def macro(pg='POWER'):
    return ' SIZE 1.38 BY 2.72 ;\n ORIGIN 0 0 ;\n'+''.join(
        f' PIN {n}\n USE {use} ;\n END {n}\n' for n,use in [('VPWR',pg),('VPB','POWER'),('VGND','GROUND'),('VNB','GROUND')])


def test_all_typed_body_terminals_are_retained():
    assert f.typed_pg(macro())==dict(VPWR='VDD',VPB='VDD',VGND='VSS',VNB='VSS')


@pytest.mark.parametrize('body',[macro().replace('USE GROUND','USE SIGNAL'),macro().replace('USE POWER','USE UNKNOWN'),macro().replace('USE POWER ;','USE POWER ;\n USE POWER ;',1)])
def test_missing_unknown_or_ambiguous_supplies_rejected(body):
    with pytest.raises(ValueError):f.typed_pg(body)


@pytest.mark.parametrize('text',[macro().replace('ORIGIN 0 0','ORIGIN 1 0'),macro().replace('SIZE 1.38','SIZE -1.38'),macro().replace('SIZE 1.38','SIZE NaN'),macro()+' ORIGIN 0 0 ;\n'])
def test_nonlocal_or_invalid_geometry_rejected(text):
    with pytest.raises((ValueError,ZeroDivisionError)):f.frame(text)


def test_exact_frame_dimensions():assert f.frame(macro())==dict(widthUm='1.38',heightUm='2.72')


@pytest.mark.parametrize('reason',['hierarchical cell cannot prove local layer absence','tap layer exists: conductive graph required','missing explicit cell-extent marker236/0','extent is not exact rectangle','integer GDS boundary differs from nominal-grid selected LEF'])
def test_rejected_geometry_never_becomes_absence_or_builtin(reason):
    def reject(*args):raise ValueError(reason)
    record={'layerElements':{'(65, 44)':1},'references':['child']}
    value=f.observe(SimpleNamespace(classify=reject),record,{'widthUm':'1','heightUm':'2'})
    assert value['status']=='UNSUPPORTED_LOCAL_CONTACT_OBSERVATION'
    assert value['contacts']==[] and value['localTapGeometryAbsent'] is False and value['sourceRecord'] is record
    import tap_reservation_v2 as t
    with pytest.raises(ValueError,match='incomplete contact'):t.provider_mode({'schemaVersion':'acg.master-local-body-contact-catalog.v1','masters':{'x':value}},['x'])


def test_nwell_bbox_preserves_actual_polygon_not_rectangular_union_claim():
    xy=[[0,0],[2,0],[2,1],[1,1],[1,2],[0,2],[0,0]]
    v=f.nwell_components({'polygons':{'(64, 20)':[{'type':8,'xy':xy}]}})[0]
    assert v['sourcePolygonDbu']==xy and v['rectDbu']==[0,0,2,2]
    assert v['geometryKind']=='source-polygon-bounding-rectangle' and v['vddConnectedTapComponents']==0


def test_nwell_path_never_inferred_as_polygon():
    with pytest.raises(ValueError,match='unsupported nwell'):f.nwell_components({'polygons':{'(64, 20)':[{'type':9,'xy':[[0,0],[1,1]]}]}})


def test_pinned_helper_tamper_is_rejected(tmp_path):
    p=tmp_path/'helper.py';p.write_text('x=1\n');r=f.proof.reference(p);p.write_text('x=2\n')
    with pytest.raises(ValueError,match='bytes changed'):f.load_helper(r,'synthetic_helper')


def test_generation_requires_exact_bound_source_closure(tmp_path):
    p=tmp_path/'source';p.write_text('synthetic');r=f.proof.reference(p)
    q={k:r for k in f.KEYS-{'schemaVersion','sources'}};q.update(schemaVersion=f.SCHEMA,sources=f.sources())
    p=tmp_path/'request.json';p.write_text(json.dumps(q));assert f.recheck(f.proof.reference(p))==q
    q['sources']=[];p.write_text(json.dumps(q))
    with pytest.raises(ValueError,match='source closure'):f.recheck(f.proof.reference(p))
