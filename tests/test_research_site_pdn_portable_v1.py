"""Portable unit fixtures; no external evidence tree, pya, or native calls."""
import hashlib, importlib.util, json, sys
from pathlib import Path
import pytest
S = Path(__file__).resolve().parents[1] / 'scripts' / 'acg_cellgen'
sys.path.insert(0, str(S))
import research_site_pdn_geometry_v1 as g
import research_site_pdn_measure_v1 as m
TECH = """DATABASE MICRONS 1000 ;
MANUFACTURINGGRID 0.005 ;
LAYER met1
 TYPE ROUTING ;
 DIRECTION HORIZONTAL ;
 WIDTH 0.14 ;
END met1
SITE demo
 SIZE 0.03 BY 2.7 ;
END demo
"""
LEF = """MACRO unit
 SIZE 0.3 BY 2.7 ;
 SITE demo ;
 ORIGIN 0 0 ;
 PIN VDD
  USE POWER ;
  PORT
   LAYER met1 ;
   RECT 0 2.63 0.3 2.77 ;
  END
 END VDD
 PIN VSS
  USE GROUND ;
  PORT
   LAYER met1 ;
   RECT 0 -0.07 0.3 0.07 ;
  END
 END VSS
END unit
"""
def test_portable_geometry_has_exact_site_rails_and_no_admission():
 r=g.derive(TECH,LEF)
 assert r['site']==dict(name='demo',widthDbu=30,heightDbu=2700)
 assert r['rail']['powerEdgeDbu']==2700 and r['rail']['widthDbu']==140
 assert r['rowPolicy']['orientations']==['R0']
 assert r['eligibleForFlow'] is False
 assert r['edgeRailEvidence']['unit']['POWER']['uncoveredXIntervalsDbu']==[]
@pytest.mark.parametrize('before,after',[
 ('SIZE 0.3 BY 2.7','SIZE 0.301 BY 2.7'),
 ('SIZE 0.3 BY 2.7','SIZE 0.3 BY 2.8'),
 ('ORIGIN 0 0','ORIGIN 0.005 0'),
 ('SITE demo ;','SITE foreign ;'),
 ('RECT 0 2.63 0.3 2.77','RECT 0 2.64 0.3 2.76'),
])
def test_portable_incompatible_geometry_fails(before,after):
 with pytest.raises(ValueError):g.derive(TECH,LEF.replace(before,after))
def test_portable_gaps_are_reported():
 r=g.derive(TECH,LEF.replace('RECT 0 2.63 0.3 2.77','RECT 0.06 2.63 0.24 2.77'))
 assert r['edgeRailEvidence']['unit']['POWER']['uncoveredXIntervalsDbu']==[[0,60],[240,300]]
def test_rectangular_polygon_exactly_replays():
 assert g.rectangles('LAYER met1 ;\nPOLYGON 0 0 1 0 1 1 0 1 ;',1000)==[['met1',0,0,1000,1000]]
@pytest.mark.parametrize('shape',['PATH 0 0 1 1 ;','POLYGON 0 0 1 1 1 0 0 1 ;','RECT 0 0 0 1 ;'])
def test_portable_bad_pg_not_reduced_to_bbox(shape):
 with pytest.raises(ValueError):g.rectangles('LAYER met1 ;\n'+shape,1000)
def test_bounded_ref_rejects_tamper_and_oversize(tmp_path):
 p=tmp_path/'x.json';p.write_text('{}');r=g.reference(p)
 with pytest.raises(ValueError):g.checked(r,limit=1)
 p.write_text('[]')
 with pytest.raises(ValueError):g.checked(r)
def test_source_mismatch_cannot_execute(tmp_path):
 p=tmp_path/'payload.py';target=tmp_path/'effect'
 p.write_text('open('+repr(str(target))+', "w").write("bad")')
 with pytest.raises(ValueError):m.pinned_module(dict(path=str(p),sha256='0'*64),'unit_bad')
 assert not target.exists()
def test_compile_uses_the_authenticated_bytes(tmp_path,monkeypatch):
 p=tmp_path/'ok.py';p.write_text('VALUE=7');r=g.reference(p)
 original=Path.read_bytes
 def swap(path):
  raw=original(path)
  if path==p:p.write_text('raise RuntimeError("replacement executed")')
  return raw
 monkeypatch.setattr(Path,'read_bytes',swap)
 try:assert m.pinned_module(r,'unit_pdn_bytes').VALUE==7
 finally:sys.modules.pop('unit_pdn_bytes',None)
def test_no_layout_engine_import():
 assert 'pya' not in sys.modules
