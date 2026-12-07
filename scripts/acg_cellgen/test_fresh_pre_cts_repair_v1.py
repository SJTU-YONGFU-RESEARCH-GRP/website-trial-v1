"""Host-only producer contracts; intercepted native boundaries are not evidence."""
import copy
import json
from pathlib import Path
import pytest
import fresh_pre_cts_repair_v1 as m
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof
from test_paired_staged_flow_v1 import setup, artifact


@pytest.fixture
def prepared(setup,monkeypatch):
    s=setup
    folder=flow.stage_path(s.root,'repair');folder.mkdir()
    previous=artifact(s.tmp/'previous.json',json.dumps({'marker':'verified boundary'}))
    monkeypatch.setattr(flow,'predecessor',lambda run,stage:previous)
    ident=flow.identity(s.run,'repair',previous)
    stage_input=flow.write_new(folder/'stage-input.json',ident)
    eff=dict(openroad=proof.toolchain_openroad(s.common),setRC=s.common['rc'],branches={})
    for name in proof.BRANCHES:
        native=flow.stage_path(s.root,'initial-placement')/'native'/name
        eff['branches'][name]=dict(placedCheckpoint=artifact(native/'placed.odb'),
            reservation=artifact(native/'reservation.json','{"plan":null}'),
            library=s.branches[name]['liberty'],lefs=[s.branches[name]['lef']],additionalLefs=[],
            roles={'cts_buffer':['BUF','Y']},allowedMasters=['BUF'],masterSpec={'BUF':{}},
            manifest={'renderedSdc':s.common['sdc']})
    # Intercepted upstream evidence still declares every actually read file;
    # arbitrary files in an output directory are no longer implicit inputs.
    Path(previous['path']).write_text(json.dumps(eff))
    previous=proof.reference(previous['path'])
    Path(stage_input['path']).write_text(json.dumps(flow.identity(s.run,'repair',previous)))
    stage_input=proof.reference(stage_input['path'])
    monkeypatch.setattr(m,'predecessor_evidence',lambda intent:copy.deepcopy(eff))
    monkeypatch.setattr(m,'closure',lambda:[m.ref(m.__file__)])
    request=m.prepare(stage_input,folder/'prepared'/'request.json')
    return s,eff,stage_input,request


def test_prepare_actual_shape_no_historical_authority(prepared):
    s,eff,stage,r=prepared
    req=m.read(r)
    assert m.recheck(req)==eff
    assert req['stageInput']==stage and req['predecessor']==m.read(stage)['predecessor']
    assert not {'baseRequest','originalRequest','recoveryReceipt','effectiveRequest'} & set(req)
    with pytest.raises(FileExistsError):m.prepare(stage,Path(r['path']))


@pytest.mark.parametrize('key,value',[('maxTransitionNs',0.1),('maxCapacitancePf',0.4),('maxFanout',21)])
def test_common_constraints_cannot_be_resigned(prepared,key,value):
    req=m.read(prepared[3]);req['policy']=dict(req['policy'],**{key:value});req['policyDigest']=m.digest(req['policy'])
    with pytest.raises(ValueError):m.recheck(req)


@pytest.mark.parametrize('change',['sdc','rc','lib','lef','extra','checkpoint','branch','roles'])
def test_derived_view_rejects_hidden_input_changes(prepared,change):
    s,eff,stage,r=prepared;b=eff['branches']['treatment']
    other=artifact(s.tmp/'other')
    if change=='sdc':b['manifest']['renderedSdc']=other
    elif change=='rc':eff['setRC']=other
    elif change=='lib':b['library']=other
    elif change=='lef':b['lefs']=[other]
    elif change=='extra':b['additionalLefs']=[other]
    elif change=='checkpoint':b['placedCheckpoint']=other
    elif change=='branch':eff['branches']['treatment']=copy.deepcopy(eff['branches']['reference'])
    else:b['roles']={}
    with pytest.raises(ValueError):m.validate_effective(eff,m.read(s.recipe),s.root)


