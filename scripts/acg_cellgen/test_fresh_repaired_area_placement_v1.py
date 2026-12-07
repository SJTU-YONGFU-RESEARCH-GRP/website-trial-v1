"""Fresh placement host contract; no EDA evidence is created by these tests."""
import copy,json
from pathlib import Path
import pytest
import fresh_repaired_area_placement_v1 as m
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
from test_paired_staged_flow_v1 import setup,artifact
from test_fresh_pre_cts_repair_v1 import prepared as repair_prepared
from test_fresh_repaired_area_floorplan_v1 import prepared as floor_prepared


@pytest.fixture
def prepared(floor_prepared,monkeypatch):
    s,repair_pair,floor_input,floor_request=floor_prepared
    folder=flow.stage_path(s.root,'placement');folder.mkdir()
    previous=artifact(s.tmp/'previous-placement.json','{}')
    monkeypatch.setattr(flow,'predecessor',lambda *a:previous)
    stage=flow.write_new(folder/'stage-input.json',flow.identity(s.run,'placement',previous))
    pair=dict(status='AUTHENTICATED_FRESH_FLOORPLAN_PAIR',stageInput=floor_input,
        request=floor_request,effective=repair_pair['effective'],branches={})
    receipt=dict(branches={})
    for b in proof.BRANCHES:
        work=flow.stage_path(s.root,'floorplan')/'native'/b
        actual=dict(checkpoint=artifact(work/'floorplanned.odb'),reservation=artifact(work/'reservation.json','{"plan":null}'),
            after=artifact(work/'after.json','{}'))
        result=artifact(work/'result.json',json.dumps(actual))
        pair['branches'][b]=actual;receipt['branches'][b]=dict(result=result,checkpoint=actual['checkpoint'])
    pair['receipt']=artifact(flow.stage_path(s.root,'floorplan')/'native'/'receipt.json',json.dumps(receipt))
    # Intercepted upstream evidence still declares every actually read file;
    # arbitrary files in an output directory are no longer implicit inputs.
    Path(previous['path']).write_text(json.dumps(pair))
    previous=proof.reference(previous['path'])
    Path(stage['path']).write_text(json.dumps(flow.identity(s.run,'placement',previous)))
    stage=proof.reference(stage['path'])
    monkeypatch.setattr(m,'floor_evidence',lambda *a:copy.deepcopy(pair))
    monkeypatch.setattr(m,'closure',lambda:[m.ref(m.__file__)])
    request=m.prepare(stage,folder/'prepared'/'request.json')
    return s,pair,stage,request


def test_real_prepare_recheck_only_verified_upstream_boundary_intercepted(prepared):
    s,pair,stage,r=prepared;req=m.read(r)
    assert m.recheck(req)==(pair['effective'],pair['branches'])
    assert req['floorplanReceipt']==pair['receipt'] and req['stageInput']==stage
    assert not {'replayPlan','effectiveRequest','recoveryReceipt','floorplanSeal'}&set(req)
    with pytest.raises(FileExistsError):m.prepare(stage,Path(r['path']))


@pytest.mark.parametrize('field',['policy','bounds','openroad','predecessor','branches','floorplanReceipt','effective'])
def test_resigned_request_cannot_replace_policy_or_sources(prepared,field):
    req=m.read(prepared[3]);req[field]={}
    if field=='policy':req['policyDigest']=m.digest({})
    with pytest.raises(ValueError):m.recheck(req)


@pytest.mark.parametrize('mode',['status','run','checkpoint','reservation','after','library','lef','sdc','rc','result'])
def test_actual_fresh_floorplan_bindings_are_not_diagnostic_imports(prepared,monkeypatch,mode):
    s,pair,stage,r=prepared;pair=copy.deepcopy(pair);other=artifact(s.tmp/'other','{}')
    if mode=='status':pair['status']='PAIRED_FLOORPLAN_ONLY_SERIALIZED'
    elif mode=='run':pair['stageInput']=other
    elif mode in ('checkpoint','reservation','after'):pair['branches']['reference'][mode]=other
    elif mode=='library':pair['effective']['branches']['reference']['library']=other
    elif mode=='lef':pair['effective']['branches']['reference']['lefs']=[other]
    elif mode=='sdc':pair['effective']['branches']['reference']['manifest']['renderedSdc']=other
    elif mode=='rc':pair['effective']['setRC']=other
    else:
        raw=m.read(pair['receipt']);raw['branches']['reference']['result']=other
        Path(pair['receipt']['path']).write_text(json.dumps(raw));pair['receipt']=m.ref(pair['receipt']['path'])
    monkeypatch.setattr(m,'floor_evidence',lambda *a:pair)
    with pytest.raises(ValueError):m.derived(stage)


def test_actual_selected_master_inventory_has_no_historical_eight_master_limit(prepared,monkeypatch):
    import cts_checkpoint_v2 as cts
    s,pair,stage,r=prepared;pair=copy.deepcopy(pair)
    for b in proof.BRANCHES:
        derived=pair['effective']['branches'][b]
        derived['allowedMasters']=['BUF']+['cell_'+str(i) for i in range(399)]
        derived['masterSpec']={name:dict(sizeUm=[1,2]) for name in derived['allowedMasters']}
    monkeypatch.setattr(m,'floor_evidence',lambda *a:pair)
    req=m.derived(stage);assert len(req['effective']['branches']['reference']['masterSpec'])==400
    text=cts.inventory_tcl(req['effective']['branches']['reference']['masterSpec'])
    assert 'cell_398' in text and 'BUF' in text


