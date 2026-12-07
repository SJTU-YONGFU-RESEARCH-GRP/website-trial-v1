"""Synthetic integer-DBU fixtures only; no native/physical qualification."""
from copy import deepcopy
from hashlib import sha256
import pytest
from physical_continuation_fill_v1 import SCHEMA, decompose, plan_fill, audit_readback


@pytest.fixture
def inputs(tmp_path):
    lef = tmp_path / 'test-only.lef'; lef.write_text('synthetic source binding; not a native LEF')
    ref = dict(path=str(lef), sha256=sha256(lef.read_bytes()).hexdigest())
    masters = {}
    for w in (1,2,4,8,28,280):
        masters['test_fill_'+str(w)] = dict(site='test_site', siteWidth=30, width=w*30,
            height=2700, lef=ref, obstructions=[], rails=[
                dict(pin='VSS',net='ground',sigType='GROUND',shapes=[['met1',[0,-70,w*30,70]]]),
                dict(pin='VDD',net='power',sigType='POWER',shapes=[['met1',[0,2630,w*30,2770]]])])
    catalog = dict(schemaVersion=SCHEMA, masters=masters, occupiedMasters=['test_logic'])
    def inst(name,x,w):
        return dict(name=name,master='test_logic',bbox=[x,0,x+w,2700],site='test_site',
                    orient='R0',status='PLACED',pg={'A':'input','Y':'output','VSS':'ground','VDD':'power'})
    snapshot = dict(rows=[dict(bbox=[0,0,18000,2700],site='test_site',siteWidth=30,orient='R0')],
        instances=[inst('original_0',60,90),inst('actual_cts_buffer',9000,300)],core=[0,0,18000,5400],
        ports=[('port','input')],nets=[('power','POWER',True),('ground','GROUND',True)],keepouts=[])
    return snapshot,catalog,list(masters)


def filled(snapshot, plan):
    after=deepcopy(snapshot);after['instances'] += deepcopy(plan['insertions'])
    from physical_continuation_fill_v1 import _inserted_keepouts
    after['keepouts'] += _inserted_keepouts(plan)
    return after


def test_real_dynamic_gaps_not_frozen_counts_and_wide_first(inputs):
    before,catalog,names=inputs
    plan=plan_fill(before,catalog,names)
    assert plan['status']=='PLANNED_NOT_APPLIED'
    assert any(i['master']=='test_fill_280' for i in plan['insertions'])
    assert all(i['orient']=='R0' and i['pg']=={'VSS':'ground','VDD':'power'} for i in plan['insertions'])
    after=filled(before,plan)
    result=audit_readback(before,after,plan)
    assert result['status']=='ACTUAL_GAPS_FILLED'
    assert result['eligibleForFlow'] is False and result['tapCoverage']=='not-established'
    changed=deepcopy(before);changed['instances'][1]['bbox']=[8400,0,8700,2700]
    assert plan_fill(changed,catalog,names)['insertions']!=plan['insertions']


def test_exact_residues_exhaustive_small_denominations():
    for choices in ({'a':6,'b':10,'c':15},{'a':4,'b':7},{'a':6,'b':10},{'a':1,'b':8,'c':28}):
        reachable={0}
        for n in range(1,151):
            if any(n-w in reachable for w in choices.values()):reachable.add(n)
        for n in range(151):
            if n not in reachable:
                with pytest.raises(ValueError,match='residue'):decompose(n,choices)
            else:
                result=decompose(n,choices)
                assert sum(choices[name]*count for name,count in result)==n
    assert decompose(16,{'a':6,'b':10,'c':15})==[('b',1),('a',1)]


@pytest.mark.parametrize('kind',['overlap','offgrid','mx','multiheight','unknown-site','keepout','duplicate','existing-fill','unknown-master'])
def test_bad_occupied_geometry_fails_before_mutation(inputs,kind):
    before,catalog,names=inputs; original=deepcopy(before)
    if kind=='overlap':before['instances'][1]['bbox']=[120,0,420,2700]
    if kind=='offgrid':before['instances'][0]['bbox']=[61,0,151,2700]
    if kind=='mx':before['instances'][0]['orient']='MX'
    if kind=='multiheight':before['instances'][0]['bbox'][3]=5400
    if kind=='unknown-site':before['instances'][0]['site']='other'
    if kind=='keepout':before['keepouts']=[[0,10,30,20]]
    if kind=='duplicate':before['instances'][1]['name']=before['instances'][0]['name']
    if kind=='unknown-master':before['instances'][0]['master']='hidden_HD_cell'
    if kind=='existing-fill':before['instances'][0]['name']='acg_gap_fill_0'
    snapshot=deepcopy(before)
    with pytest.raises(ValueError):plan_fill(before,catalog,names)
    assert before==snapshot


