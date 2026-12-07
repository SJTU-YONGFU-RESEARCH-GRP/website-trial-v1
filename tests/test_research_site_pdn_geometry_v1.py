"""Host-only checks; never import pya or execute an EDA tool."""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'acg_cellgen'))
import research_site_pdn_geometry_v1 as g
import research_site_pdn_measure_v1 as m

ROOT = Path('/home/duhaochen/website-trial-v1/evidence/acg-research-site-pdn-producer-v1')


@pytest.fixture
def actual():
    q = json.loads((ROOT/'request.json').read_text())
    return q, Path(q['technologyLef']['path']).read_text(), Path(q['selectedLef']['path']).read_text()


def test_actual_full_selected_package():
    result = g.prepare(g.reference(ROOT/'request.json'))
    geometry = result['lefGeometry']
    assert len(result['selectedInventory']) == 15
    assert len(result['retainedBodyGraph']) == 8
    assert geometry['site']['widthDbu'] == 30
    assert geometry['site']['heightDbu'] == 2700
    assert geometry['rail']['widthDbu'] == 140
    assert geometry['rail']['powerEdgeDbu'] == 2700
    assert geometry['rail']['groundEdgeDbu'] == 0
    assert result['unqualifiedTapPolicy']['distanceQualification'] is False
    assert not result['available'] and not result['eligibleForFlow']
    assert 'routed PG connectivity' in result['postRunRequired']


@pytest.mark.parametrize('before,after', [
    ('SIZE 2.85 BY 2.7', 'SIZE 2.851 BY 2.7'),
    ('SIZE 2.85 BY 2.7', 'SIZE 2.85 BY 2.8'),
    ('ORIGIN 0 0', 'ORIGIN 0.005 0'),
    ('SITE acg_sky130_research_w30_h2700 ;', 'SITE missing_site ;'),
])
def test_incompatible_actual_lef_rejected(actual,before,after):
    _,tech,lef=actual
    assert before in lef
    with pytest.raises(ValueError): g.derive(tech,lef.replace(before,after,1))


def test_actual_rail_gaps_not_hidden(actual):
    _,tech,lef=actual
    r=g.derive(tech,lef)
    gap=r['edgeRailEvidence']['research_hierarchical_latch']['POWER']['uncoveredXIntervalsDbu']
    assert gap == [[0,2710],[51100,54630]]


@pytest.mark.parametrize('body', [
    'LAYER met1 ;\nPOLYGON 0 0 1 0 1 1 .5 2 ;',
    'LAYER met1 ;\nPOLYGON 0 0 1 1 1 0 0 1 ;',
    'LAYER met1 ;\nPATH 0 0 1 1 ;',
    'RECT 0 0 1 1 ;',
    'LAYER met1 ;\nRECT 0 0 0 1 ;',
])
def test_unsupported_pg_not_approximated(body):
    with pytest.raises(ValueError): g.rectangles(body,1000)


@pytest.mark.parametrize('value', ['.0015','.00025'])
def test_nonintegral_technology_coordinate_rejected(value):
    with pytest.raises(ValueError): g.integer(value,1000)


def test_hash_mismatch_never_executes(tmp_path):
    path=tmp_path/'side_effect.py'
    marker=tmp_path/'executed'
    path.write_text("open("+repr(str(marker))+",'w').write('executed')")
    with pytest.raises(ValueError):
        m.pinned_module(dict(path=str(path),sha256='0'*64),'site_pdn_negative')
    assert not marker.exists()


def test_same_authenticated_bytes_compiled(tmp_path,monkeypatch):
    path=tmp_path/'original.py'; path.write_text('VALUE=23')
    r=g.reference(path); original=Path.read_bytes
    def swap(self):
        raw=original(self)
        if self==path: self.write_text("raise RuntimeError('unverified replacement executed')")
        return raw
    monkeypatch.setattr(Path,'read_bytes',swap)
    mod=m.pinned_module(r,'site_pdn_exact_bytes_test')
    assert mod.VALUE==23
    sys.modules.pop('site_pdn_exact_bytes_test')


@pytest.mark.parametrize('field,value', [
    ('placement',{'orientations':['MX']}),
    ('sources',[]),
    ('distanceQualification',True),
])
def test_request_policy_and_supplied_pass_rejected(actual,tmp_path,field,value):
    q,_,_=actual; q=copy.deepcopy(q);q[field]=value
    p=tmp_path/'request.json';p.write_text(json.dumps(q))
    with pytest.raises(ValueError): g.prepare(g.reference(p))


def test_selected_source_macro_cannot_be_substituted(actual,tmp_path):
    q,_,lef=actual; q=copy.deepcopy(q)
    p=tmp_path/'selected.lef';p.write_text(lef.replace('PROPERTY ACG_', 'PROPERTY OTHER_',1))
    # A stronger actual semantic mutation must fail source-body equality.
    p.write_text(lef.replace('DIRECTION INPUT ;','DIRECTION OUTPUT ;',1))
    q['selectedLef']=g.reference(p); request=tmp_path/'request.json';request.write_text(json.dumps(q))
    with pytest.raises(ValueError,match='source/selected macro differs'):
        g.prepare(g.reference(request))


def test_no_native_authorization_or_claim_in_host_package():
    assert not (ROOT/'actual').exists()
    assert 'pya' not in sys.modules
