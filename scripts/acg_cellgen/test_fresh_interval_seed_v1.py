import copy
import pytest
from fresh_interval_seed_v1 import allocate,verify

def fixture():
 rows=[dict(bbox=[0,y,300, y+30],siteWidth=3,siteHeight=30,orient='R0') for y in (0,60)]
 inst=[dict(name=n,master='BUF',bbox=[x,12,x+120,42],width=120,height=30,fixed=False) for n,x in [('b',16),('a',17),('c',150)]]
 return dict(rows=rows,core=[0,0,300,90],freeIntervals=[[0,0,150,30],[180,0,300,30],[0,60,300,90]],instances=inst)

def test_exact_geometry_grid_obstacles_and_determinism():
 d=fixture();s=allocate(d);v=verify(d,s)
 assert not s['failures'] and v['allSourceAssigned']
 assert all(not(a['bbox'][1]==0 and a['bbox'][0]<180 and a['bbox'][2]>150) for a in s['assignments'])
 reverse=copy.deepcopy(d);reverse['instances'].reverse();assert allocate(reverse)==s

def test_overlap_detected():
 d=fixture();s=allocate(d);a,b=s['assignments'][:2];b['bbox']=a['bbox'][:]
 with pytest.raises(ValueError):verify(d,s)

def test_geometry_substitution_detected():
 d=fixture();s=allocate(d);s['assignments'][0]['master']='foreign'
 with pytest.raises(ValueError,match='geometry changed'):verify(d,s)

def test_unreachable_displacement_rejected():
 d=fixture();d['instances'][0]['bbox']=[-9999999,0,-9999879,30];s=allocate(d)
 assert 'b' in s['failures']
 with pytest.raises(ValueError,match='incomplete'):verify(d,s)


def test_incomplete_coverage_rejected():
 d=fixture();s=allocate(d);s['assignments'].pop()
 with pytest.raises(ValueError,match='incomplete'):verify(d,s)

def test_reported_displacement_must_equal_bbox():
 d=fixture();s=allocate(d);s['assignments'][0]['dxDbu']+=1
 with pytest.raises(ValueError,match='displacement differs'):verify(d,s)

def test_off_grid_obstacle_edge_uses_actual_row_origin():
 d=fixture();d['freeIntervals']=[[1,0,149,30],[181,0,300,30],[1,60,300,90]]
 s=allocate(d);verify(d,s)
 assert all(a['bbox'][0]%3==0 for a in s['assignments'])

def test_final_displacement_rechecked_from_gpl():
 import fresh_interval_seed_v1 as core
 d=fixture();allocation=allocate(d);record=dict(policy=core.POLICY,source=d,allocation=allocation,verification=verify(d,allocation))
 result=[dict(copy.deepcopy(a),status='PLACED') for a in allocation['assignments']]
 assert core.verify_final(record,result)
 result[0]['bbox'][0]-=9999999;result[0]['bbox'][2]-=9999999
 with pytest.raises(ValueError,match='displacement'):core.verify_final(record,result)

def test_fixed_instance_cannot_move():
 import fresh_interval_seed_v1 as core
 d=fixture();d['instances'].append(dict(name='tap',master='TAP',bbox=[150,0,180,30],width=30,height=30,fixed=True,status='LOCKED',orient='R0'))
 allocation=allocate(d);record=dict(policy=core.POLICY,source=d,allocation=allocation,verification=verify(d,allocation))
 result=[dict(copy.deepcopy(a),status='PLACED') for a in allocation['assignments']]+[dict(d['instances'][-1])]
 assert core.verify_final(record,result)
 result[-1]['bbox']=[153,0,183,30]
 with pytest.raises(ValueError,match='fixed'):core.verify_final(record,result)

def test_production_uses_actual_current_block_and_strict_checker():
 import ast
 import fresh_initial_placement_v1 as f
 from pathlib import Path
 t=ast.parse(Path(f.__file__).read_text());native=next(n for n in t.body if isinstance(n,ast.FunctionDef) and n.name=='native');s=ast.unparse(native)
 assert 'tech.readLiberty' in s and 'design.readLiberty' not in s
 assert 'fresh_tech = Tech()' in s and 'fresh = Design(fresh_tech)' in s
 assert 'interval_seed.apply(block)' in s and 'interval_seed.verify_final' in s
 assert s.index('interval_seed.apply(block)')>s.index('global_placement -density')
 assert s.index('interval_seed.apply(block)')<s.index('detailed_placement -use_diamond_legalizer')
 assert "tcl.evaluate(fresh, 'check_placement -verbose'" in s
