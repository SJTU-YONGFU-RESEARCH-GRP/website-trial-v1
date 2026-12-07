"""Actual standalone supervisor + parent wait boundary using harmless child only."""
import os
from pathlib import Path
import pytest
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof
import fresh_invocation_supervisor_v1 as supervisor


def test_actual_parent_witness_and_supervisor_cleanup(tmp_path):
    python=Path('/usr/bin/python3.12')
    if not python.is_file():pytest.skip('pinned fixture Python absent')
    runner=tmp_path/'runner.py';runner.write_text('import sys\nprint("harmless controller",flush=True)\n')
    request=flow.write_new(tmp_path/'request.json',{})
    cpu=min(os.sched_getaffinity(0))
    lease_value={'cpu':cpu,'threads':1}
    lease=flow.write_new(tmp_path/'lease.json',lease_value)
    spec=supervisor.specification(request,lease,proof.reference(python),proof.reference(runner),
        'rtl-map',tmp_path/'native',cpu,5,tmp_path/'supervisor',lease_value,cleanup_seconds=1)
    spec_ref=flow.write_new(tmp_path/'spec.json',spec)
    observation=flow._launch_supervisor(spec_ref,request,tmp_path)
    result=supervisor.verify(spec_ref,observation['completion'],observation['parentExit'])
    assert result['status']=='SUCCESS'
    assert observation['parentExit']['groupAbsent'] is True
    assert result['controller']['launchAffinity']==[cpu]
    assert not proof.live_group_members(observation['supervisorIdentity']['pgid'])
    forged=dict(observation['parentExit'],exitCode=1)
    with pytest.raises(ValueError):supervisor.verify(spec_ref,observation['completion'],forged)
    assert supervisor.verify_cleanup(spec_ref,observation['completion'],observation['parentExit'])['groupAbsent']