def owner(prepared):
    s,_,_,r=prepared;req=m.read(r)
    lease=dict(schemaVersion='acg.scheduler.allocation.v1',task='fresh-pre-cts-repair-v1',
        plan=r,planSha256=r['sha256'],output=req['nativeRoot'],**m.BOUNDS,maxSeconds=600,cpu=8)
    return artifact(s.tmp/'lease.json',json.dumps(lease))


@pytest.mark.parametrize('key,value',[('cpu',True),('threads',2),('task','common-prects-data-repair-v4'),('wallSeconds',601)])
def test_lease_is_exact_and_not_historical(prepared,key,value):
    l=owner(prepared);value0=m.read(l);value0[key]=value
    Path(l['path']).write_text(json.dumps(value0));l=m.ref(l['path'])
    with pytest.raises(ValueError):m.verify_lease(prepared[3],l,m.read(prepared[3])['nativeRoot'],{8})


def test_failed_native_always_seals_and_cannot_repeat(prepared,monkeypatch):
    import cts_checkpoint_v2 as cts
    r=prepared[3];req=m.read(r);l=owner(prepared)
    monkeypatch.setattr(m.os,'sched_getaffinity',lambda pid:{8})
    calls=[]
    def broken(argv,log,timeout,process):
        calls.append(argv);process.update(pid=123,pgid=123,exitCode=1,groupAbsent=True,liveMembers=[])
        Path(log).write_text('native failed')
        raise RuntimeError('native failure')
    monkeypatch.setattr(cts,'run_native',broken)
    with pytest.raises(RuntimeError,match='native failure'):m.execute(r,l,req['nativeRoot'])
    receipt=m.read(m.ref(Path(req['nativeRoot'])/'receipt.json'))
    assert receipt['status']=='FAILED' and receipt['inputsUnchanged']
    assert receipt['branches']['reference']['process']['exitCode']==1
    assert len(calls)==1 and 'treatment' not in receipt['branches']
    with pytest.raises(FileExistsError):m.execute(r,l,req['nativeRoot'])
    assert len(calls)==1


def test_restore_uses_exact_common_sdc_rc_and_explicit_units(prepared):
    text=m.render_restore(prepared[1],'reference')
    assert prepared[0].common['sdc']['path'] in text and prepared[0].common['rc']['path'] in text
    assert 'set_cmd_units -time ns -capacitance pF' in text
    assert 'set_input_transition 0.1' in text and 'unset_propagated_clock' in text


def test_buffer_insertion_commands_are_measured_project_targets():
    text=m.insertion_commands('library (l) {\ncell (BUF) {\npin (Y) {direction : output;}\n}\n}', ['BUF'])
    assert 'set_max_transition 0.5 [current_design]' in text
    assert 'set_max_capacitance 0.04 [current_design]' in text
    assert 'set_max_fanout 20 [current_design]' in text
    assert text.rstrip().endswith('repair_design -verbose')


def test_science_labels_cannot_bypass_actual_receipt(prepared):
    s,_,stage,r=prepared;req=m.read(r);out=Path(req['nativeRoot']);out.mkdir()
    fake=dict(status='PAIRED_FRESH_INSERTION_ONLY',request=r,lease=owner(prepared))
    rr=flow.write_new(out/'receipt.json',fake)
    with pytest.raises(ValueError):m.verify(stage,rr)


def test_missing_real_predecessor_never_uses_diagnostic_checkpoint(setup,monkeypatch):
    intent={'run':setup.run}
    monkeypatch.setattr(flow,'verify_stage',lambda *args: (_ for _ in ()).throw(NotImplementedError('upstream missing')))
    with pytest.raises(NotImplementedError,match='upstream missing'):m.predecessor_evidence(intent)