@pytest.mark.parametrize('kind',['missing','unknown','master','overlap','residual','pg','original','rows','ports','nets'])
def test_fresh_readback_ledger_and_original_preservation(inputs,kind):
    before,catalog,names=inputs;plan=plan_fill(before,catalog,names);after=filled(before,plan)
    inserted=after['instances'][-1]
    if kind=='missing':after['instances'].pop()
    if kind=='unknown':inserted['name']='unregistered_fill'
    if kind=='master':inserted['master']='HD_fallback'
    if kind=='overlap':inserted['bbox'][0]-=30
    if kind=='residual':inserted['bbox'][2]-=30
    if kind=='pg':inserted['pg']['VSS']='power'
    if kind=='original':after['instances'][0]['pg']['A']='wrong'
    if kind=='rows':after['rows'][0]['orient']='MX'
    if kind=='ports':after['ports']=[]
    if kind=='nets':after['nets']=[]
    with pytest.raises(ValueError):audit_readback(before,after,plan)


@pytest.mark.parametrize('kind',['missing-list','extra-list','lef','width','rail','net','height'])
def test_catalog_identity_and_whitelist(inputs,kind):
    before,catalog,names=inputs
    if kind=='missing-list':names=names[:-1]
    if kind=='extra-list':names=names+['unselected_HD_fill']
    if kind=='lef':catalog['masters'][names[0]]['lef']['sha256']='0'*64
    if kind=='width':catalog['masters'][names[0]]['width']=True
    if kind=='rail':catalog['masters'][names[0]]['rails'][0]['shapes']=[]
    if kind=='net':catalog['masters'][names[0]]['rails'][0]['net']='power'
    if kind=='height':catalog['masters'][names[0]]['height']=42
    with pytest.raises(ValueError):plan_fill(before,catalog,names)


def test_tampered_ledger_cannot_admit_unselected_fill(inputs):
    before,catalog,names=inputs;plan=plan_fill(before,catalog,names)
    after=filled(before,plan)
    plan['insertions'][0]['master']='hidden_HD_fill'
    with pytest.raises(ValueError,match='exact gap plan'):
        audit_readback(before,after,plan)


def test_native_adapter_checks_master_rails_connects_pg_and_fresh_readback(inputs,monkeypatch):
    # API doubles exercise adapter behavior, not actual OpenDB or native proof.
    import sys
    import types
    import physical_continuation_fill_v1 as helper
    before,catalog,names=inputs
    for m in catalog['masters'].values():
        m['rails'] += [dict(pin='VPB',net='power',sigType='POWER',shapes=[['nwell',[0,1300,m['width'],2700]]]),
                       dict(pin='VNB',net='ground',sigType='GROUND',shapes=[['pwell',[0,0,m['width'],10]]])]
    class Site:
        def getName(self):return 'test_site'
        def getWidth(self):return 30
    class Term:
        def __init__(self,rail):self.rail=rail
        def getName(self):return self.rail['pin']
        def getSigType(self):return self.rail['sigType']
    class Master:
        def __init__(self,name):self.name=name;self.m=catalog['masters'][name]
        def getType(self):return 'CORE_SPACER'
        def getSite(self):return Site()
        def getWidth(self):return self.m['width']
        def getHeight(self):return self.m['height']
        def getObstructions(self): return []
        def getMTerms(self):return [Term(r) for r in self.m['rails']]
    class Net:
        def __init__(self,name):self.name=name
        def getSigType(self):return 'POWER' if self.name=='power' else 'GROUND'
        def isSpecial(self):return True
    class Block:
        def __init__(self):self.snapshot=deepcopy(before)
        def findNet(self,name):return Net(name)
    block=Block()
    class ITerm:
        def __init__(self,record,term):self.record=record;self.term=term
        def getMTerm(self):return self.term
        def connect(self,net):self.record['pg'][self.term.getName()]=net.name
    class Inst:
        def __init__(self,master,name):
            self.master=master;self.record=dict(name=name,master=master.name,site='test_site',pg={})
            block.snapshot['instances'].append(self.record)
        def setOrient(self,value):self.record['orient']=value
        def setLocation(self,x,y):self.record['bbox']=[x,y,x+self.master.getWidth(),y+self.master.getHeight()]
        def setPlacementStatus(self,value):self.record['status']=value
        def getITerms(self):return [ITerm(self.record,t) for t in self.master.getMTerms()]
    database=types.SimpleNamespace(findMaster=Master)
    monkeypatch.setitem(sys.modules,'odb',types.SimpleNamespace(dbInst=types.SimpleNamespace(create=lambda b,m,n:Inst(m,n))))
    monkeypatch.setattr(helper,'snapshot_block',lambda b:deepcopy(b.snapshot))
    monkeypatch.setattr(helper,'_shapes',lambda term:term.rail['shapes'])
    result=helper.apply_fill(block,database,catalog,names)
    assert result['readback']['status']=='ACTUAL_GAPS_FILLED'
    assert all(i['pg']['VPB']=='power' and i['pg']['VNB']=='ground' for i in result['plan']['insertions'])
    assert helper.audit_readback(before,deepcopy(block.snapshot),result['plan'])==result['readback']
    # A physical rail mismatch must stop BEFORE creating any filler.
    block.snapshot=deepcopy(before)
    monkeypatch.setattr(helper,'_shapes',lambda term:[])
    with pytest.raises(ValueError,match='native filler rail'):
        helper.apply_fill(block,database,catalog,names)
    assert block.snapshot==before


