"""Actual harmless supervisor completion and historical source-drift recovery."""
import json
import os
from pathlib import Path
import subprocess
import sys
import signal
import pytest
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof
import fresh_invocation_supervisor_v1 as supervisor
from test_paired_staged_flow_v1 import setup


def sealed(s, failed_preflight=False):
    folder=flow.stage_path(s.root,'rtl-map');folder.mkdir()
    native=folder/'native'
    source=Path(s.common['rtl'][0]['path'])
    request=flow.write_new(folder/'request.json',dict(source=proof.reference(source)))
    cpu=min(os.sched_getaffinity(0))
    lease_value=dict(cpu=cpu,threads=1,task='harmless-cleanup-fixture',request=request)
    lease=flow.write_new(folder/'lease.json',lease_value)
    runner=folder/'runner.py'
    runner.write_text('''import json,os,sys
from pathlib import Path
request={'path':sys.argv[3],'sha256':sys.argv[4]}
lease={'path':sys.argv[5],'sha256':sys.argv[6]}
root=Path(sys.argv[7]);root.mkdir();(root/'reference').mkdir()
(root/'reference'/'native.log').write_text('harmless actual process completed\\n')
p={'pid':os.getpid(),'pgid':os.getpgrp(),'groupAbsent':True,'liveMembers':[],
   'argv':sys.argv,'elapsedSeconds':0.01}
(root/'receipt.json').write_text(json.dumps({'request':request,'lease':lease,
 'status':'HARMLESS_FIXTURE_ONLY','eligibleForFlow':False,'eligibleForPpa':False,
 'branches':{'reference':{'process':p}}}))
''')
    if failed_preflight:runner.write_text('import sys; sys.exit(1)\n')
    # Use the real controller argv/execution/parent wait, no mocked context.
    spec=supervisor.specification(request,lease,proof.reference(Path('/usr/bin/python3.12')),
        proof.reference(runner),'rtl-map',native,cpu,5,folder/'supervisor',lease_value,cleanup_seconds=1)
    sr=flow.write_new(folder/'spec.json',spec)
    observed=flow._launch_supervisor(sr,s.run,s.root)
    if failed_preflight:
        assert supervisor.verify_cleanup(sr,observed['completion'],observed['parentExit'])['status']=='FAILED'
        with pytest.raises(ValueError):supervisor.verify(sr,observed['completion'],observed['parentExit'])
    else:
        assert supervisor.verify(sr,observed['completion'],observed['parentExit'])['status']=='SUCCESS'
    base=flow.identity(s.run,'rtl-map',None)
    stage_input=flow.write_new(folder/'stage-input.json',base)
    intent=flow.write_new(folder/'intent.json',dict(base,stageInput=stage_input,
        producerRequest=request,nativeRoot=str(native),status='PREPARED'))
    dispatch=flow.write_new(folder/'dispatch.json',dict(base,intent=intent,lease=lease,
        status='ATTEMPTED_NO_AUTOMATIC_RETRY'))
    receipt=None if failed_preflight else proof.reference(native/'receipt.json')
    if not failed_preflight:
        p=proof.read(receipt)['branches']['reference']['process']
        log=proof.reference(native/'reference'/'native.log')
    terminal=flow.write_new(folder/'terminal.json',dict(base,dispatch=dispatch,producerReceipt=receipt,
        nativeLogs={} if failed_preflight else {'reference':log},status='CONTROLLER_RETURNED_NOT_A_SCIENTIFIC_VERDICT'))
    observed_ref=flow.write_new(folder/'supervisor-exit.json',dict(schemaVersion='acg.fresh-stage-supervisor-exit.v1',
        run=s.run,stage='rtl-map',dispatch=dispatch,**observed))
    result=supervisor.verify_cleanup(sr,observed['completion'],observed['parentExit'])
    cleanup=flow.write_new(folder/'cleanup.json',dict(schemaVersion='acg.fresh-stage-cleanup.v1',run=s.run,
        stage='rtl-map',intent=intent,dispatch=dispatch,terminal=terminal,
        native=(dict(status='FAILED_CONTROLLER_OWNED_TREE_CLEAN',supervisorObservation=observed_ref,producerReceipt=None,eligibleForFlow=False,eligibleForPpa=False) if failed_preflight else dict(status='TERMINAL_NATIVE_GROUPS_CLEAN',branches={'reference':dict(pid=p['pid'],pgid=p['pgid'],nativeLog=log)},
            scientificStatus='HARMLESS_FIXTURE_ONLY',eligibleForFlow=False,eligibleForPpa=False)),
        supervisor=dict(observation=observed_ref,spec=sr,completion=observed['completion'],
            supervisorIdentity=observed['supervisorIdentity'],result=result),
        status='OWNED_ATTEMPT_CLEAN',eligibleForFlow=False,eligibleForPpa=False))
    claim=flow.write_new(folder/'cpu-claim.json',dict(schemaVersion='acg.fresh-stage-cpu-claim.v1',
        run=s.run,stage='rtl-map',pool=None,cpu=cpu,ownerPid=os.getpid()))
    flow.write_new(folder/'cpu-release.json',dict(schemaVersion='acg.fresh-stage-cpu-release.v1',
        claim=claim,status='OWNED_SUPERVISOR_CLEAN',cleanup=cleanup))
    owner=s.tmp/'owner.json';owner.write_text(json.dumps(dict(claim=claim)))
    return folder,owner,cpu,runner