def native_record(prepared):
    from test_common_prects_data_repair_v1 import buffered
    s,_,_,r=prepared;req=m.read(r)
    req['effective']['branches']['reference']['allowedMasters']=['INV','BUF']
    work=Path(req['nativeRoot'])/'reference';work.mkdir(parents=True)
    before,after=buffered()
    constraint='set_max_transition 0.5 [current_design]\nset_max_capacitance 0.04 [current_design]\nset_max_fanout 20 [current_design]\n'
    cap={'status':'AREA_ONLY_NOT_LEGALIZED','legalPlacement':False}
    value=dict(schemaVersion=m.SCHEMA,status='COMPLETED_INSERTION_ONLY',request=r,
        branch='reference',stage='insert',policyDigest=req['policyDigest'],
        activity=m.POLICY['activity'],power=m.POLICY['power'],legalPlacement=False,
        eligibleForFlow=False,eligibleForPpa=False,insertionSeal=None,
        sourceCheckpoint=req['effective']['branches']['reference']['placedCheckpoint'],
        checkpoint=artifact(work/'repair-design.odb'),
        before=artifact(work/'before.json',json.dumps(before)),
        after=artifact(work/'after.json',json.dumps(after)),capacity=cap,
        capacityReport=artifact(work/'capacity.json',json.dumps(cap)),
        constraintExport=artifact(work/'actual-constraints.sdc',constraint),
        constraintReadback=artifact(work/'constraints-readback.json',json.dumps(m.constraints_readback(constraint))),
        constraints=m.constraints_readback(constraint),
        topology=m.base.audit_topology(before,after,'BUF','Y',{'INV','BUF'}))
    return req,r,work,value


def test_native_result_replays_real_selected_buffer_graph(prepared):
    req,r,work,value=native_record(prepared)
    assert m.validate_stage(req,r,'reference',work,'ACG_REPAIR_INSERTION_SERIALIZED',value)==value


@pytest.mark.parametrize('change',['schema','scope','marker','source','sdc','fixedtap','pg','graph','checkpoint'])
def test_native_result_rejects_authenticated_but_invalid_observations(prepared,change):
    req,r,work,value=native_record(prepared);text='ACG_REPAIR_INSERTION_SERIALIZED'
    if change=='schema':value['schemaVersion']='acg.common-prects-data-repair.v4'
    elif change=='scope':value['legalPlacement']=True
    elif change=='marker':text+='\nACG_REPAIR_INSERTION_SERIALIZED'
    elif change=='source':value['sourceCheckpoint']=artifact(work/'borrowed.odb')
    elif change=='sdc':value['constraints']['values']['set_max_fanout']=21
    elif change=='checkpoint':value['checkpoint']=artifact(work/'other.odb')
    else:
        after=m.read(value['after'])
        if change=='fixedtap':after['instances']['tap']['bbox'][0]=5
        elif change=='pg':after['instances']['u']['pg']['VDD']['net']='VSS'
        else:after['terminals']['I:v/A']['net']='disconnected'
        Path(value['after']['path']).write_text(json.dumps(after));value['after']=m.ref(value['after']['path'])
    with pytest.raises(ValueError):m.validate_stage(req,r,'reference',work,text,value)


def test_retention_hash_exception_does_not_hide_failed_completion(prepared,monkeypatch):
    import cts_checkpoint_v2 as cts
    r=prepared[3];req=m.read(r);lease=owner(prepared)
    monkeypatch.setattr(m.os,'sched_getaffinity',lambda pid:{8})
    def broken(argv,log,timeout,process):
        Path(log).write_text('retained failure');raise RuntimeError('native failure')
    monkeypatch.setattr(cts,'run_native',broken)
    real=m.ref
    def bad_ref(path):
        if str(path).endswith('reference.log'):raise ValueError('cannot retain source')
        return real(path)
    monkeypatch.setattr(m,'ref',bad_ref)
    with pytest.raises(RuntimeError,match='native failure'):m.execute(r,lease,req['nativeRoot'])
    out=json.loads((Path(req['nativeRoot'])/'receipt.json').read_text())
    assert out['status']=='FAILED' and 'retentionError' in out