def test_actual_taps_endcaps_are_occupied_not_overwritten_and_overhangs_excluded(inputs):
    before,catalog,names=inputs
    catalog['occupiedMasters'] += ['test_tap','test_endcap']
    for name,master,bbox in [('tap','test_tap',[0,0,60,2700]),('end','test_endcap',[17940,0,18000,2700])]:
        before['instances'].append(dict(name=name,master=master,bbox=bbox,site='test_site',orient='R0',
                                       status='LOCKED',pg={'VSS':'ground','VDD':'power'}))
    # Overlapping rectangle decompositions inside occupied cells are not double
    # counted. Exact shared edges do not consume adjacent empty sites.
    before['keepouts']=[[0,10,30,50],[0,10,60,50],[60,0,150,2700],[17940,0,18000,2700]]
    plan=plan_fill(before,catalog,names)
    assert all(i['bbox'][0]>=150 and i['bbox'][2]<=17940 for i in plan['insertions'])
    assert audit_readback(before,filled(before,plan),plan)['status']=='ACTUAL_GAPS_FILLED'
    before['keepouts'].append([149,100,151,200])
    with pytest.raises(ValueError,match='keepout'):plan_fill(before,catalog,names)


def test_keepout_projection_checks_only_intersected_rows_with_closed_edge_touch(inputs):
    from physical_continuation_fill_v1 import _row_keepouts
    rows=[dict(bbox=[0,y,100,y+10]) for y in (0,20,40)]
    assert _row_keepouts(rows,[[10,10,20,20]])=={}  # gap between retained rows
    assert _row_keepouts(rows,[[10,9,20,21]])=={0:([(10,20)],[20]),20:([(10,20)],[20])}


def test_residual_native_gap_without_catalog_small_filler_rejected(inputs):
    before,catalog,names=inputs
    names=[n for n in names if catalog['masters'][n]['width']>=120]
    catalog['masters']={n:catalog['masters'][n] for n in names}
    with pytest.raises(ValueError,match='residue'):plan_fill(before,catalog,names)


def test_disjoint_same_y_segments_and_crossing_rejection(inputs):
    before,catalog,names=inputs
    before['rows'][0]['bbox'][2]=6000
    before['rows'].append(dict(before['rows'][0],bbox=[9000,0,18000,2700]))
    plan=plan_fill(before,catalog,names)
    assert all(i['bbox'][2]<=6000 or i['bbox'][0]>=9000 for i in plan['insertions'])
    assert audit_readback(before,filled(before,plan),plan)['status']=='ACTUAL_GAPS_FILLED'
    before['instances'][1]['bbox']=[5970,0,9270,2700]
    with pytest.raises(ValueError,match='crosses'):plan_fill(before,catalog,names)


def test_multiple_typed_body_pins_and_exact_obstructions(inputs):
    before,catalog,names=inputs
    for m in catalog['masters'].values():
        w=m['width']
        m['rails'] += [dict(pin='VPB',net='power',sigType='POWER',shapes=[['nwell',[-10,1300,w+10,2770]]]),
                       dict(pin='VNB',net='ground',sigType='GROUND',shapes=[['pwell',[0,-10,w,10]]])]
        m['obstructions']=[['mcon',[0,-5,w,5]]]
    plan=plan_fill(before,catalog,names)
    assert plan['insertions'][0]['pg']==dict(VSS='ground',VDD='power',VPB='power',VNB='ground')
    after=filled(before,plan)
    assert audit_readback(before,after,plan)['status']=='ACTUAL_GAPS_FILLED'
    after['keepouts'].pop()
    with pytest.raises(ValueError,match='obstruction'):audit_readback(before,after,plan)
    catalog['masters'][names[0]]['rails'][-1]['net']='power'
    with pytest.raises(ValueError,match='nets must differ'):plan_fill(before,catalog,names)


def test_duplicate_width_deterministic_and_unfillable_evidence():
    assert decompose(12,{'z':6,'a':6})==[('a',2)]
    assert decompose(12,{'a':6,'z':6})==[('a',2)]
    with pytest.raises(ValueError,match='widthDbu=7.*gcdDbu=2.*residueDbu=1'):
        decompose(7,{'a':6,'b':10})


def test_negative_origin_valid_relative_grid_and_noninteger_rejected(inputs):
    before,catalog,names=inputs
    for r in before['rows']:r['bbox']=[x-18000 if j%2==0 else x for j,x in enumerate(r['bbox'])]
    before['core']=[-18000,0,0,5400]
    for i in before['instances']:i['bbox']=[x-18000 if j%2==0 else x for j,x in enumerate(i['bbox'])]
    plan=plan_fill(before,catalog,names)
    assert audit_readback(before,filled(before,plan),plan)['status']=='ACTUAL_GAPS_FILLED'
    before['rows'][0]['bbox'][0]=-.5
    with pytest.raises(ValueError,match='integer'):plan_fill(before,catalog,names)
