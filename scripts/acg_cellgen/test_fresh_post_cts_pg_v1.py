"""Synthetic host contracts and harmless process lifecycle; no EDA evidence."""
import copy,json,os,sys
from pathlib import Path
from types import SimpleNamespace as N
import pytest
import fresh_post_cts_pg_v1 as f


def artifact(p,value):
    p.write_text(json.dumps(value) if isinstance(value,(dict,list)) else value)
    return f.ref(p)


def effective(tmp_path,monkeypatch):
    refs={n:artifact(tmp_path/n,n) for n in ('openroad','rc','sdc','reference-lib','reference-lef','treatment-lib','treatment-lef')}
    common={n:refs[n] for n in ('rc','sdc')}
    monkeypatch.setattr(f.proof,'toolchain_openroad',lambda c:refs['openroad'])
    recipe=dict(common=common,branches={b:dict(liberty=refs[b+'-lib'],lef=refs[b+'-lef']) for b in f.proof.BRANCHES})
    e=dict(openroad=refs['openroad'],setRC=refs['rc'],branches={b:dict(library=refs[b+'-lib'],lefs=[refs[b+'-lef']],additionalLefs=[],allowedMasters=['BUF'],masterSpec={'BUF':{'sizeUm':[1.,2.]}},manifest={'renderedSdc':refs['sdc']}) for b in f.proof.BRANCHES})
    return e,recipe


def test_exact_common_and_library_only_branches(tmp_path,monkeypatch):
    e,r=effective(tmp_path,monkeypatch)
    assert f.validate_effective(e,r)==e
    for mutate in (lambda x:x.update(setRC=x['openroad']),lambda x:x['branches']['treatment'].update(library=x['branches']['reference']['library']),lambda x:x['branches']['reference'].update(additionalLefs=[r['branches']['treatment']['lef']]),lambda x:x['branches']['reference']['manifest'].update(renderedSdc=x['openroad'])):
        bad=copy.deepcopy(e);mutate(bad)
        with pytest.raises(ValueError):f.validate_effective(bad,r)


@pytest.mark.parametrize('bad',[[True,2],[float('nan'),2],[0,2],[-1,2],[1],['1',2]])
def test_invalid_master_dimensions(tmp_path,monkeypatch,bad):
    e,r=effective(tmp_path,monkeypatch);e['branches']['reference']['masterSpec']['BUF']['sizeUm']=bad
    with pytest.raises(ValueError,match='dimensions'):f.validate_effective(e,r)


def test_no_silent_unknown_or_duplicate_selected_master(tmp_path,monkeypatch):
    e,r=effective(tmp_path,monkeypatch)
    for allowed in (['BUF','UNKNOWN'],['BUF','BUF']):
        e['branches']['reference']['allowedMasters']=allowed
        with pytest.raises(ValueError,match='complete selected'):f.validate_effective(e,r)


def test_request_rederived_not_caller_authority(tmp_path,monkeypatch):
    original={'stageInput':{},'branches':{'reference':{},'treatment':{}},'policy':f.POLICY}
    monkeypatch.setattr(f,'derived',lambda _:copy.deepcopy(original))
    good=artifact(tmp_path/'good.json',original);assert f.recheck(good)==original
    bad=copy.deepcopy(original);bad['branches']['treatment']['historicalOdb']='old.odb'
    with pytest.raises(ValueError,match='predecessor'):f.recheck(artifact(tmp_path/'bad.json',bad))


def test_current_run_predecessor_must_match_before_upstream_import(monkeypatch):
    monkeypatch.setattr(f.flow,'verify_stage',lambda *a:{'producerRequest':'current'})
    monkeypatch.setattr(f,'read',lambda r:{'producerRequest':'historical'})
    with pytest.raises(ValueError,match='predecessor differs'):f.predecessor_evidence({'run':{},'predecessor':{}})


def graph():
    return dict(schema='acg.pdn-landing-readback.v1',qualification='geometry_only',union={'exact':True,'mismatches':[]},pgGraph={n:dict(seedCount=2,allSeedsReachMet5=True,unconnectedSeedIndexes=[]) for n in ('VDD','VSS')})


