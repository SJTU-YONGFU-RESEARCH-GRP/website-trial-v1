"""Host-only fresh CTS source/policy tests; no EDA or flow eligibility."""
import copy,json
from pathlib import Path
import pytest
import fresh_cts_v1 as m
from test_paired_staged_flow_v1 import setup,artifact
from test_fresh_pre_cts_repair_v1 import prepared as repair_prepared
from test_fresh_repaired_area_floorplan_v1 import prepared as floor_prepared
from test_fresh_repaired_area_placement_v1 import prepared as place_prepared


def policies(tmp):
    return artifact(tmp/'activity-new.json',json.dumps(dict(schemaVersion='acg.fresh-scoped-activity.v1',policy=m.operation.POLICY))),artifact(tmp/'case-new.json',json.dumps(dict(schemaVersion='acg.fresh-case.v1',port='rst_ni',value=1)))


def liberty(control='clear : "!RN";',extra=''):
    text='''library (selected) {
cell (BUF) {pin (A) {direction : input;}
pin (Y) {direction : output;function : "A";}}
cell (HI) {pin (Y) {direction : output;function : "1";}}
cell (LO) {pin (Y) {direction : output;function : "0";}}
cell (FF) {ff (IQ,IQN) {clocked_on : "CLK";next_state : "D";'''+control+'''}
pin (CLK) {direction : input;}pin (D) {direction : input;}pin (RN) {direction : input;}}
cell (LATCH) {latch (IQ,IQN) {data_in : "D";enable : "!G";}
pin (D) {direction : input;}pin (G) {direction : input;}}
'''+extra+'}'
    return text.replace('} pin','}\npin').replace('}pin','}\npin')


def module():return dict(ports={'rst_ni':dict(direction='input',bits=[2])},cells={'scope':{'type':'$scopeinfo'},'ff':dict(type='FF',connections={'RN':[2]}),'latch':dict(type='LATCH',connections={})})


def report(tmp,control='clear : "!RN";',mod=None,extra=''):
    a,c=policies(tmp);l=artifact(tmp/'selected.lib',liberty(control,extra))
    return m.activity_report(l,module() if mod is None else mod,m.policy_semantics(a,c))


def test_exact_policy_ignores_no_historical_authority(tmp_path):
    a,c=policies(tmp_path);expected=m.policy_semantics(a,c)
    old=dict(schema='acg.scoped-async-runtime-policy.v1',policy=m.operation.POLICY,sourceMapping='not-authority',mapped={},baseSdc={},branches={'old':'not-authority'},helpers=[])
    old=artifact(tmp_path/'legacy.json',json.dumps(old))
    assert m.policy_semantics(old,c)['policy']==expected['policy']
    value=m.read(a);value['unrelated']=1
    with pytest.raises(ValueError):m.policy_semantics(artifact(tmp_path/'extra.json',json.dumps(value)),c)


@pytest.mark.parametrize('field,value',[('inactiveLevel',True),('freshProcessRequired',1),('inputActivityPerCycle',.2),('asyncDuty',0)])
def test_semantic_changes_and_numeric_boolean_substitution_fail(tmp_path,field,value):
    a,c=policies(tmp_path);v=m.read(a);v['policy'][field]=value
    with pytest.raises(ValueError):m.policy_semantics(artifact(tmp_path/'bad.json',json.dumps(v)),c)


@pytest.mark.parametrize('case',[{'schemaVersion':'acg.fresh-case.v1','port':'rst_ni','value':0},{'schemaVersion':'acg.fresh-case.v1','port':'other','value':1},{'schemaVersion':'acg.fresh-case.v1','port':'rst_ni','value':True},{'schemaVersion':'acg.fresh-case.v1','port':'rst_ni','value':1,'extra':0}])
def test_case_cannot_invert_or_add_hidden_control(tmp_path,case):
    a,_=policies(tmp_path)
    with pytest.raises(ValueError):m.policy_semantics(a,artifact(tmp_path/'badcase.json',json.dumps(case)))


