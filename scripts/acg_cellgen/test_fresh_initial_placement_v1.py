"""Host-only synthetic graph/LEF fixtures; not actual placement evidence."""
import copy
import json
from pathlib import Path
import pytest
import fresh_initial_placement_v1 as f


def artifact(path,text):
    path.write_text(text)
    return f.proof.reference(path)


def macro(name,pins=('A','Y'),pg=('VPWR','VGND'),klass='CORE'):
    body=f'MACRO {name}\n CLASS {klass} ;\n SITE testsite ;\n SIZE 1 BY 2 ;\n'
    for p in pins+pg:
        use='POWER' if p in ('VPWR','VPB') else 'GROUND' if p in ('VGND','VNB') else 'SIGNAL'
        direction='INPUT' if p=='A' else 'OUTPUT' if p=='Y' else 'INOUT'
        body+=f' PIN {p}\n DIRECTION {direction} ;\n USE {use} ;\n PORT\n LAYER met1 ;\n RECT 0 0 1 1 ;\n END\n END {p}\n'
    return body+f'END {name}\n'


@pytest.fixture
def case(tmp_path):
    text=macro('BUF',pg=('VPWR','VGND','VPB','VNB'))+macro('HI',pins=('Y',))+macro('LO',pins=('Y',))
    lef=artifact(tmp_path/'selected.lef',text)
    gds=artifact(tmp_path/'source.gds','synthetic fixture only')
    catalog={'schemaVersion':'acg.master-local-body-contact-catalog.v1','masters':{
        n:dict(sourceGds=gds,lef=lef,contacts=[dict(net='VDD'),dict(net='VSS')]) for n in ('BUF','HI','LO')}}
    cat=artifact(tmp_path/'catalog.json',json.dumps(catalog))
    interface=dict(masters={'BUF':{'A':'input','Y':'output'},'HI':{'Y':'output'},'LO':{'Y':'output'}},
        driver=dict(master='BUF',input='A',output='Y'),ties={'0':dict(master='LO',output='Y'),'1':dict(master='HI',output='Y')})
    module=dict(cells={'i':dict(type='BUF',connections={'A':['1'],'Y':[2]})},ports={'Y':dict(bits=[2],direction='output')})
    return tmp_path,lef,cat,interface,module


def test_actual_graph_and_body_pg(case):
    p,lef,cat,i,m=case;s=f.physical_spec(lef,i,m,cat)
    assert s['providerMode']=='builtin' and s['constantBits']==['1']
    assert s['mapping']['BUF']['pg']==dict(VPWR='VDD',VPB='VDD',VGND='VSS',VNB='VSS')
    assert s['allowedMasters']==['BUF','HI','LO'] and not s['tapMaster']


def test_external_uses_unique_loaded_tap(case):
    p,lef,cat,i,m=case
    raw=f.proof.read(cat)
    for x in raw['masters'].values():x.update(contacts=[],localTapGeometryAbsent=True)
    cat=artifact(p/'external.json',json.dumps(raw))
    with pytest.raises(ValueError,match='unique selected-site'):f.physical_spec(lef,i,m,cat)
    extended=artifact(p/'external.lef',Path(lef['path']).read_text()+macro('TAP',pins=(),klass='CORE WELLTAP'))
    s=f.physical_spec(extended,i,m,cat)
    assert s['providerMode']=='external' and s['tapMaster']=='TAP'
    assert s['masterSpec']['TAP']==dict(master='TAP',pins={},pg={'VPWR':'VDD','VGND':'VSS'},site='testsite',sizeUm=[1.,2.])
    assert 'TAP' not in s['mapping'] # contact/provider choice uses logical masters only


def test_unknown_actual_mapped_master_not_catalog_wide_claim(case):
    p,lef,cat,i,m=case
    raw=f.proof.read(cat);raw['masters'].pop('BUF');cat=artifact(p/'incomplete.json',json.dumps(raw))
    with pytest.raises(ValueError,match='inventory unavailable'):f.physical_spec(lef,i,m,cat)


def test_no_master_name_only_contact_equivalence(case):
    p,lef,cat,i,m=case
    bad=artifact(p/'changed.lef',Path(lef['path']).read_text().replace('RECT 0 0 1 1','RECT 0 0 1 1.1',1))
    with pytest.raises(ValueError,match='contact geometry'):f.physical_spec(bad,i,m,cat)


def test_role_property_only_does_not_change_macro_geometry(case):
    p,lef,cat,i,m=case
    annotated=artifact(p/'annotated.lef',Path(lef['path']).read_text().replace(' CLASS CORE ;',' PROPERTY ACG_SUPPORT_ROLE "resize_buffer:Y" ;\n CLASS CORE ;',1))
    assert f.physical_spec(annotated,i,m,cat)['providerMode']=='builtin'


