"""Host tests only: native boundary fixtures never establish flow eligibility."""
import copy,json
from pathlib import Path
import pytest
import fresh_repaired_area_floorplan_v1 as m
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof
from test_paired_staged_flow_v1 import setup,artifact
from test_fresh_pre_cts_repair_v1 import prepared as repair_prepared


@pytest.fixture
def prepared(repair_prepared,monkeypatch):
    s,effective,repair_input,repair_request=repair_prepared
    folder=flow.stage_path(s.root,'floorplan');folder.mkdir()
    previous=artifact(s.tmp/'previous-floorplan.json','{}')
    monkeypatch.setattr(flow,'predecessor',lambda *args:previous)
    stage=flow.write_new(folder/'stage-input.json',flow.identity(s.run,'floorplan',previous))
    receipt=artifact(flow.stage_path(s.root,'repair')/'native'/'receipt.json','{}')
    pair=dict(status='AUTHENTICATED_FRESH_INSERTION_PAIR',stageInput=repair_input,
        request=repair_request,receipt=receipt,effective=effective,branches={})
    for name in proof.BRANCHES:
        work=flow.stage_path(s.root,'repair')/'native'/name
        pair['branches'][name]=dict(checkpoint=artifact(work/'repair-design.odb'),
            after=artifact(work/'after.json','{}'))
    monkeypatch.setattr(m,'repair_evidence',lambda *args:copy.deepcopy(pair))
    fixture_plan=artifact(folder/'fixture-plan.json',json.dumps({'tracks':s.common['tracks']}))
    monkeypatch.setattr(m.installed,'verify_fixture',lambda *args:{'plan':fixture_plan})
    monkeypatch.setattr(m,'closure',lambda:[m.ref(m.__file__)])
    # Intercepted upstream evidence still declares every actually read file;
    # arbitrary files in an output directory are no longer implicit inputs.
    Path(previous['path']).write_text(json.dumps(dict(pair=pair,fixturePlan=fixture_plan)))
    previous=proof.reference(previous['path'])
    Path(stage['path']).write_text(json.dumps(flow.identity(s.run,'floorplan',previous)))
    stage=proof.reference(stage['path'])
    request=m.prepare(stage,folder/'prepared'/'request.json')
    return s,pair,stage,request


def test_real_prepare_recheck_with_only_verified_boundary_intercepted(prepared):
    s,pair,stage,r=prepared;req=m.read(r)
    assert m.recheck(req)==pair['effective']
    assert req['contactCatalog']==proof.physical_support(s.common)['contactCatalog']
    assert req['tracks']==s.common['tracks'] and req['installedFixture']==s.common['floorplanFixture']
    assert not {'replayPlan','effectiveRequest','insertionSeal','recoveryReceipt'}&set(req)
    with pytest.raises(FileExistsError):m.prepare(stage,Path(r['path']))


@pytest.mark.parametrize('field',['policy','tracks','contactCatalog','openroad','predecessor','repairReceipt','branches','bounds'])
def test_resigned_request_cannot_change_common_policy_or_lineage(prepared,field):
    req=m.read(prepared[3]);req[field]={}
    if field=='policy':req['policyDigest']=m.digest({})
    with pytest.raises(ValueError):m.recheck(req)


@pytest.mark.parametrize('mode',['status','run','checkpoint','after','library','sdc','rc'])
def test_real_derivation_rejects_wrong_repair_sources(prepared,monkeypatch,mode):
    s,pair,stage,r=prepared;pair=copy.deepcopy(pair)
    other=artifact(s.tmp/'other','{}')
    if mode=='status':pair['status']='PAIRED_INSERTION_ONLY_EXPERIMENT'
    elif mode=='run':pair['stageInput']=other
    elif mode in ('checkpoint','after'):pair['branches']['reference'][mode]=other
    elif mode=='library':pair['effective']['branches']['reference']['library']=other
    elif mode=='sdc':pair['effective']['branches']['reference']['manifest']['renderedSdc']=other
    else:pair['effective']['setRC']=other
    monkeypatch.setattr(m,'repair_evidence',lambda *a:pair)
    with pytest.raises(ValueError):m.derived(stage)