@pytest.mark.parametrize('control',['clear : "!RN";','preset : "!RN";'])
def test_actual_library_derived_clear_or_preset_inactive_high(tmp_path,control):
    r=report(tmp_path,control)
    assert r['records']==[dict(instance='mapped_1',master='FF',asyncPin='RN')]
    assert r['catalog']['LATCH']=='negative-latch'
    hook=m.reset.optimize_hook(m.tap_activity.hook(r,{'plan':None}))
    assert r['policyDigest'] in hook and 'rst_ni' in hook


@pytest.mark.parametrize('control',['clear : "RN";','preset : "RN";','','clear : "!MISSING";','clear : "!RN";preset : "!RN";','clear : "!RN";clear_preset_var1 : "L";'])
def test_unsupported_actual_async_semantics_fail(tmp_path,control):
    with pytest.raises(ValueError):report(tmp_path,control)


@pytest.mark.parametrize('mode',['missing-control','inverted-net','unexpected-master','missing-port'])
def test_actual_mapped_control_authority(tmp_path,mode):
    mod=module()
    if mode=='missing-control':mod['cells']['ff']['connections']={}
    if mode=='inverted-net':mod['cells']['ff']['connections']['RN']=[3]
    if mode=='unexpected-master':mod['cells']['ff']['type']='UNAVAILABLE_FF'
    if mode=='missing-port':mod['ports']={}
    with pytest.raises(ValueError):report(tmp_path,mod=mod)


def readback(r,master='FF',pin='RN',logic='1',instance='mapped_1'):
    hx=lambda s:s.encode().hex()
    return '\n'.join(['ACG_SEQ_COUNT 2','ACG_SEQ\t'+hx(instance)+'\t'+hx(master)+'\tasync-ff','ACG_SEQ\t'+hx('mapped_2')+'\t'+hx('LATCH')+'\tnegative-latch','ACG_SCOPE_BEGIN '+r['policyDigest'],'ACG_ASYNC\t'+'\t'.join([hx(instance),hx(master),hx(pin),logic,'0','1','propagated']),'ACG_SCOPE_END '+r['policyDigest']])


def test_actual_hook_readback_requires_current_graph(tmp_path):
    r=report(tmp_path);assert m.activity_readback(readback(r),r)['observedAsyncPins']==1
    for kw in ({'master':'OTHER'},{'pin':'OTHER'},{'logic':'0'},{'instance':'old_instance'}):
        with pytest.raises(ValueError):m.activity_readback(readback(r,**kw),r)


def test_structural_script_selected_truth_and_same_policy(tmp_path):
    l=artifact(tmp_path/'selected.lib',liberty());branch=dict(library=l,allowedMasters=['BUF','HI','LO','FF','LATCH','TAP'],masterSpec={x:{'sizeUm':[1,2]} for x in ['BUF','HI','LO','FF','LATCH','TAP']},roles=dict(cts_buffer=['BUF','Y'],tie_high=[dict(cell='HI',pin='Y')],tie_low=[dict(cell='LO',pin='Y')]))
    req=dict(effective=dict(branches={'reference':branch}));text=m.structural_script(req,'reference',tmp_path)
    for token in ('set_max_transition 0.5 [current_design]','set_max_capacitance 0.04 [current_design]','set_max_fanout 20 [current_design]','repair_tie_fanout -separation 0','set_case_analysis 1 [get_ports rst_ni]','-sink_clustering_size 20','-sink_clustering_max_diameter 50','-buf_list','is_buffer','dont_use','check_placement -verbose'):assert token in text
    assert 'TAP' in text # physical inventory includes the selected external tap
    branch['roles']['tie_high']=[dict(cell='LO',pin='Y')]
    with pytest.raises(ValueError):m.structural_script(req,'reference',tmp_path)