def test_actual_completed_release_survives_execution_source_drift(setup):
    folder,owner,cpu,runner=sealed(setup)
    assert flow._prior_cpu_owner_clean(owner,cpu)
    # Actual bytes drift: strict scientific context and execution validation
    # now fail, while cleanup-only original identity + live OS audit still pass.
    runner.write_text('# upgraded controller; never executed\n')
    Path(setup.common['rtl'][0]['path']).write_text('module upgraded; endmodule')
    with pytest.raises(ValueError):flow.context(setup.run)
    assert flow._prior_cpu_owner_clean(owner,cpu)
    assert flow._prior_cpu_owner_clean(owner,cpu)
    assert not (folder/'verified.json').exists()


def test_incomplete_attempt_never_recovers_after_drift(setup):
    folder,owner,cpu,runner=sealed(setup)
    (folder/'cpu-release.json').unlink()
    runner.write_text('# upgraded\n')
    assert flow._prior_cpu_owner_clean(owner,cpu) is False


def test_changed_sealed_cleanup_bytes_are_rejected(setup):
    folder,owner,cpu,_=sealed(setup)
    path=folder/'cleanup.json';value=json.loads(path.read_text());value['status']='FORGED'
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError):flow._prior_cpu_owner_clean(owner,cpu)


def test_native_log_mutation_invalidates_historical_release(setup):
    folder,owner,cpu,_=sealed(setup)
    (folder/'native'/'reference'/'native.log').write_text('tampered')
    with pytest.raises(ValueError):flow._prior_cpu_owner_clean(owner,cpu)


def test_supervisor_seal_missing_is_not_parent_absence_authority(setup):
    folder,owner,cpu,_=sealed(setup)
    (folder/'supervisor'/'completion.json').unlink()
    with pytest.raises((ValueError,FileNotFoundError)):flow._prior_cpu_owner_clean(owner,cpu)


def test_actual_live_native_group_blocks_even_resealed_cleanup(setup):
    folder,owner,cpu,_=sealed(setup)
    child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(15)'],start_new_session=True)
    try:
        rp=folder/'native'/'receipt.json';r=json.loads(rp.read_text())
        r['branches']['reference']['process'].update(pid=child.pid,pgid=child.pid)
        rp.write_text(json.dumps(r));new_receipt=proof.reference(rp)
        tp=folder/'terminal.json';t=json.loads(tp.read_text());t['producerReceipt']=new_receipt
        tp.write_text(json.dumps(t));new_terminal=proof.reference(tp)
        cp=folder/'cleanup.json';c=json.loads(cp.read_text());c['terminal']=new_terminal
        c['native']['branches']['reference'].update(pid=child.pid,pgid=child.pid)
        cp.write_text(json.dumps(c));new_cleanup=proof.reference(cp)
        release=folder/'cpu-release.json';v=json.loads(release.read_text());v['cleanup']=new_cleanup
        release.write_text(json.dumps(v))
        with pytest.raises(ValueError,match='native group remains live'):
            flow._prior_cpu_owner_clean(owner,cpu)
    finally:
        os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=3)