def test_graph_requires_independent_both_supplies_and_exact_union():
    assert f.require_graph(graph()) is None
    for mutate in (lambda x:x.update(status='CHECKPOINT_ONLY',qualification=None),lambda x:x['pgGraph'].pop('VSS'),lambda x:x['union'].update(exact=False),lambda x:x['union'].update(mismatches=['short']),lambda x:x['pgGraph']['VDD'].update(seedCount=0),lambda x:x['pgGraph']['VSS'].update(allSeedsReachMet5=False,unconnectedSeedIndexes=[1])):
        bad=graph();mutate(bad)
        with pytest.raises(ValueError):f.require_graph(bad)


def test_generation_cannot_masquerade_as_final_pair(tmp_path,monkeypatch):
    out=tmp_path/'native';out.mkdir();request={'stageInput':{},'nativeRoot':str(out),'runId':'r','recipe':{},'commonLockSha256':'c','predecessor':{}}
    r=artifact(tmp_path/'request.json',request);monkeypatch.setattr(f,'recheck',lambda *a,**k:request)
    receipt=dict(schemaVersion=f.SCHEMA,status='CHECKPOINT_ONLY',request=r,stageInput={},runId='r',recipe={},commonLockSha256='c',predecessor={},inputsUnchanged=True,eligibleForFlow=False,eligibleForPpa=False,branches={b:{} for b in f.proof.BRANCHES},elapsedSeconds=1)
    with pytest.raises(ValueError,match='completed fresh PG pair'):f.verify({},artifact(out/'receipt.json',receipt))


class Shape:
    def __init__(self,layer):self.layer=layer
    def getTechLayer(self):return N(getName=lambda:self.layer)
    def xMin(self):return 0
    def yMin(self):return 0
    def xMax(self):return 10
    def yMax(self):return 10


def term(pin,typ,layers):return N(getName=lambda:pin,getSigType=lambda:typ,getMPins=lambda:[N(getGeometry=lambda:[Shape(x) for x in layers])])
def master(terms,obs=()):return N(getName=lambda:'ACTUAL',getMTerms=lambda:terms,getObstructions=lambda:[Shape(x) for x in obs])


def test_supported_typed_bodies_preserved_not_ignored():
    m=master([term('VPWR','POWER',['met1','nwell']),term('VGND','GROUND',['met1','pwell']),term('A','SIGNAL',['met1'])],['via','met2'])
    assert f.supported_master_geometry(m)


@pytest.mark.parametrize('m,reason',[(master([term('ODD','POWER',['nwell'])]),'ACTUAL/ODD'),(master([term('VPWR','POWER',['li1'])]),'M1 supply seeds: ACTUAL'),(master([term('A','SIGNAL',['unknown'])]),'ACTUAL/A'),(master([],['unknown']),'ACTUAL/OBS'),(master([term('A','SIGNAL',[])]),'ACTUAL/A')])
def test_exact_offending_master_pin_reason(m,reason):
    with pytest.raises(ValueError,match=reason):f.supported_master_geometry(m)


def test_actual_inventory_unknown_master_not_unsupported_catalog(monkeypatch):
    m=N(getName=lambda:'FOREIGN');block=N(getInsts=lambda:[N(getMaster=lambda:m)])
    with pytest.raises(ValueError,match='missing selected source specification: FOREIGN'):f.inventory(block,None,{})


def test_actual_inventory_orientation_and_dimension_fail_separately():
    m=N(getName=lambda:'ACTUAL',getWidth=lambda:1000,getHeight=lambda:2000)
    inst=N(getMaster=lambda:m,getOrient=lambda:'MX',getName=lambda:'i')
    b=N(getInsts=lambda:[inst]);t=N(getDbUnitsPerMicron=lambda:1000)
    with pytest.raises(ValueError,match='orientation: ACTUAL/i'):f.inventory(b,t,{'ACTUAL':{'sizeUm':[1,2]}})
    with pytest.raises(ValueError,match='dimensions differ: ACTUAL'):f.inventory(b,t,{'ACTUAL':{'sizeUm':[2,2]}})