@pytest.fixture
def prepared(place_prepared,monkeypatch):
    s,_,place_input,place_req=place_prepared
    folder=m.flow.stage_path(s.root,'cts');folder.mkdir()
    previous=artifact(s.tmp/'cts-prior.json','{}')
    monkeypatch.setattr(m.flow,'predecessor',lambda *a:previous)
    stage=m.flow.write_new(folder/'stage-input.json',m.flow.identity(s.run,'cts',previous))
    recipe=m.read(s.recipe);a,c=policies(folder);recipe['common'].update(activity=a,case=c)
    # Source parser tests above exercise the actual native inputs. Here only
    # the absent upstream actual-placement and actual unit-parser boundary is intercepted.
    base=m.read(place_req)['effective'];pair=dict(status='AUTHENTICATED_FRESH_STRUCTURAL_PLACEMENT_PAIR',request=place_req,effective=base,branches={})
    receipt=dict(branches={});mapped=dict(branches={});observation={'actual-current-unit':1}
    for b in m.proof.BRANCHES:
        work=m.flow.stage_path(s.root,'placement')/'native'/(b+'-place')
        actual=dict(checkpoint=artifact(work/'placed.odb'),reservation=artifact(m.flow.stage_path(s.root,'floorplan')/'native'/b/'reservation.json','{"plan":null}'),after=artifact(work/'after.json','{}'),legalPlacement=True)
        result=artifact(work/'result.json',json.dumps(actual));pair['branches'][b]=actual
        receipt['branches'][b]=dict(result=result,nativeLog=artifact(work/'native.log','actual units'),commandUnitsReadback=observation)
        mapped['branches'][b]=dict(mappedJson=artifact(folder/(b+'-mapped.json'),json.dumps(dict(modules={'top':module()}))))
    pair['receipt']=artifact(m.flow.stage_path(s.root,'placement')/'native'/'receipt.json',json.dumps(receipt))
    # The mocked predecessor still declares every file its synthetic view reads,
    # so the real verification transaction can fence the entire fixture.
    previous=artifact(Path(previous['path']),json.dumps(dict(recipe=recipe,pair=pair,mapped=mapped)))
    Path(stage['path']).write_text(json.dumps(m.flow.identity(s.run,'cts',previous)))
    stage=m.ref(stage['path'])
    monkeypatch.setattr(m,'predecessor',lambda *a:(m.read(stage),m.read(s.run),recipe,s.root,copy.deepcopy(pair),mapped))
    monkeypatch.setattr(m,'closure',lambda:[m.ref(m.__file__)])
    monkeypatch.setattr(m.units,'verify',lambda text:observation)
    monkeypatch.setattr(m,'activity_report',lambda l,mod,semantics:dict(selectedLiberty=l,semantics=semantics,records=[]))
    request=m.prepare(stage,folder/'prepared'/'request.json')
    return s,pair,stage,request


def test_real_prepare_deep_and_native_shallow_paths(prepared):
    s,pair,stage,r=prepared;req=m.read(r)
    assert m.recheck(req)==pair['effective'] and m.recheck(req,False)==pair['effective']
    assert req['placementReceipt']==pair['receipt'] and req['stageInput']==stage
    assert not {'installedProbe','recoveryRequest','baseRequest'}&set(req)
    with pytest.raises(FileExistsError):m.prepare(stage,Path(r['path']))


@pytest.mark.parametrize('field',['bounds','policy','effective','common','placementReceipt','source','sources','predecessor','nativeRoot'])
def test_resigned_policy_and_checkpoint_injection_fail(prepared,field):
    req=m.read(prepared[3]);req[field]={}
    with pytest.raises((ValueError,TypeError)):m.recheck(req)


def test_native_shallow_does_not_repeat_deep_ancestry(prepared,monkeypatch):
    req=m.read(prepared[3]);monkeypatch.setattr(m,'predecessor',lambda *a:(_ for _ in ()).throw(AssertionError('deep walk')))
    assert m.recheck(req,False)==req['effective']
    req['nativeRoot']='/unrelated'
    with pytest.raises(ValueError):m.recheck(req,False)