def test_actual_failed_preflight_release_has_no_scientific_authority(setup):
    folder,owner,cpu,runner=sealed(setup,failed_preflight=True)
    assert flow._prior_cpu_owner_clean(owner,cpu)
    clean=proof.read(proof.reference(folder/'cleanup.json'))
    assert clean['native']['producerReceipt'] is None
    assert clean['native']['eligibleForFlow'] is False
    assert not (folder/'verified.json').exists()
    # Original source drift does not revoke proven cleanup, nor grant PASS.
    runner.write_text('# changed after genuine failed wait\n')
    assert flow._prior_cpu_owner_clean(owner,cpu)


def test_failed_preflight_release_rejects_forged_parent_evidence(setup):
    folder,owner,cpu,runner=sealed(setup,failed_preflight=True)
    observed=folder/'supervisor-exit.json'
    value=json.loads(observed.read_text());value['parentExit']['argv']=['forged']
    observed.write_text(json.dumps(value))
    with pytest.raises(ValueError):flow._prior_cpu_owner_clean(owner,cpu)


def test_initial_cleanup_rejects_success_without_producer_receipt(setup,monkeypatch):
    folder,owner,cpu,runner=sealed(setup,failed_preflight=True)
    intent_ref=proof.reference(folder/'intent.json');intent=proof.read(intent_ref)
    # This test isolates the cleanup status guard after the actual harmless
    # controller attempt; scientific producer validation is not the authority.
    monkeypatch.setattr(flow,'validate_intent',lambda *args:(intent_ref,intent))
    monkeypatch.setattr(flow,'supervisor_cleanup',lambda *args:{'result':{'status':'SUCCESS'}})
    with pytest.raises(ValueError,match='missing producer receipt contradicts'):
        flow.verify_cleanup(setup.run,'rtl-map')
    assert not (folder/'verified.json').exists()


def test_sealed_release_uses_original_supervisor_identity_after_snapshot_move(setup, monkeypatch):
    import types
    import fresh_stage_cleanup_reaudit_v1 as audit
    folder, owner, cpu, _ = sealed(setup, failed_preflight=True)
    copied = setup.tmp/'relocated-supervisor.py'
    copied.write_bytes(Path(supervisor.__file__).read_bytes())
    moved = types.ModuleType('_moved_supervisor')
    moved.__file__ = str(copied)
    exec(compile(copied.read_bytes(),str(copied),'exec'),moved.__dict__)
    monkeypatch.setattr(audit,'supervisor',moved)
    assert flow._prior_cpu_owner_clean(owner,cpu)
    assert not (folder/'verified.json').exists()
    copied.write_text('# unreviewed implementation\n')
    with pytest.raises(ValueError,match='implementation is not reviewed'):
        flow._prior_cpu_owner_clean(owner,cpu)


def test_no_inner_attempt_is_distinct_and_rechecks_absence(setup):
    folder=flow.stage_path(setup.root,'rtl-map');folder.mkdir()
    flow.write_new(folder/'intent.json',dict(flow.identity(setup.run,'rtl-map',None),
        nativeRoot=str(folder/'native'),status='PREPARED'))
    ref=flow.no_inner_attempt_receipt(setup.run,'rtl-map')
    value=proof.read(ref)
    assert value['requiresOuterCleanup'] is True
    assert value['status']=='NO_INNER_ATTEMPT_NOT_A_PROCESS_CLEANUP'
    assert value['eligibleForFlow'] is False
    assert flow.no_inner_attempt_receipt(setup.run,'rtl-map')==ref
    (folder/'cpu-claim.json').write_text('{}')
    with pytest.raises(ValueError,match='inner attempt ownership'):
        flow.no_inner_attempt_receipt(setup.run,'rtl-map')