def test_fixed_physical_tap_is_not_a_logical_insertion_candidate():
    text=m.insertion_commands('library (l) {\ncell (BUF) {\npin (Y) {direction : output;}\n}\n}', ['BUF','TAP'])
    assert 'TAP' not in text and 'repair_design -verbose' in text


def test_actual_raw_reservation_uses_loaded_technology_dbu():
    from types import SimpleNamespace
    path=Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-journal-full-twelve-diagnostic-v2/actual/runs/3e4d24ef45526ce6bb55d946b085a19fb4e46b43205eb7c06c64e1826081185b/run/01-initial-placement/native/reference/reservation.json')
    if not path.is_file(): pytest.skip('actual diagnostic reservation unavailable')
    raw=json.loads(path.read_text())
    assert 'dbu' not in raw and raw['plan'] is not None
    master=raw['actualTapMaster']
    db=SimpleNamespace(getTech=lambda:SimpleNamespace(getDbUnitsPerMicron=lambda:1000))
    taps=SimpleNamespace(native_master=lambda database,name:copy.deepcopy(master))
    name,spec=m.repair_tap_inventory(raw,db,taps)
    assert name==master['name'] and spec['sizeUm']==[master['width']/1000,master['height']/1000]
    assert spec['pins']==sorted(master['pg'])
    for bad in (0,-1,None,True):
        db=SimpleNamespace(getTech=lambda:SimpleNamespace(getDbUnitsPerMicron=lambda:bad))
        with pytest.raises(ValueError):m.repair_tap_inventory(raw,db,taps)
    db=SimpleNamespace(getTech=lambda:SimpleNamespace(getDbUnitsPerMicron=lambda:1000))
    altered=copy.deepcopy(raw);altered['actualTapMaster']['width']+=1
    with pytest.raises(ValueError):m.repair_tap_inventory(altered,db,taps)
    altered=copy.deepcopy(raw);altered['plan']['insertions'][0]['master']='other'
    with pytest.raises(ValueError):m.repair_tap_inventory(altered,db,taps)
    altered=copy.deepcopy(raw);del altered['actualTapMaster']
    with pytest.raises(ValueError):m.repair_tap_inventory(altered,db,taps)
    assert m.repair_tap_inventory({'plan':None},db,taps) is None


def test_raw_reservation_without_dbu_is_portably_supported():
    from types import SimpleNamespace
    master={'name':'TAP','width':460,'height':2720,'site':'site',
            'siteWidth':460,'pg':{'VPWR':'VDD','VGND':'VSS'}}
    # Shape follows actual fresh initial-placement reservation: DBU is native
    # technology state, not an added top-level reservation attribute.
    raw={'plan':{'insertions':[{'master':'TAP','bbox':[0,0,460,2720],
                                 'pg':copy.deepcopy(master['pg'])}]},
         'actualTapMaster':copy.deepcopy(master)}
    taps=SimpleNamespace(native_master=lambda db,name:copy.deepcopy(master))
    def db(value):
        return SimpleNamespace(getTech=lambda:SimpleNamespace(getDbUnitsPerMicron=lambda:value))
    assert m.repair_tap_inventory(raw,db(1000),taps)==('TAP',{'sizeUm':[.46,2.72],'pins':['VGND','VPWR']})
    for value in (None,0,-1,True):
        with pytest.raises(ValueError):m.repair_tap_inventory(raw,db(value),taps)
    for mutate in ('missing_master','wrong_master','wrong_ledger','missing_plan','bad_box'):
        altered=copy.deepcopy(raw)
        if mutate=='missing_master':del altered['actualTapMaster']
        elif mutate=='wrong_master':altered['actualTapMaster']['height']+=1
        elif mutate=='wrong_ledger':altered['plan']['insertions'][0]['master']='OTHER'
        elif mutate=='missing_plan':altered['plan']={}
        else:altered['plan']['insertions'][0]['bbox']=[0,0,'bad',2720]
        with pytest.raises((ValueError,TypeError)):m.repair_tap_inventory(altered,db(1000),taps)