def test_stale_contact_source_fails(case):
    p,lef,cat,i,m=case
    (p/'source.gds').write_text('tampered')
    with pytest.raises(ValueError,match='bytes changed'):f.physical_spec(lef,i,m,cat)


def test_mixed_providers_rejected_without_claim(case):
    p,lef,cat,i,m=case
    raw=f.proof.read(cat);raw['masters']['BUF'].update(contacts=[],localTapGeometryAbsent=True)
    cat=artifact(p/'mixed.json',json.dumps(raw))
    with pytest.raises(ValueError,match='mixed provider'):f.physical_spec(lef,i,m,cat)


def row(x0=0,x1=100):return dict(bbox=[x0,0,x1,10],site='s',siteWidth=1,orient='R0')


def test_capacity_accounts_for_fixed_tap_fragmentation():
    rows=[row()];taps=[dict(bbox=[45,0,55,10])]
    free=f.free_rows(rows,taps)
    assert [r['bbox'] for r in free]==[[0,0,45,10],[55,0,100,10]]
    inst=dict(bbox=[0,0,50,10],site='s')
    assert f.placement.capacity(rows,[inst])['packingWitness']
    with pytest.raises(ValueError,match='fragmentation'):f.placement.capacity(free,[inst])


@pytest.mark.parametrize('rect',[[40,0,60,11],[-1,0,1,10],[20,10,30,20]])
def test_reservation_outside_rows_rejected(rect):
    with pytest.raises(ValueError):f.free_rows([row()],[dict(bbox=rect)])


def test_request_reconstruction_rejects_branch_override(monkeypatch,tmp_path):
    p=tmp_path/'prepared';p.mkdir()
    value=dict(stageInput={'path':'unused','sha256':'unused'},nativeRoot=str(tmp_path/'native'),policy=f.POLICY,branches={'reference':{},'treatment':{}})
    monkeypatch.setattr(f,'derived',lambda r:copy.deepcopy(value))
    ref=artifact(p/'request.json',json.dumps(value));assert f.recheck.__wrapped__(ref)==value
    changed=copy.deepcopy(value);changed['branches']['treatment']['density']=.1
    ref=artifact(p/'request.json',json.dumps(changed))
    with pytest.raises(ValueError,match='changed'):f.recheck.__wrapped__(ref)


def test_exact_shared_allocation_has_no_branch_knobs():
    lease=f.lease_shape({'path':'p','sha256':'h'},'/native',7)
    assert lease['nativeSecondsPerCall']==[300,300] and lease['threads']==1
    assert 'branch' not in lease and f.POLICY['cts'] is False


def test_native_cli_arguments_are_supported(tmp_path):
    request=artifact(tmp_path/'req.json',json.dumps({'openroad':{'path':'/pinned/openroad'}}))
    argv=f.native_argv(request,'reference',tmp_path/'out')
    assert argv[-5:]==['--native',request['path'],request['sha256'],'reference',str(tmp_path/'out')]
    assert '-no_init' in argv and argv[argv.index('-threads')+1]=='1'


def test_foreign_stage_predecessor_not_importable(monkeypatch,tmp_path):
    root=tmp_path/'run';root.mkdir();stage=root/'01-initial-placement';stage.mkdir()
    run={'path':'current-run','sha256':'hash'};prior={'path':'actual-verified','sha256':'verified'}
    expected=dict(schemaVersion=f.proof.SCHEMA,run=run,runId='r',recipe={},commonLockSha256='l',stage='initial-placement',predecessor=prior)
    forged=dict(expected,predecessor={'path':'historical','sha256':'different'})
    ref=artifact(stage/'stage-input.json',json.dumps(forged))
    monkeypatch.setattr(f.flow,'context',lambda r:({}, {},root))
    monkeypatch.setattr(f.flow,'predecessor',lambda r,s:prior)
    monkeypatch.setattr(f.flow,'identity',lambda *a:expected)
    with pytest.raises(ValueError,match='predecessor differs'):f.context(ref)


def test_typed_pg_metadata_cannot_hide_signal_body_pin(case):
    p,lef,cat,i,m=case
    bad=artifact(p/'bad-body.lef',Path(lef['path']).read_text().replace('PIN VPB\n DIRECTION INOUT ;\n USE POWER','PIN VPB\n DIRECTION INOUT ;\n USE SIGNAL'))
    with pytest.raises(ValueError,match='typed PG/signal'):f.physical_spec(bad,i,m,cat)


def test_selected_support_role_is_not_borrowed_name(case):
    p,lef,cat,i,m=case
    i=copy.deepcopy(i);i['driver']['master']='HD_FALLBACK'
    with pytest.raises(ValueError,match='unknown selected'):f.physical_spec(lef,i,m,cat)


