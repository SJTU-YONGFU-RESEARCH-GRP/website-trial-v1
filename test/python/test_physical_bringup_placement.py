"""Synthetic DBU geometry checks; no native placement or physical qualification."""
import copy
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts/acg_cellgen'))
from physical_bringup_placement import audit_geometry,commands


def sample():
    rows=[{'bbox':[0,y,100,y+10],'siteWidth':2,'site':'s','orient':'R0'} for y in (0,20)]
    inst=[{'name':str(i),'bbox':[x,y,x+10,y+10],'site':'s','orient':'R0','status':'PLACED'} for i,(x,y) in enumerate(((0,0),(10,0),(80,20)))]
    return rows,inst,[0,0,100,40]


def test_actual_row_capacity_not_die_capacity():
    assert audit_geometry(*sample())=={'instances':3,'rows':2,'instanceAreaDbu2':300,'rowAreaDbu2':2000}


@pytest.mark.parametrize('change,reason',[
    (lambda r,i,c:i[1].update(bbox=[8,0,18,10]),'overlap'),
    (lambda r,i,c:i[1].update(bbox=[9,0,19,10]),'grid'),
    (lambda r,i,c:i[0].update(orient='MX'),'orientation'),
    (lambda r,i,c:i[0].update(status='UNPLACED'),'unplaced'),
    (lambda r,i,c:i[0].update(bbox=[0,10,10,20]),'absent'),
    (lambda r,i,c:i[0].update(bbox=[0,0,102,10]),'bounds'),
    (lambda r,i,c:i[0].update(site='hiddenHD'),'site'),
    (lambda r,i,c:r[0].update(orient='MX'),'row'),
    (lambda r,i,c:r[0].update(bbox=[0,0,102,10]),'outside core'),
    (lambda r,i,c:i[0].update(bbox=[False,0,10,10]),'integer'),
])
def test_invalid_placement_rejected(change,reason):
    r,i,c=sample();change(r,i,c)
    with pytest.raises(ValueError,match=reason):audit_geometry(r,i,c)


def test_shared_commands_no_timing_or_fake_resize():
    cmds=commands(.7)
    assert cmds[0]=='place_pins -hor_layers met3 -ver_layers met2'
    assert '-random_seed 0' in cmds[1]
    assert not any(x in ' '.join(cmds) for x in ('timing_driven','repair_design','buffer_ports','optimize_mirroring','read_liberty','routability_driven'))
    for n in (True,0,1,float('nan'),float('inf')):
        with pytest.raises(ValueError):commands(n)


def test_retained_capacity_density_not_original_floorplan_utilization():
    from physical_bringup_placement import placement_density
    assert placement_density(.30,.60)==pytest.approx(.65)
    assert placement_density(.70,.60)==pytest.approx(.74)
    with pytest.raises(ValueError):placement_density(.999,.60)


def test_long_master_fragmentation_even_when_total_area_fits():
    from physical_bringup_placement import capacity
    rows,inst,core=sample()
    # Three 60-wide masters cannot occupy two 100-wide rows, despite 180 < 200.
    inst=[dict(inst[0],name=str(i),bbox=[0,0,60,10]) for i in range(3)]
    with pytest.raises(ValueError,match='fragmentation'):capacity(rows,inst)
    inst[2]['bbox']=[0,0,40,10]
    result=capacity(rows,inst)
    assert result['packingWitness'] and result['occupationFraction']==.8


def test_r0_filter_keeps_original_geometry_and_gap(monkeypatch):
    import types
    from physical_bringup_placement import retain_r0_rows
    class Box:
        def __init__(self,y):self.y=y
        def xMin(self):return 0
        def yMin(self):return self.y
        def xMax(self):return 100
        def yMax(self):return self.y+10
    class Row:
        def __init__(self,y,o):self.y=y;self.o=o
        def getName(self):return str(self.y)
        def getOrient(self):return self.o
        def getBBox(self):return Box(self.y)
    rows=[Row(0,'R0'),Row(10,'MX'),Row(20,'R0')]
    original=[id(r) for r in (rows[0],rows[2])]
    monkeypatch.setitem(sys.modules,'odb',types.SimpleNamespace(dbRow=types.SimpleNamespace(destroy=lambda r:rows.remove(r))))
    block=types.SimpleNamespace(getRows=lambda:list(rows))
    result=retain_r0_rows(block)
    assert result['removedMxRows']==['10'] and [id(r) for r in rows]==original
    rows[1].y=10
    with pytest.raises(ValueError,match='gap'):retain_r0_rows(block)


@pytest.fixture
def stage_request(tmp_path):
    import hashlib,json
    root=Path(__file__).resolve().parents[2]/'scripts/acg_cellgen'
    def ref(p,data=None):
        if data is not None:p.write_text(data)
        return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    branches={}
    for branch in ('reference','treatment'):
        branches[branch]={'odb':ref(tmp_path/(branch+'.odb'),'SYNTHETIC no native DB'),
          'checkpoint':ref(tmp_path/(branch+'.json'),json.dumps({'branch':branch,'placed':False,'routeRun':False,'libertyRead':False,'bterms':2})),
          'receipt':ref(tmp_path/(branch+'-receipt.json'),'{}'),'ioCounts':{'signal':2,'pg':0}}
    value={'schemaVersion':'acg.physical-placement-request.v1','executable':ref(tmp_path/'harmless-sleeper','#!/bin/sh\nexec sleep 10\n'),
      'helper':ref(root/'physical_bringup_placement.py'),'dependencies':[ref(root/n) for n in ('physical_bringup_prepare.py','support_role_resolver.py')],
      'tracks':ref(tmp_path/'tracks.tcl','# synthetic'), 'branches':branches,
      'policy':{'rowPolicy':'retain-r0-with-alternate-gap-v1','timeoutSeconds':120,'threads':1,'timingDriven':False,'densityAddon':.10,'densityExtra':.01,'seed':0}}
    Path(value['executable']['path']).chmod(0o755)
    return value,ref