def execution_case(tmp_path,monkeypatch,command):
    out=tmp_path/'native';r=artifact(tmp_path/'request.json','synthetic request')
    req=dict(nativeRoot=str(out),stageInput={},runId='r',recipe={},commonLockSha256='c',predecessor={})
    monkeypatch.setattr(f,'recheck',lambda *a,**k:req)
    cpu=next(iter(os.sched_getaffinity(0)));lease=artifact(tmp_path/'lease.json',f.lease_shape(r,out,cpu))
    monkeypatch.setattr(f.os,'sched_getaffinity',lambda _: {cpu})
    calls=[]
    def argv(*a):calls.append(a[3]);return [sys.executable,'-c',command]
    monkeypatch.setattr(f,'native_argv',argv)
    return out,r,lease,calls


def test_real_harmless_child_failure_stops_before_successor(tmp_path,monkeypatch):
    out,r,l,calls=execution_case(tmp_path,monkeypatch,'raise SystemExit(7)')
    with pytest.raises(RuntimeError,match='no automatic retry'):f.execute(r,l,out)
    value=f.read(f.ref(out/'receipt.json'));p=value['branches']['reference']['reconnect']['process']
    assert calls==['reconnect'] and p['exitCode']==7 and p['groupAbsent'] and p['liveMembers']==[]
    assert value['status']=='FAILED' and value['failure']['type']=='RuntimeError'
    assert not (out/'treatment').exists() and not f.proof.live_group_members(p['pgid'])


def test_real_harmless_timeout_kills_owned_group_and_retains_failure(tmp_path,monkeypatch):
    out,r,l,calls=execution_case(tmp_path,monkeypatch,'import time;time.sleep(5)')
    monkeypatch.setitem(f.CAPS,'reconnect',.05)
    with pytest.raises(f.subprocess.TimeoutExpired):f.execute(r,l,out)
    value=f.read(f.ref(out/'receipt.json'));p=value['branches']['reference']['reconnect']['process']
    assert calls==['reconnect'] and p['exitCode'] is None and p['groupAbsent'] and p['liveMembers']==[]
    assert value['status']=='FAILED' and value['failure']['type']=='TimeoutExpired'
    assert not f.proof.live_group_members(p['pgid'])


def test_wrong_lease_or_affinity_fails_before_child(tmp_path,monkeypatch):
    out,r,l,calls=execution_case(tmp_path,monkeypatch,'raise SystemExit(0)')
    changed=f.read(l);changed['serialCalls']=5;l=artifact(tmp_path/'bad-lease.json',changed)
    with pytest.raises(ValueError,match='allocation'):f.execute(r,l,out)
    assert not calls and not out.exists()


def test_selected_source_hash_tamper_rejected(tmp_path):
    r=artifact(tmp_path/'a','original');Path(r['path']).write_text('changed')
    with pytest.raises(ValueError):f.placement.direct_refs({'checkpoint':r})


def test_six_serial_native_children_no_sta_or_eligibility():
    assert f.BOUNDS['serialCalls']==6 and f.BOUNDS['nativeSecondsPerCall']==[240,1200,1200]*2
    assert sum(f.BOUNDS['nativeSecondsPerCall'])+6*4<5500
    assert f.POLICY['sta'] is False and f.POLICY['scope']=='geometry_only'