def lease(prepared):
    s,_,_,r=prepared;req=m.read(r)
    return artifact(s.tmp/'placement-lease.json',json.dumps(dict(schemaVersion='acg.scheduler.allocation.v1',
        task='fresh-repaired-area-placement-v1',plan=r,planSha256=r['sha256'],output=req['nativeRoot'],
        **m.BOUNDS,maxSeconds=2100,cpu=8)))


@pytest.mark.parametrize('field,value',[('cpu',True),('threads',2),('wallSeconds',2101),('task','repaired-area-placement-v2')])
def test_exact_lease_and_affinity(prepared,field,value):
    l=lease(prepared);v=m.read(l);v[field]=value;Path(l['path']).write_text(json.dumps(v));l=m.ref(l['path'])
    with pytest.raises(ValueError):m.verify_lease(prepared[3],l,m.read(prepared[3])['nativeRoot'],{8})


def test_native_error_seals_failure_and_successor_never_runs(prepared,monkeypatch):
    import cts_checkpoint_v2 as cts
    s,_,_,r=prepared;req=m.read(r);l=lease(prepared);calls=[]
    monkeypatch.setattr(m.os,'sched_getaffinity',lambda *a:{8})
    def broken(argv,log,timeout,process):
        calls.append(argv);process.update(pid=321,pgid=321,exitCode=1,groupAbsent=True,liveMembers=[])
        Path(log).write_text('native failed');raise RuntimeError('native failed')
    monkeypatch.setattr(cts,'run_native',broken)
    with pytest.raises(RuntimeError,match='native failed'):m.execute(r,l,req['nativeRoot'])
    actual=m.read(m.ref(Path(req['nativeRoot'])/'receipt.json'))
    assert actual['status']=='FAILED' and actual['inputsUnchanged'] and set(actual['branches'])=={'reference'}
    with pytest.raises(FileExistsError):m.execute(r,l,req['nativeRoot'])
    assert len(calls)==1


def test_missing_real_fresh_floorplan_cannot_be_replaced_by_old_receipt(setup,monkeypatch):
    monkeypatch.setattr(flow,'verify_stage',lambda *a:(_ for _ in ()).throw(NotImplementedError('fresh floorplan missing')))
    with pytest.raises(NotImplementedError,match='fresh floorplan missing'):m.floor_evidence({'run':setup.run})


def test_tap_native_master_and_dbu_are_not_inferred_from_historical_ff():
    master=dict(name='actual_provider',width=20,height=30,pg={'VDD':'VDD','VSS':'VSS'})
    reservation=dict(plan=dict(insertions=[dict(name='tap0',master='actual_provider',bbox=[2,3,22,33],pg=master['pg'])]))
    assert m.tap_inventory_spec(reservation,master,1000,'actual_provider')['sizeUm']==[.02,.03]
    bad=copy.deepcopy(reservation);bad['plan']['insertions'][0]['master']='old_tap'
    with pytest.raises(ValueError):m.tap_inventory_spec(bad,master,1000,'actual_provider')


def test_actual_placement_identity_retains_pg_and_fixed_taps():
    from test_common_prects_data_repair_v1 import fixture
    before=fixture();after=copy.deepcopy(before);after['instances']['u']['bbox']=[50,50,60,60]
    m.placement_identity(before,after);m.preserve_original_pg(before,after)
    after['instances']['tap']['bbox'][0]=9
    with pytest.raises(ValueError):m.placement_identity(before,after)


def test_completion_label_cannot_replace_actual_native_pair(prepared):
    s,_,stage,r=prepared;out=Path(m.read(r)['nativeRoot']);out.mkdir()
    rr=flow.write_new(out/'receipt.json',dict(request=r,lease=lease(prepared),status='PAIRED_REFLOORPLANNED_STRUCTURAL_PLACEMENT'))
    with pytest.raises(ValueError):m.verify(stage,rr)


def test_native_recheck_does_not_walk_ancestry_and_detects_direct_mutation(prepared,monkeypatch):
    s,pair,stage,r=prepared;req=m.read(r)
    def forbidden(*args):raise AssertionError('native repeated full ancestry walk')
    monkeypatch.setattr(m,'derived',forbidden)
    monkeypatch.setattr(m,'floor_evidence',forbidden)
    assert m.recheck(req,deep=False)==(pair['effective'],pair['branches'])
    Path(req['branches']['reference']['checkpoint']['path']).write_text('changed')
    with pytest.raises(ValueError):m.recheck(req,deep=False)


def test_controller_retains_deep_predecessor_verification(prepared,monkeypatch):
    req=m.read(prepared[3]);calls=[];original=m.derived
    def observed(stage):calls.append(stage);return original(stage)
    monkeypatch.setattr(m,'derived',observed)
    m.recheck(req)
    assert calls==[req['stageInput']]


def test_native_recheck_rejects_resigned_policy(prepared):
    req=m.read(prepared[3]);req['policy']={};req['policyDigest']=m.digest({})
    with pytest.raises(ValueError):m.recheck(req,deep=False)