def test_request_wrong_branch_and_bool_policy(stage_request,tmp_path):
    import json
    from physical_bringup_placement import validate_request
    value,ref=stage_request
    validate_request(ref(tmp_path/'valid.json',json.dumps(value)))
    bad=copy.deepcopy(value);bad['policy']['threads']=True
    with pytest.raises(ValueError,match='policy'):validate_request(ref(tmp_path/'bool.json',json.dumps(bad)))
    bad=copy.deepcopy(value);bad['branches']['reference']=bad['branches']['treatment']
    with pytest.raises(ValueError,match='branch mismatch'):validate_request(ref(tmp_path/'branch.json',json.dumps(bad)))


def test_placement_launcher_real_cancel_cleanup(stage_request,tmp_path,monkeypatch):
    import json,os,signal,subprocess
    from physical_bringup_placement_run import execute
    value,ref=stage_request;request=ref(tmp_path/'request.json',json.dumps(value));original=subprocess.Popen
    def spawn(*args,**kwargs):
        assert 'LD_LIBRARY_PATH' not in kwargs['env'] and 'LD_PRELOAD' not in kwargs['env']
        assert {signal.SIGTERM,signal.SIGINT}<=signal.pthread_sigmask(signal.SIG_BLOCK,set())
        child=original(*args,**kwargs);os.kill(os.getpid(),signal.SIGTERM);return child
    monkeypatch.setattr(subprocess,'Popen',spawn)
    with pytest.raises(KeyboardInterrupt,match='cancelled'):execute(request,'reference',tmp_path/'run')
    report=json.loads((tmp_path/'run/execution.json').read_text())
    assert report['groupEmpty'] and report['status']=='cancelled' and report['elapsedSeconds']<5


def test_pg_ports_not_fabricated_io_geometry_requirement():
    import types
    from physical_bringup_placement import audit_io
    term=lambda kind,boxes:types.SimpleNamespace(getSigType=lambda:kind,getBPins=lambda:[types.SimpleNamespace(getBoxes=lambda:boxes)])
    signal=term('SIGNAL',[object()]);pg=term('POWER',[])
    block=types.SimpleNamespace(getBTerms=lambda:[signal,pg])
    result=audit_io(block,{'signal':1,'pg':1})
    assert result['pgPhysicalPlacement']=='pending-PDN'
    with pytest.raises(ValueError,match='inventory'):audit_io(block,{'signal':655,'pg':0})
    signal.getBPins=lambda:[]
    with pytest.raises(ValueError,match='signal port'):audit_io(block,{'signal':1,'pg':1})


def test_common_physical_displacement_uses_microns_not_site_counts():
    # Same command on30nmresearch and460nmHDsites; never pass516 as a site count.
    command=commands(.7,'diamond-physical-displacement-v1')[3]
    assert command=='detailed_placement -use_diamond_legalizer -max_displacement {516 272}'
    assert 516000//30>=2*8599 and 516000//460>=500
    assert 272000//2700>=100 and 272000//2720==100
    assert commands(.7)[3]=='detailed_placement'  # v1 legacy semantics preserved.
    with pytest.raises(ValueError):commands(.7,'unlimited')


def test_v2_policy_binds_both_branches_and_exact_physical_caps(stage_request,tmp_path):
    import json
    from physical_bringup_placement import validate_request
    value,ref=stage_request
    value['schemaVersion']='acg.physical-placement-request.v2'
    value['policy'].update(timeoutSeconds=300,legalizer='diamond-physical-displacement-v1',maxDisplacementMicrons=[516,272])
    validate_request(ref(tmp_path/'v2.json',json.dumps(value)))
    for key,new in [('timeoutSeconds',301),('maxDisplacementMicrons',[516,273]),('legalizer','negotiation')]:
        bad=copy.deepcopy(value);bad['policy'][key]=new
        with pytest.raises(ValueError,match='policy'):validate_request(ref(tmp_path/('bad'+key+'.json'),json.dumps(bad)))


def test_gpl_checkpoint_retained_when_legalizer_fails(tmp_path):
    import json,hashlib
    from physical_bringup_placement import execute_placement_phases
    issued=commands(.7,'diamond-physical-displacement-v1');events=[]
    class FakeDesign:
        def evalTclString(self,command):
            events.append(command)
            if command==issued[3]:raise RuntimeError('synthetic legalizer failure')
        def writeDb(self,path):events.append('writeDb');Path(path).write_bytes(b'SYNTHETIC GLOBAL ODB')
        def writeDef(self,path):events.append('writeDef');Path(path).write_text('SYNTHETIC GLOBAL DEF')
    with pytest.raises(RuntimeError,match='synthetic'):execute_placement_phases(FakeDesign(),tmp_path,issued,{'density':.7})
    assert events==issued[1:3]+['writeDb','writeDef',issued[3]]
    checkpoint=json.loads((tmp_path/'global-checkpoint.json').read_text())
    assert checkpoint['legalPlacementVerified'] is False and checkpoint['eligibleForPpa'] is False
    for r in checkpoint['files'].values():assert hashlib.sha256(Path(r['path']).read_bytes()).hexdigest()==r['sha256']
    phases=json.loads((tmp_path/'phases.json').read_text())
    assert [p['status'] for p in phases]==['completed','completed','failed']
    assert all(p['elapsedSeconds']>=0 for p in phases)
    assert not (tmp_path/'placed.odb').exists()