def test_real_harmless_serial_children_complete_six_in_order(tmp_path,monkeypatch):
    out,r,l,calls=execution_case(tmp_path,monkeypatch,'raise SystemExit(0)')
    monkeypatch.setattr(f,'generation_request',lambda *a:{'synthetic':True})
    monkeypatch.setattr(f,'readback_request',lambda *a:{'synthetic':True})
    observed=[]
    def validate(req,r,b,phase,work):
        observed.append((b,phase));work.mkdir();f.flow.write_new(work/'phase-result.json',{'synthetic':True})
    monkeypatch.setattr(f,'validate_phase',validate)
    result=f.execute(r,l,out);value=f.read(result)
    assert observed==[(b,p) for b in f.proof.BRANCHES for p in f.PHASES]
    assert calls==list(f.PHASES)*2 and value['status']=='GEOMETRY_ONLY_PG_PAIR'
    assert value['eligibleForFlow'] is False and value['eligibleForPpa'] is False
    assert all(i['process']['groupAbsent'] and not f.proof.live_group_members(i['process']['pgid']) for branch in value['branches'].values() for i in branch.values())


def test_phase_byte_change_cannot_be_accepted(tmp_path):
    work=tmp_path/'reconnect';work.mkdir();r=artifact(tmp_path/'request.json','fixture')
    physical=artifact(work/'physical.json',{'masterCounts':{'BUF':1}})
    result=dict(schemaVersion=f.SCHEMA,status='RECONNECTED_ONLY',request=r,branch='reference',phase='reconnect',eligibleForFlow=False,eligibleForPpa=False,physical=physical)
    artifact(work/'phase-result.json',result);Path(physical['path']).write_text('tampered')
    with pytest.raises(ValueError,match='changed'):f.validate_phase({},r,'reference','reconnect',work)


def test_partial_pair_missing_readback_is_not_accepted(tmp_path,monkeypatch):
    out=tmp_path/'native';out.mkdir();request=dict(stageInput={},nativeRoot=str(out),runId='r',recipe={},commonLockSha256='c',predecessor={})
    r=artifact(tmp_path/'request.json',request);monkeypatch.setattr(f,'recheck',lambda *a,**k:request)
    lease=artifact(tmp_path/'lease.json',f.lease_shape(r,out,7))
    receipt=dict(schemaVersion=f.SCHEMA,status='GEOMETRY_ONLY_PG_PAIR',request=r,lease=lease,stageInput={},runId='r',recipe={},commonLockSha256='c',predecessor={},inputsUnchanged=True,eligibleForFlow=False,eligibleForPpa=False,branches={b:{'reconnect':{},'generate':{}} for b in f.proof.BRANCHES},elapsedSeconds=1)
    with pytest.raises(ValueError,match='independent PG phases'):f.verify({},artifact(out/'receipt.json',receipt))


def test_current_cts_retains_current_placement_reservation(tmp_path,monkeypatch):
    e,recipe=effective(tmp_path,monkeypatch);root=tmp_path/'run';root.mkdir()
    stages=lambda root,s:root/s
    monkeypatch.setattr(f.flow,'stage_path',stages)
    stage=artifact(tmp_path/'stage-input.json',{})
    run={'runId':'r','recipe':{},'commonLockSha256':'c'};intent={'run':{},'predecessor':{}}
    monkeypatch.setattr(f,'context',lambda r:(intent,run,recipe,root))
    branches={}
    for b in f.proof.BRANCHES:
        c=root/'cts'/'native'/b;c.mkdir(parents=True)
        p=root/'floorplan'/'native'/b;p.mkdir(parents=True)
        branches[b]={'checkpoint':artifact(c/'4_cts.odb','fixture'),'reservation':artifact(p/'reservation.json',{'plan':None})}
    pair={'status':'AUTHENTICATED_FRESH_STRUCTURAL_CTS_PAIR','stageInput':{'path':str(root/'cts'/'stage-input.json')},'effective':e,'branches':branches,'request':{},'receipt':{}}
    monkeypatch.setattr(f,'predecessor_evidence',lambda _:pair);monkeypatch.setattr(f,'closure',lambda:[])
    assert f.derived(stage)['branches']==branches
    wrong=tmp_path/'historical';wrong.mkdir();branches['reference']['reservation']=artifact(wrong/'reservation.json',{'plan':None})
    with pytest.raises(ValueError):f.derived(stage)