def test_native_throw_seals_failure_and_does_not_dispatch_successor(prepared,monkeypatch):
    s,_,_,r=prepared;req=m.read(r);out=Path(req['nativeRoot'])
    l=artifact(s.tmp/'cts-lease.json',json.dumps(m.lease_shape(r,out,8)))
    monkeypatch.setattr(m.os,'sched_getaffinity',lambda _: {8});calls=[]
    def fail(argv,log,timeout,process):
        calls.append(argv);process.update(exitCode=1,groupAbsent=True,liveMembers=[])
        raise RuntimeError('intercepted native failure')
    monkeypatch.setattr(m.fresh_lifecycle,'run_native',fail)
    with pytest.raises(RuntimeError):m.execute(r,l,out)
    sealed=m.read(m.ref(out/'receipt.json'))
    assert len(calls)==1 and sealed['status']=='FAILED' and sealed['inputsUnchanged'] is True
    assert list(sealed['branches'])==['reference']
    with pytest.raises(FileExistsError):m.execute(r,l,out)


def test_phase_evidence_requires_complete_checkpoint_before_activity():
    names=['load','restore','structural-cts','write-structural','serialized-before-activity','scoped-activity','reports','final-units','complete']
    phases=[dict(phase=n,elapsedSeconds=float(i)) for i,n in enumerate(names)]
    log='\n'.join('ACG_FRESH_CTS_PHASE '+p['phase']+' '+str(p['elapsedSeconds']) for p in phases)
    assert m.phase_readback(phases,log)==phases
    for bad in (phases[:-1],[*phases[:4],*phases[5:]],list(reversed(phases)),[dict(p,elapsedSeconds=float('nan')) for p in phases]):
        with pytest.raises(ValueError):m.phase_readback(bad,log)
    with pytest.raises(ValueError):m.phase_readback(phases,log.replace('serialized-before-activity','reports'))


def test_current_floorplan_tap_ledger_render_view_is_source_bound_and_immutable():
    # apply_floorplan/prepare_native emits plan+audit, without actualTapMaster.
    import tap_reservation_v2 as taps
    master=dict(name='TAP',width=460,height=2720,site='unithd',siteWidth=460,pg={'VGND':'VSS','VPWR':'VDD'})
    plan=taps.reserve_plan([dict(bbox=[0,0,56000,2720],orient='R0',site='unithd',siteWidth=460)],master,1000)
    raw=dict(plan=plan,audit={'status':'ACTUAL_RESERVATIONS_EXACT'})
    original=copy.deepcopy(raw)
    spec={'TAP':dict(pins={},pg=master['pg'],sizeUm=[.46,2.72],site='unithd')}
    view=m.activity_reservation(raw,spec)
    assert raw==original and 'actualTapMaster' not in raw
    assert view['actualTapMaster']==dict(name='TAP',pg=master['pg'])
    assert m.activity_reservation({'plan':None},{})=={'plan':None}
    for wrong in ({}, {'TAP':dict(pins={'A':'A'},pg=master['pg'])}, {'TAP':dict(pins={},pg={'VPWR':'VDD'})}):
        with pytest.raises(ValueError):m.activity_reservation(raw,wrong)
    forged=copy.deepcopy(raw);forged['plan']['insertions'][0]['pg']={'VGND':'VDD','VPWR':'VSS'}
    with pytest.raises(ValueError):m.activity_reservation(forged,spec)


def test_reservation_origin_requires_exact_floorplan_branch_and_hash(tmp_path,monkeypatch):
    monkeypatch.setattr(m.flow,'stage_path',lambda root,stage:root/stage)
    root=tmp_path/'run'; path=root/'floorplan'/'native'/'reference'/'reservation.json'
    good=artifact(path,'{"plan":null}')
    m.checked_floorplan_reservation(root,'reference',good)
    wrong=artifact(root/'placement'/'native'/'reference-place'/'reservation.json','{"plan":null}')
    with pytest.raises(ValueError):m.checked_floorplan_reservation(root,'reference',wrong)
    wrong=artifact(root/'floorplan'/'native'/'treatment'/'reservation.json','{"plan":null}')
    with pytest.raises(ValueError):m.checked_floorplan_reservation(root,'reference',wrong)
    wrong=artifact(path.parent/'other.json','{"plan":null}')
    with pytest.raises(ValueError):m.checked_floorplan_reservation(root,'reference',wrong)
    path.write_text('{"plan":"tampered"}')
    with pytest.raises(ValueError):m.checked_floorplan_reservation(root,'reference',good)