def test_overlapping_tap_intervals_rejected():
    with pytest.raises(ValueError,match='overlap'):
        f.free_rows([row()],[dict(bbox=[10,0,20,10]),dict(bbox=[19,0,30,10])])


def test_external_tap_signal_terminal_rejected(case):
    p,lef,cat,i,m=case
    raw=f.proof.read(cat)
    for x in raw['masters'].values():x.update(contacts=[],localTapGeometryAbsent=True)
    cat=artifact(p/'external.json',json.dumps(raw))
    extended=artifact(p/'external.lef',Path(lef['path']).read_text()+macro('TAP',pins=('A',),klass='CORE WELLTAP'))
    with pytest.raises(ValueError,match='non-PG terminal'):f.physical_spec(extended,i,m,cat)


def test_repair_view_uses_verified_current_pair(monkeypatch,tmp_path):
    request=dict(stageInput={'path':'current-stage','sha256':'s'},openroad={'path':'native','sha256':'o'},
        common={'rc':{'path':'rc','sha256':'r'},'sdc':{'path':'sdc','sha256':'s'}},branches={})
    results={};calls=[]
    for b in f.proof.BRANCHES:
        spec=dict(mapping={'BUF':{'sizeUm':[1.,2.]}},masterSpec={'BUF':{'sizeUm':[1.,2.]},'TAP':{'sizeUm':[.5,2.]}},
            roles={'cts_buffer':[{'cell':'BUF','pin':'Y'}]},allowedMasters=['BUF','TAP'])
        request['branches'][b]=dict(spec=spec,library={'path':b+'.lib','sha256':b},lefs=[{'path':b+'.lef','sha256':b}],interface={'driver':{'master':'BUF','output':'Y'}})
        results[b]=dict(placedCheckpoint={'path':b+'.odb','sha256':b},reservation={'path':b+'.reservation','sha256':b})
    monkeypatch.setattr(f,'recheck',lambda r:request)
    def verify(stage,receipt):calls.append((stage,receipt));return request,results
    monkeypatch.setattr(f,'verify',verify)
    result=f.repair_inputs.__wrapped__({'path':'request','sha256':'q'},{'path':'receipt','sha256':'z'})
    assert calls==[(request['stageInput'],{'path':'receipt','sha256':'z'})]
    for b,v in result['branches'].items():
        assert v['roles']['cts_buffer']==['BUF','Y'] and v['masterSpec']['TAP']['sizeUm']==[.5,2.]
        assert v['additionalLefs']==[] and v['lefs']==request['branches'][b]['lefs']
        assert v['manifest']=={'renderedSdc':request['common']['sdc']}


def test_real_cancel_kills_owned_harmless_process_group(tmp_path):
    """Real Python sleeper and descendant only; no EDA/tool invocation."""
    import os,signal,subprocess,sys,time
    root=tmp_path/'native';req=artifact(tmp_path/'request.json',json.dumps({'nativeRoot':str(root)}))
    cpu=min(os.sched_getaffinity(0));lease=artifact(tmp_path/'lease.json',json.dumps(f.lease_shape(req,root,cpu)))
    sleeper=tmp_path/'sleeper.py'
    sleeper.write_text('import signal,subprocess,sys,time\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\nsubprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"])\ntime.sleep(60)\n')
    harness=tmp_path/'harness.py'
    harness.write_text('import sys,os\nsys.path.insert(0,'+repr(str(Path(f.__file__).parent))+')\nimport fresh_initial_placement_v1 as f\nos.sched_setaffinity(0,{'+str(cpu)+'})\nf.recheck=lambda r:f.proof.read(r)\nf.native_argv=lambda *a:[sys.executable,'+repr(str(sleeper))+']\nf.execute('+repr(req)+','+repr(lease)+','+repr(str(root))+')\n')
    proc=subprocess.Popen([sys.executable,str(harness)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    pgid=None
    try:
        deadline=time.monotonic()+5
        while time.monotonic()<deadline and not (root/'reference-process.json').exists():time.sleep(.02)
        process=json.loads((root/'reference-process.json').read_text());pgid=process['pgid']
        time.sleep(.15);proc.send_signal(signal.SIGTERM);proc.communicate(timeout=10)
        receipt=json.loads((root/'receipt.json').read_text())
        assert receipt['status']=='FAILED' and set(receipt['branches'])=={'reference'}
        assert receipt['branches']['reference']['process']['groupAbsent'] is True
        assert f.proof.live_group_members(pgid)==[] and proc.returncode!=0
    finally:
        if proc.poll() is None:proc.kill();proc.communicate(timeout=3)
        if pgid is not None:
            try:os.killpg(pgid,signal.SIGKILL)
            except ProcessLookupError:pass