def graceful_child(tmp_path):
    ready=tmp_path/'child-ready.json';term=tmp_path/'child-term.json'
    script=f'''import json,signal,sys,time
from pathlib import Path
blocked=sorted(int(s) for s in signal.pthread_sigmask(signal.SIG_BLOCK, []))
def stop(s,f):
 Path({str(term)!r}).write_text(json.dumps({{'signal':s,'blocked':blocked}}))
 sys.exit(0)
signal.signal(signal.SIGTERM,stop)
Path({str(ready)!r}).write_text(json.dumps(blocked))
while True:time.sleep(.01)
'''
    return script,ready,term


def wait_file(path):
    import time
    deadline=time.monotonic()+2
    while not path.exists() and time.monotonic()<deadline:time.sleep(.005)
    assert path.exists(),'harmless child never initialized'


def test_registration_failure_reaps_unregistered_child_with_graceful_term(tmp_path,monkeypatch):
    script,ready,term=graceful_child(tmp_path)
    out,r,l,calls=execution_case(tmp_path,monkeypatch,script)
    write=f.flow.write_new
    def fail_registration(path,value):
        if Path(path).name=='reconnect-process.json':
            wait_file(ready)
            raise OSError('injected process registration failure')
        return write(path,value)
    monkeypatch.setattr(f.flow,'write_new',fail_registration)
    with pytest.raises(OSError,match='registration failure'):f.execute(r,l,out)
    receipt=f.read(f.ref(out/'receipt.json'));p=receipt['branches']['reference']['reconnect']['process']
    assert calls==['reconnect'] and not (out/'reference'/'reconnect-process.json').exists()
    assert json.loads(term.read_text())['signal']==f.signal.SIGTERM
    blocked=json.loads(ready.read_text())
    assert not set(blocked)&{int(f.signal.SIGTERM),int(f.signal.SIGINT),int(f.signal.SIGALRM)}
    assert p['cleanupExitCode']==0 and p['groupAbsent'] and not f.proof.live_group_members(p['pgid'])


def test_actual_controller_sigterm_gracefully_stops_child_and_restores_handlers(tmp_path,monkeypatch):
    import threading
    script,ready,term=graceful_child(tmp_path);out,r,l,calls=execution_case(tmp_path,monkeypatch,script)
    saved={s:f.signal.getsignal(s) for s in (f.signal.SIGTERM,f.signal.SIGINT,f.signal.SIGALRM)}
    def interrupt():
        wait_file(ready);os.kill(os.getpid(),f.signal.SIGTERM)
    sender=threading.Thread(target=interrupt);sender.start()
    try:
        with pytest.raises(KeyboardInterrupt,match='cancelled'):f.execute(r,l,out)
    finally:sender.join(timeout=3)
    p=f.read(f.ref(out/'receipt.json'))['branches']['reference']['reconnect']['process']
    assert not sender.is_alive() and term.exists() and calls==['reconnect']
    assert p['cleanupExitCode']==0 and p['groupAbsent']
    assert {s:f.signal.getsignal(s) for s in saved}==saved


def test_delayed_deep_preflight_consumes_native_remaining_budget(tmp_path,monkeypatch):
    import time
    out,r,l,calls=execution_case(tmp_path,monkeypatch,'import time;time.sleep(5)')
    original=f.recheck
    def delayed(*a,**k):
        if k.get('deep',True):time.sleep(.2)
        return original(*a,**k)
    monkeypatch.setattr(f,'recheck',delayed);monkeypatch.setitem(f.BOUNDS,'wallSeconds',4.3)
    value=f.read(l);value['wallSeconds']=4.3;l=artifact(tmp_path/'short-lease.json',value)
    popen=f.subprocess.Popen;waits=[]
    def launch(*a,**k):
        p=popen(*a,**k);wait=p.wait
        def observed(timeout=None):
            waits.append(timeout);return wait(timeout=timeout)
        p.wait=observed;return p
    monkeypatch.setattr(f.subprocess,'Popen',launch)
    with pytest.raises(f.subprocess.TimeoutExpired):f.execute(r,l,out)
    assert 0<waits[0]<.16 # approximately .1 s; preflight is not given a fresh .3 s
    value=f.read(f.ref(out/'receipt.json'))
    assert value['elapsedSeconds']>=.4 and value['status']=='FAILED'


