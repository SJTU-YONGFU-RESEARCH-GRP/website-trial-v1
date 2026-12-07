import json,signal,subprocess
from pathlib import Path
from unittest.mock import Mock
import pytest
import buffer_compose as b
import buffer_native_run as n

SOURCE='.subckt sky130_inverter A Y VDD VSS\nXMP0 Y A VDD VDD sky130_fd_pr__pfet_01v8_hvt w=1u l=0.15u\nXMN0 Y A VSS VSS sky130_fd_pr__nfet_01v8 w=0.65u l=0.15u\n.ends sky130_inverter\n'

def test_reference_exact_topology_and_retained_model_dimensions():
    text,proof=b.reference(SOURCE);cards=[x.split() for x in text.splitlines()[1:-1] if not x.startswith('*')]
    assert len(cards)==4 and len(proof)==4
    assert [c[1:5] for c in cards]==[['n1','A','VDD','VDD'],['n1','A','VSS','VSS'],['Y','n1','VDD','VDD'],['Y','n1','VSS','VSS']]
    assert cards[0][5:]==SOURCE.splitlines()[1].split()[5:]
    assert text.splitlines()[0].split()[2:]==['A','Y','VDD','VSS']

@pytest.mark.parametrize('old,new',[('w=1u','w=2u'),('Y A VDD VDD','Y A VDD VSS'),('A Y VDD VSS','Y A VDD VSS')])
def test_source_identity_changes_rejected(old,new):
    with pytest.raises(ValueError):b.reference(SOURCE.replace(old,new))

def test_def_real_n1_and_physical_pg_gap():
    text=b.definition()
    assert '- n1 ( inv0 Y ) ( inv1 A ) ;' in text
    assert text.count('+ ROUTED met1 140')==2
    assert '( 1890 6100 ) ( 27060 * )' in text
    assert '( 1890 3400 ) ( 27060 * )' in text
    assert 'DO 671 BY 1 STEP 30 0' in text
    assert (b.ORIGINS[1][0]-b.ORIGINS[0][0]-b.WIDTH)==1350
    assert all((x-230)%460==0 for x,y in b.PINS.values())

def test_runner_wrong_go_never_spawns(tmp_path,monkeypatch):
    plan={'schemaVersion':'acg.buffer.native-plan.v1','operation':'route','argv':['/usr/bin/klayout'],'refs':[],'nativeSeconds':120,'cleanupSeconds':5,'threads':1,'outputs':[],'logDirectory':str(tmp_path/'run')}
    monkeypatch.setattr(n,'validate',lambda p:None)
    planpath=tmp_path/'plan.json';planpath.write_text(json.dumps(plan));go=tmp_path/'go.json';go.write_text('{}')
    popen=Mock();monkeypatch.setattr(n.subprocess,'Popen',popen)
    with pytest.raises(ValueError):n.execute(n.ref(planpath),n.ref(go))
    popen.assert_not_called()

def fixture_plan(tmp_path):
    plan={'schemaVersion':'acg.buffer.native-plan.v1','operation':'route','argv':['/usr/bin/klayout'],'refs':[],'nativeSeconds':120,'cleanupSeconds':5,'threads':1,'outputs':[],'logDirectory':str(tmp_path/'run')}
    path=tmp_path/'plan.json';path.write_text(json.dumps(plan));r=n.ref(path)
    go={'schemaVersion':'acg.buffer.owner-go.v1','plan':r,'operation':'route','wallSeconds':125,'threads':1}
    g=tmp_path/'go.json';g.write_text(json.dumps(go));return r,n.ref(g)

def test_spawn_failure_persists_and_no_false_success(tmp_path,monkeypatch):
    r,g=fixture_plan(tmp_path);monkeypatch.setattr(n,'validate',lambda p:None)
    monkeypatch.setattr(n.subprocess,'Popen',Mock(side_effect=OSError('spawn failed')))
    result=n.execute(r,g)
    assert not result['success'] and result['cleanup']['groupEmpty']
    assert 'spawn failed' in result['error'] and (tmp_path/'run/completion.json').is_file()

def test_timeout_always_kills_owned_group(tmp_path,monkeypatch):
    r,g=fixture_plan(tmp_path);monkeypatch.setattr(n,'validate',lambda p:None)
    proc=Mock(pid=99999999);proc.wait.side_effect=[subprocess.TimeoutExpired('native',120),0]
    monkeypatch.setattr(n.subprocess,'Popen',Mock(return_value=proc));kill=Mock(side_effect=[None,ProcessLookupError()])
    monkeypatch.setattr(n.os,'killpg',kill);result=n.execute(r,g)
    assert not result['success'] and result['cleanup']['groupEmpty']
    assert kill.call_args_list[0].args==(proc.pid,signal.SIGKILL)

def test_cleanup_reap_error_still_queries(monkeypatch):
    proc=Mock(pid=99999998);proc.wait.side_effect=subprocess.TimeoutExpired('native',.01)
    kill=Mock(side_effect=[None,ProcessLookupError()]);monkeypatch.setattr(n.os,'killpg',kill)
    result=n.cleanup(proc,n.time.monotonic()+.01)
    assert result['groupEmpty'] and result['errors'] and kill.call_count==2

def test_signal_pending_at_unmask_still_cleans_assigned_child(tmp_path,monkeypatch):
    r,g=fixture_plan(tmp_path);monkeypatch.setattr(n,'validate',lambda p:None)
    proc=Mock(pid=99999997);proc.wait.return_value=0
    monkeypatch.setattr(n.subprocess,'Popen',Mock(return_value=proc))
    monkeypatch.setattr(n.signal,'pthread_sigmask',Mock(side_effect=[set(),n.Cancelled('pending TERM')]))
    kill=Mock(side_effect=[None,ProcessLookupError()]);monkeypatch.setattr(n.os,'killpg',kill)
    result=n.execute(r,g)
    assert result['pid']==proc.pid and result['cleanup']['groupEmpty'] and not result['success']
    assert kill.call_args_list[0].args==(proc.pid,signal.SIGKILL)

def test_preexisting_native_outputs_fail_closed(tmp_path,monkeypatch):
    path=tmp_path/'output';path.write_text('stale')
    r,g=fixture_plan(tmp_path);v=n.read(r);v['outputs']=[str(path)]
    p=Path(r['path']);p.write_text(json.dumps(v));r=n.ref(p)
    go=n.read(g);go['plan']=r;Path(g['path']).write_text(json.dumps(go));g=n.ref(g['path'])
    monkeypatch.setattr(n,'validate',lambda p:None);popen=Mock();monkeypatch.setattr(n.subprocess,'Popen',popen)
    with pytest.raises(ValueError,match='output already exists'):n.execute(r,g)
    popen.assert_not_called()