def lease(prepared):
    s,_,_,r=prepared;req=m.read(r)
    return artifact(s.tmp/'floorplan-lease.json',json.dumps(dict(schemaVersion='acg.scheduler.allocation.v1',
        task='fresh-repaired-area-floorplan-v1',plan=r,planSha256=r['sha256'],output=req['nativeRoot'],
        **m.BOUNDS,maxSeconds=300,cpu=8)))


@pytest.mark.parametrize('field,value',[('cpu',True),('threads',2),('wallSeconds',301),('task','repaired-area-floorplan-v1')])
def test_exact_lease_rejects_old_identity_or_resource_changes(prepared,field,value):
    l=lease(prepared);v=m.read(l);v[field]=value;Path(l['path']).write_text(json.dumps(v));l=m.ref(l['path'])
    with pytest.raises(ValueError):m.verify_lease(prepared[3],l,m.read(prepared[3])['nativeRoot'],{8})


def test_producer_throw_seals_failure_and_never_restarts(prepared,monkeypatch):
    import cts_checkpoint_v2 as cts
    s,_,_,r=prepared;req=m.read(r);l=lease(prepared);calls=[]
    monkeypatch.setattr(m.os,'sched_getaffinity',lambda *a:{8})
    def broken(argv,log,timeout,process):
        calls.append(argv);process.update(pid=234,pgid=234,exitCode=1,groupAbsent=True,liveMembers=[])
        Path(log).write_text('native failed');raise RuntimeError('native failed')
    monkeypatch.setattr(cts,'run_native',broken)
    with pytest.raises(RuntimeError,match='native failed'):m.execute(r,l,req['nativeRoot'])
    result=m.read(m.ref(Path(req['nativeRoot'])/'receipt.json'))
    assert result['status']=='FAILED' and result['inputsUnchanged'] and len(calls)==1
    assert set(result['branches'])=={'reference'}
    with pytest.raises(FileExistsError):m.execute(r,l,req['nativeRoot'])
    assert len(calls)==1


def test_unregistered_real_upstream_is_not_replaced_by_diagnostic(setup,monkeypatch):
    monkeypatch.setattr(flow,'verify_stage',lambda *a:(_ for _ in ()).throw(NotImplementedError('fresh repair unsupported')))
    with pytest.raises(NotImplementedError,match='fresh repair unsupported'):m.repair_evidence({'run':setup.run})


def test_real_common_geometry_kernels_and_exact_nontap_identity():
    from test_repaired_area_floorplan_v3 import fixture
    before,reservation=fixture();old=m.physical.old_tap_names(before,reservation)
    area=m.physical.repaired_area(before,old)
    a=m.physical.floorplan(area,1,1,1000);b=m.physical.floorplan(2*area,1,1,1000)
    assert a['targetCoreAreaDbu2']<b['targetCoreAreaDbu2']
    after=copy.deepcopy(before);after['instances']['acg_reserved_tap_0']['bbox']=[14,0,16,1]
    m.physical.audit_identity(before,after,old,old)
    after['instances']['cell']['pg']={}
    with pytest.raises(ValueError):m.physical.audit_identity(before,after,old,old)


def test_science_label_alone_cannot_complete_stage(prepared):
    s,_,stage,r=prepared;out=Path(m.read(r)['nativeRoot']);out.mkdir()
    rr=flow.write_new(out/'receipt.json',dict(request=r,lease=lease(prepared),status='PAIRED_FLOORPLAN_ONLY_SERIALIZED'))
    with pytest.raises(ValueError):m.verify(stage,rr)


def test_installed_geometry_fixture_does_not_authorize_different_track_source(prepared,monkeypatch):
    s,_,stage,_=prepared
    plan=artifact(flow.stage_path(s.root,'floorplan')/'wrong-fixture-plan.json',json.dumps({'tracks':artifact(s.tmp/'wrong-tracks')}))
    monkeypatch.setattr(m.installed,'verify_fixture',lambda *args:{'plan':plan})
    with pytest.raises(ValueError,match='tracks differ|outside complete fence'):m.derived(stage)