def test_sigalrm_during_registration_is_deferred_until_child_is_owned(tmp_path,monkeypatch):
    script,ready,term=graceful_child(tmp_path);out,r,l,calls=execution_case(tmp_path,monkeypatch,script)
    write=f.flow.write_new
    def alarm_registration(path,value):
        result=write(path,value)
        if Path(path).name=='reconnect-process.json':
            wait_file(ready);os.kill(os.getpid(),f.signal.SIGALRM)
        return result
    monkeypatch.setattr(f.flow,'write_new',alarm_registration)
    with pytest.raises(TimeoutError,match='external deadline'):f.execute(r,l,out)
    p=f.read(f.ref(out/'receipt.json'))['branches']['reference']['reconnect']['process']
    assert (out/'reference'/'reconnect-process.json').exists()
    assert term.exists() and p['cleanupExitCode']==0 and p['groupAbsent']


def test_pending_term_during_cleanup_is_delivered_after_group_is_gone(tmp_path,monkeypatch):
    script,ready,term=graceful_child(tmp_path)
    descendant=tmp_path/"descendant.pid"
    script=script.replace("import json,signal,sys,time", "import json,signal,sys,time,subprocess")
    script=script.replace("signal.signal(signal.SIGTERM,stop)", f"child=subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(30)']);Path({str(descendant)!r}).write_text(str(child.pid))\nsignal.signal(signal.SIGTERM,stop)")
    out,r,l,calls=execution_case(tmp_path,monkeypatch,script)
    write=f.flow.write_new
    def fail_registration(path,value):
        if Path(path).name == "reconnect-process.json":
            wait_file(ready)
            raise OSError("trigger protected cleanup")
        return write(path,value)
    monkeypatch.setattr(f.flow,"write_new",fail_registration)
    live=f.proof.live_group_members
    sent=[]
    def during_cleanup(pgid):
        result=live(pgid)
        if not sent:
            sent.append(pgid)
            os.kill(os.getpid(),f.signal.SIGTERM)
            assert f.signal.SIGTERM in f.signal.sigpending()
        return result
    monkeypatch.setattr(f.proof,"live_group_members",during_cleanup)
    with pytest.raises(KeyboardInterrupt,match="cancelled"):
        f.execute(r,l,out)
    receipt=f.read(f.ref(out/"receipt.json"))
    proc=receipt["branches"]["reference"]["reconnect"]["process"]
    assert receipt["status"]=="FAILED" and calls==["reconnect"]
    assert term.exists() and sent==[proc["pgid"]] and proc["groupAbsent"]
    assert not live(proc["pgid"])
    descendant_pid=int(descendant.read_text())
    assert descendant_pid not in {member.get("pid") for member in live(proc["pgid"])}


def test_reservation_origin_requires_exact_floorplan_branch_and_hash(tmp_path,monkeypatch):
    monkeypatch.setattr(f.flow,'stage_path',lambda root,stage:root/stage)
    root=tmp_path/'run';path=root/'floorplan'/'native'/'reference'/'reservation.json'
    path.parent.mkdir(parents=True)
    good=artifact(path,{'plan':None});f.checked_floorplan_reservation(root,'reference',good)
    (root/'placement'/'native'/'reference-place').mkdir(parents=True)
    wrong=artifact(root/'placement'/'native'/'reference-place'/'reservation.json',{'plan':None})
    with pytest.raises(ValueError):f.checked_floorplan_reservation(root,'reference',wrong)
    (root/'floorplan'/'native'/'treatment').mkdir(parents=True)
    wrong=artifact(root/'floorplan'/'native'/'treatment'/'reservation.json',{'plan':None})
    with pytest.raises(ValueError):f.checked_floorplan_reservation(root,'reference',wrong)
    path.write_text('{"plan":"tampered"}')
    with pytest.raises(ValueError):f.checked_floorplan_reservation(root,'reference',good)
