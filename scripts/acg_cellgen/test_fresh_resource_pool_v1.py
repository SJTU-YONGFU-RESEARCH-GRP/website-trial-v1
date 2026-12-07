"""Harmless actual parent-death resource ownership fixture; no EDA."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
import pytest
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof


def test_parent_sigkill_never_reclaims_live_detached_child(tmp_path,monkeypatch):
    locks=tmp_path/'locks';locks.mkdir()
    run_path=tmp_path/'run.json';run_path.write_text(json.dumps({'root':str(tmp_path)}));run=proof.reference(run_path)
    pool_path=tmp_path/'pool.json';pool_path.write_text('{}');pool=proof.reference(pool_path)
    stage=flow.stage_path(tmp_path,'repair');stage.mkdir()
    claim_path=stage/'cpu-claim.json'
    claim_path.write_text(json.dumps(dict(schemaVersion='acg.fresh-stage-cpu-claim.v1',run=run,
        stage='repair',pool=pool,cpu=11,ownerPid=1)))
    claim=proof.reference(claim_path)
    # The fixture parent has the same flock + durable pointer-before-launch
    # ordering as acquire_cpu, then starts a genuinely detached harmless child.
    script='''import fcntl,json,os,subprocess,sys,time
from pathlib import Path
root=Path(sys.argv[1]); claim=json.loads(sys.argv[2]); h=(root/'cpu-11.lock').open('a+')
fcntl.flock(h,fcntl.LOCK_EX)
(root/'cpu-11-owner.json').write_text(json.dumps({'claim':claim}))
p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],start_new_session=True)
(root/'child.json').write_text(json.dumps({'pid':p.pid,'pgid':p.pid}))
while True:time.sleep(.05)
'''
    parent=subprocess.Popen([sys.executable,'-c',script,str(locks),json.dumps(claim)])
    child=None
    try:
        deadline=time.monotonic()+5
        while not (locks/'child.json').exists():
            if time.monotonic()>deadline:raise AssertionError('fixture child not registered')
            time.sleep(.02)
        child=json.loads((locks/'child.json').read_text())['pid']
        os.kill(parent.pid,signal.SIGKILL);parent.wait(timeout=3)
        assert proof.live_group_members(child)
        monkeypatch.setattr(flow,'context',lambda ref:({}, {},tmp_path))
        assert flow._prior_cpu_owner_clean(locks/'cpu-11-owner.json',11) is False
        # The OS lock is free after parent death, but durable identity blocks reuse.
        import fcntl
        with (locks/'cpu-11.lock').open('a+') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        # A forged boolean release does not recover the core.
        (stage/'cpu-release.json').write_text(json.dumps({'status':'OWNED_SUPERVISOR_CLEAN'}))
        with pytest.raises(ValueError,match='release differs'):
            flow._prior_cpu_owner_clean(locks/'cpu-11-owner.json',11)
    finally:
        if parent.poll() is None:parent.kill();parent.wait()
        if child:
            try:os.killpg(child,signal.SIGKILL)
            except ProcessLookupError:pass


def test_status_only_release_cannot_reclaim_cpu(tmp_path):
    run_path=tmp_path/'run.json';run_path.write_text(json.dumps({'root':str(tmp_path)}));run=proof.reference(run_path)
    stage=flow.stage_path(tmp_path,'repair');stage.mkdir()
    claim=flow.write_new(stage/'cpu-claim.json',dict(schemaVersion='acg.fresh-stage-cpu-claim.v1',
        run=run,stage='repair',pool={},cpu=11,ownerPid=os.getpid()))
    owner=tmp_path/'owner.json';owner.write_text(json.dumps({'claim':claim}))
    clean=flow.write_new(stage/'cleanup.json',{'status':'fixture-boundary-only'})
    flow.write_new(stage/'cpu-release.json',dict(schemaVersion='acg.fresh-stage-cpu-release.v1',
        claim=claim,status='OWNED_SUPERVISOR_CLEAN',cleanup=clean))
    with pytest.raises((KeyError,ValueError)):
        flow._prior_cpu_owner_clean(owner,11)
